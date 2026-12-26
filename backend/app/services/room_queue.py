"""Music rooms: the shared queue and the server-scheduled handover (Range E).

A music room (`media_kind == "track"`) plays one queue. The playing track is a queue
item too (`watch_rooms.queue_current_id`); the items after it are what plays next, in
`position` order. Everything that changes the queue runs inside the room lock, in the
same transaction as the change it belongs to, and bumps `watch_rooms.queue_rev` by one
atomic `UPDATE ... RETURNING` (never read-then-write), so `queue_rev` is gapless.

Handover is derived, not stored: `room_clock.handover_at(state, has_next)` gives
`anchor_server_ms + (duration_ms - anchor_pos_ms)` while a track plays with a next
item. When the room clock reaches it the server applies the next item with
`anchor_server_ms = handover_at_ms` exactly (never "now"), so every client computes the
same boundary and can preload and start the next track on its own clock. The ticker
settles due handovers, and every request that reads or changes a music room settles
them first (`settle`), so a command arriving after the boundary acts on the new track.
Pause, seek, a hold and an emptied queue make `handover_at` None (cancel it); the next
play, resume or queue edit recomputes it.

`rooms.py` imports this module lazily (it imports `rooms`); the routes call `add`,
`remove` and `move` here.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.music import Album, Artist, Track
from app.models.room import MEMBER_LEFT, ROOM_OPEN, RoomQueueItem, WatchRoom
from app.models.user import User
from app.services import library_access, room_clock, room_limits, rooms
from app.services.room_clock import Emit, RoomBrain, RoomState
from app.services.room_text import clean_title

log = logging.getLogger("f7five0.room_queue")

TRACK = "track"
MAX_SETTLE_STEPS = 20       # handovers one settle may catch up on (a long server stall)


def is_music_room(room: WatchRoom) -> bool:
    return room.media_kind == TRACK


# ---- reading -----------------------------------------------------------------------
def _items(db: Session, room_id: Any) -> list[RoomQueueItem]:
    return list(db.scalars(select(RoomQueueItem).where(RoomQueueItem.room_id == room_id)
                           .order_by(RoomQueueItem.position)))


def _current(db: Session, room: WatchRoom) -> Optional[RoomQueueItem]:
    if room.queue_current_id is None:
        return None
    it = db.get(RoomQueueItem, room.queue_current_id)
    return it if it is not None and it.room_id == room.id else None


HIDDEN_TITLE = "Hidden song"


class Viewer:
    """One member's view of a music room (Jon, 12-26). An item whose file sits in a
    library hidden from this member is shown as `HIDDEN_TITLE` with no title, artist,
    file id or duration, and the member's player skips it without asking for a stream.
    Everything a room sends about its queue or its playing file goes through this."""

    def __init__(self, db: Session, user: User) -> None:
        self.user_id = user.id
        self._hidden = library_access.hidden_library_ids(db, user)     # empty for admins

    def hides(self, library_id: Any) -> bool:
        return library_id is not None and library_id in self._hidden

    def hides_file(self, db: Session, file_id: Any) -> bool:
        if file_id is None or not self._hidden:
            return False
        return self.hides(db.scalar(select(MediaFile.library_id).where(MediaFile.id == file_id)))


def _labels(db: Session, file_ids: list[Any]) -> dict[Any, tuple[str, int, Any]]:
    """File id -> (display title, duration ms, library id), one query for the queue."""
    ids = [f for f in file_ids if f is not None]
    if not ids:
        return {}
    rows = db.execute(
        select(MediaFile.id, MediaFile.duration_sec, Track.title, Artist.name, MediaFile.library_id)
        .select_from(MediaFile)
        .outerjoin(Track, Track.id == MediaFile.ref_id)
        .outerjoin(Album, Album.id == Track.album_id)
        .outerjoin(Artist, Artist.id == Album.artist_id)
        .where(MediaFile.id.in_(ids))).all()
    out: dict[Any, tuple[str, int, Any]] = {}
    for fid, dur, title, artist, lib in rows:
        if title and artist:
            label = f"{artist} - {title}"
        else:
            label = title or "Untitled"
        out[fid] = (label, int((dur or 0) * 1000), lib)
    return out


def queue_view(db: Session, room: WatchRoom, viewer: Viewer) -> list[dict]:
    items = _items(db, room.id)
    labels = _labels(db, [i.media_file_id for i in items])
    out = []
    for it in items:
        label, dur, lib = labels.get(it.media_file_id, ("Untitled", 0, None))
        row = {
            "id": str(it.id),                      # opaque per-item id, never the file's
            "media_file_id": str(it.media_file_id) if it.media_file_id else None,
            "title": clean_title(label),
            "duration_ms": dur,
            "added_by": str(it.added_by) if it.added_by else None,
            "current": it.id == room.queue_current_id,
            "hidden": False,
        }
        if viewer.hides(lib):
            row.update(media_file_id=None, title=HIDDEN_TITLE, duration_ms=0, hidden=True)
        out.append(row)
    return out


def _playable(mf: Optional[MediaFile]) -> bool:
    return mf is not None and mf.kind == MediaKind.track and rooms.media_ready(mf)


def next_item(db: Session, room: WatchRoom) -> Optional[RoomQueueItem]:
    """The first item after the playing one whose file can play right now."""
    cur = _current(db, room)
    if cur is None:
        return None
    return db.scalars(
        select(RoomQueueItem).join(MediaFile, MediaFile.id == RoomQueueItem.media_file_id)
        .where(RoomQueueItem.room_id == room.id, RoomQueueItem.position > cur.position,
               MediaFile.kind == MediaKind.track, MediaFile.scan_state == ScanState.ready,
               MediaFile.missing_since.is_(None), MediaFile.duration_sec > 0)
        .order_by(RoomQueueItem.position).limit(1)).first()


def derived(db: Session, room: WatchRoom, st: RoomState, viewer: Viewer) -> dict:
    """`next_media_file_id` and `handover_at_ms` for one member's state payload. A next
    item hidden from this member is withheld (both fields null): their player has
    nothing to preload and the server's `load` for it names no file to them."""
    nxt = next_item(db, room)
    if nxt is not None and viewer.hides_file(db, nxt.media_file_id):
        return {"next_media_file_id": None, "handover_at_ms": None}
    return {
        "next_media_file_id": str(nxt.media_file_id) if nxt is not None else None,
        "handover_at_ms": room_clock.handover_at(st, nxt is not None),
    }


def current_hidden(db: Session, room: WatchRoom, viewer: Viewer) -> bool:
    """The playing file is one this member cannot see (it shows as `HIDDEN_TITLE`)."""
    return is_music_room(room) and viewer.hides_file(db, room.media_file_id)


def queue_payload(db: Session, room: WatchRoom, st: RoomState, viewer: Viewer) -> dict:
    return {
        "room_id": str(room.id),
        "queue_rev": int(room.queue_rev or 0),
        "queue": queue_view(db, room, viewer),
        **derived(db, room, st, viewer),
        "server_ms": rooms.clock_ms(),
    }


def publish(db: Session, room: WatchRoom, st: RoomState, out: "rooms.Outbox") -> None:
    """`room.queue` to each joined member, built for that member."""
    for _m, u in rooms._joined_rows(db, room.id):
        out.to([u.id], "room.queue", queue_payload(db, room, st, Viewer(db, u)))


# ---- writing (always inside the room lock) -------------------------------------------
def _bump_rev(db: Session, room: WatchRoom) -> int:
    rev = int(db.execute(
        update(WatchRoom).where(WatchRoom.id == room.id)
        .values(queue_rev=WatchRoom.queue_rev + 1).returning(WatchRoom.queue_rev)
        .execution_options(synchronize_session=False)).scalar_one())
    set_committed_value(room, "queue_rev", rev)
    return rev


def _next_position(db: Session, room_id: Any) -> int:
    last = db.scalar(select(RoomQueueItem.position).where(RoomQueueItem.room_id == room_id)
                     .order_by(RoomQueueItem.position.desc()).limit(1))
    return 0 if last is None else int(last) + 1


def ensure_current(db: Session, room: WatchRoom, actor_id: Any) -> RoomQueueItem:
    """A music room's playing track is an item. Created with the room; a track room
    that has none (made before the queue existed) gets it on first use."""
    cur = _current(db, room)
    if cur is not None:
        return cur
    cur = RoomQueueItem(id=uuid.uuid4(), room_id=room.id, position=_next_position(db, room.id),
                        media_file_id=room.media_file_id, added_by=actor_id, added_at=rooms.utcnow())
    db.add(cur)
    db.flush()
    room.queue_current_id = cur.id
    _bump_rev(db, room)
    return cur


def seed_on_create(db: Session, room: WatchRoom, host: User) -> None:
    if is_music_room(room):
        ensure_current(db, room, host.id)


def advance(db: Session, rt: "rooms.RoomRuntime", room: WatchRoom, brain: RoomBrain, now: int,
            out: "rooms.Outbox", *, at_ms: Optional[int] = None,
            by: Optional[str] = None) -> list[Emit]:
    """Move the room to the next playable item and drop the one that was playing.

    `at_ms` set: the scheduled handover (the new item starts exactly there). None: a
    manual `next` or removal of the playing item (`load`, LEAD applied). Items whose file
    is gone or no longer plays are dropped on the way. A member whose library hides the new
    file stays and plays nothing for it (see `Viewer`). Returns the emits to apply, or [] when nothing is
    playable after the playing item (the caller decides: `no_next`, or end of queue).
    Nothing is committed here."""
    cur = _current(db, room)
    base = cur.position if cur is not None else -1
    pick: Optional[RoomQueueItem] = None
    nf: Optional[MediaFile] = None
    skipped = False
    for it in list(db.scalars(select(RoomQueueItem).where(
            RoomQueueItem.room_id == room.id, RoomQueueItem.position > base)
            .order_by(RoomQueueItem.position))):
        mf = db.get(MediaFile, it.media_file_id) if it.media_file_id else None
        if not _playable(mf):
            db.delete(it)
            skipped = True
            continue
        pick, nf = it, mf
        break
    if pick is None or nf is None:
        if skipped:
            db.flush()
            _bump_rev(db, room)
            out.queue_dirty = True
        return []
    for m, u in rooms._joined_rows(db, room.id):
        # A member whose library hides the new item stays (Jon, 12-26): their player
        # skips it. Only an account that may not use rooms at all leaves.
        if not rooms.may_stay(db, u, room, nf):
            rooms._leave_member(db, room, rt, m, MEMBER_LEFT, out, removed_reason="no_access")
            if room.state != ROOM_OPEN:
                return []
    if cur is not None:
        db.delete(cur)
    db.flush()
    room.queue_current_id = pick.id
    room.media_file_id = nf.id
    room.media_kind = TRACK
    room.title = clean_title(rooms.media_title(db, nf))
    dur = int(nf.duration_sec) * 1000
    rt.durations[str(nf.id)] = dur
    brain = rooms._load_brain(db, rt, room)
    if at_ms is not None:
        emits = brain.handover(str(nf.id), dur, at_ms, now, by)
    else:
        emits = brain.load(str(nf.id), dur, now, by)
    _bump_rev(db, room)
    out.queue_dirty = True
    return emits


def settle(db: Session, rt: "rooms.RoomRuntime", room: WatchRoom, now: int,
           out: "rooms.Outbox") -> RoomBrain:
    """Load the room's brain and apply every handover that is due at `now`. Call under
    the room lock before reading or changing a music room."""
    brain = rooms._load_brain(db, rt, room)
    if not is_music_room(room) or room.state != ROOM_OPEN:
        return brain
    for _ in range(MAX_SETTLE_STEPS):
        nxt = next_item(db, room)
        at = room_clock.handover_at(brain.state, nxt is not None)
        if at is None or now < at:
            break
        emits = advance(db, rt, room, brain, now, out, at_ms=at)
        if room.state != ROOM_OPEN:
            break
        if not emits:
            # The next items turned out unplayable: the track plays out and the room
            # pauses at its end like any other (brain.tick).
            rooms._apply_emits(db, room, rt, [], out)
            break
        rooms._apply_emits(db, room, rt, emits, out)
        brain = rt.brain  # type: ignore[assignment]
    return brain


# ---- the routes' operations ------------------------------------------------------------
def _response(db: Session, room: WatchRoom, st: RoomState, user: User) -> dict:
    p = queue_payload(db, room, st, Viewer(db, user))
    p.pop("server_ms", None)
    p.pop("room_id", None)
    return p


def _controller(db: Session, rt: "rooms.RoomRuntime", row: Optional[WatchRoom], user: User,
                out: "rooms.Outbox") -> WatchRoom:
    room, member = rooms._require_member(db, rt, row, user, out)
    if not rooms.has_control(room, member):
        raise rooms.RoomError(403, "no_control")
    if not is_music_room(room):
        raise rooms.RoomError(409, "not_music_room")
    room_limits.hit("queue", (str(user.id), str(room.id)), room_limits.QUEUE)
    return room


def add(db: Session, user: User, room_id: uuid.UUID, media_file_ids: list[uuid.UUID]) -> dict:
    rooms.require_enabled(db)
    out = rooms.Outbox()
    with rooms.room_lock(db, room_id) as (rt, row):
        room = _controller(db, rt, row, user, out)
        files: list[MediaFile] = []
        for fid in media_file_ids:
            mf = db.get(MediaFile, fid)
            denial = rooms.watch_denial(db, user, mf)
            if denial == "media_not_found":
                raise rooms.RoomError(404, "media_not_found")
            if mf is not None and mf.kind != MediaKind.track:
                raise rooms.RoomError(422, "kind_not_supported")
            if denial is not None:
                raise rooms.RoomError(422, denial)
            files.append(mf)  # type: ignore[arg-type]
        now = rooms.clock_ms()
        brain = settle(db, rt, room, now, out)
        ensure_current(db, room, user.id)
        have = len(_items(db, room.id))
        if have + len(files) > room_limits.MAX_QUEUE_ITEMS:
            raise rooms.RoomError(409, "queue_full")
        pos = _next_position(db, room.id)
        if rooms._race_hook is not None:     # test seam: widen the read-then-write window
            rooms._race_hook(room.id)
        added = rooms.utcnow()
        for i, mf in enumerate(files):
            db.add(RoomQueueItem(id=uuid.uuid4(), room_id=room.id, position=pos + i,
                                 media_file_id=mf.id, added_by=user.id, added_at=added))
        db.flush()
        _bump_rev(db, room)
        room.last_activity_at = rooms.utcnow()
        out.queue_dirty = True
        rooms._apply_emits(db, room, rt, [], out)
        result = _response(db, room, brain.state, user)
        db.commit()
    out.flush()
    return result


def remove(db: Session, user: User, room_id: uuid.UUID, item_id: uuid.UUID) -> dict:
    rooms.require_enabled(db)
    out = rooms.Outbox()
    with rooms.room_lock(db, room_id) as (rt, row):
        room = _controller(db, rt, row, user, out)
        now = rooms.clock_ms()
        brain = settle(db, rt, room, now, out)
        item = db.get(RoomQueueItem, item_id)
        if item is None or item.room_id != room.id:
            raise rooms.RoomError(404, "item_not_found")
        if item.id == room.queue_current_id:
            # Removing the playing item advances; with nothing after it there is
            # nothing to advance to and the item stays.
            emits = advance(db, rt, room, brain, now, out, by=str(user.id))
            if room.state != ROOM_OPEN:
                db.commit()
                out.flush()
                raise rooms.RoomError(404, "room_not_found")
            if not emits:
                raise rooms.RoomError(409, "no_next")
            brain = rt.brain  # type: ignore[assignment]
            rooms._apply_emits(db, room, rt, emits, out, touch=True)
        else:
            db.delete(item)
            db.flush()
            _bump_rev(db, room)
            room.last_activity_at = rooms.utcnow()
            out.queue_dirty = True
            rooms._apply_emits(db, room, rt, [], out)
        result = _response(db, room, brain.state, user)
        db.commit()
    out.flush()
    return result


def move(db: Session, user: User, room_id: uuid.UUID, item_id: uuid.UUID, to_index: int) -> dict:
    """Move an upcoming item to `to_index` in the queue (0 is the playing item, so the
    lowest target is 1). The playing item cannot be moved."""
    rooms.require_enabled(db)
    out = rooms.Outbox()
    with rooms.room_lock(db, room_id) as (rt, row):
        room = _controller(db, rt, row, user, out)
        now = rooms.clock_ms()
        brain = settle(db, rt, room, now, out)
        items = _items(db, room.id)
        item = next((i for i in items if i.id == item_id), None)
        if item is None:
            raise rooms.RoomError(404, "item_not_found")
        if item.id == room.queue_current_id:
            raise rooms.RoomError(409, "current_item")
        rest = [i for i in items if i.id != item.id]
        floor = 1 if rest and rest[0].id == room.queue_current_id else 0
        idx = max(floor, min(int(to_index), len(rest)))
        order = rest[:idx] + [item] + rest[idx:]
        if [i.id for i in order] != [i.id for i in items]:
            # Two phases: the unique (room_id, position) holds at every flush.
            for n, it in enumerate(order):
                it.position = -(n + 1)
            db.flush()
            for n, it in enumerate(order):
                it.position = n
            db.flush()
            _bump_rev(db, room)
            room.last_activity_at = rooms.utcnow()
            out.queue_dirty = True
            rooms._apply_emits(db, room, rt, [], out)
        result = _response(db, room, brain.state, user)
        db.commit()
    out.flush()
    return result
