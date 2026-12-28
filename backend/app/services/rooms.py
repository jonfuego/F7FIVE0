"""Watch Together rooms: create, invite, join, leave, end, commands, sync, the
ticker, and the access rules (spec sections 3 to 5).

Shape of every mutating call: take the room lock (`room_lock`: the in-process
per-room lock, then `SELECT ... FOR UPDATE` on the row on PostgreSQL), re-read the
row, check the caller, change state through `room_clock.RoomBrain`, write it back,
COMMIT, and only then publish. Events go out through `live_hub.publish_to` with a
member set computed from the database at that moment, never from the request.

Everything the API says about a room a caller may not see is a 404 with the same
body as an unknown id (no existence oracle); see `RoomError`.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, MusicVideo, Track
from app.models.room import (
    MEMBER_DECLINED, MEMBER_INVITED, MEMBER_JOINED, MEMBER_LEFT, MEMBER_REMOVED,
    ROOM_ENDED, ROOM_OPEN, RoomMember, RoomMessage, WatchRoom,
)
from app.models.tv import Episode, Series
from app.models.user import User, UserRole
from app.services import library_access, live_hub, next_episode, room_limits, room_policy
from app.services import room_settings
from app.services.room_clock import (
    AWAY, CLIENT_REPORT_STATES, READY, Emit, RoomBrain, RoomState,
)
from app.services.room_limits import RateLimited
from app.services.room_text import clean_name, clean_title

log = logging.getLogger("f7five0.rooms")

# ---- timing (milliseconds) ----------------------------------------------------
PRESENCE_AWAY_MS = 30_000        # no stream for this long -> member shows `away`
MEMBER_DROP_MS = 300_000         # away for this long -> member leaves the room
HOST_LOST_MS = 60_000            # host with no stream for this long -> host leaves
EMPTY_END_MS = 300_000           # nobody here for this long -> room ends
IDLE_END_MS = 6 * 3600 * 1000    # no command, message or join for this long -> room ends
RESTART_GRACE_MS = 120_000       # after an API restart nobody is dropped for this long
ACCESS_CHECK_MS = 30_000         # access, activity and file checks
CLIENT_DROP_MS = 30_000          # a client's sync state goes this long after its stream closes
CMD_ID_MEMORY = 64


def clock_ms() -> int:
    """Server wall clock in integer milliseconds. Tests replace this name."""
    return int(time.time() * 1000)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


# Test seams for the lock negative controls (the PostgreSQL proof that FOR UPDATE
# alone orders commands turns the in-process lock off).
USE_INPROCESS_LOCK = True
USE_ROW_LOCK = True
# Called with the room id between reading the row and writing it, inside the
# lock. Tests widen that window with it so a missing lock shows up at once.
_race_hook = None


class RoomError(Exception):
    """An error with a status and a short code. The API answers
    `{"detail": code}` (+ headers). 404 codes for hidden things are identical to
    the unknown-id ones on purpose."""

    def __init__(self, status: int, code: str, headers: Optional[dict] = None) -> None:
        super().__init__(f"{status} {code}")
        self.status = status
        self.code = code
        self.headers = headers or {}


def _not_found(code: str = "room_not_found") -> RoomError:
    return RoomError(404, code)


# ---- per-room memory ------------------------------------------------------------
class RoomRuntime:
    """What a room keeps in memory only: the brain (client sync states, hold
    budgets), the last 64 command ids, presence bookkeeping. Rebuilt after a
    restart; the row is the authority."""

    def __init__(self, room_id: str) -> None:
        self.room_id = room_id
        self.lock = threading.RLock()
        self.brain: Optional[RoomBrain] = None
        self.cmd_ids: "OrderedDict[tuple[str, str], dict]" = OrderedDict()
        self.durations: dict[str, int] = {}
        self.last_here: dict[str, int] = {}
        self.unbound_since: dict[str, int] = {}
        self.nobody_here_since: Optional[int] = None
        self.last_access_check_ms = 0
        self.presence: dict[str, str] = {}


_runtimes: dict[str, RoomRuntime] = {}
_runtimes_lock = threading.Lock()
_started_ms = clock_ms()


def runtime(room_id: Any) -> RoomRuntime:
    key = str(room_id)
    with _runtimes_lock:
        rt = _runtimes.get(key)
        if rt is None:
            rt = _runtimes[key] = RoomRuntime(key)
        return rt


def forget_runtime(room_id: Any) -> None:
    with _runtimes_lock:
        _runtimes.pop(str(room_id), None)


def reset_runtime(started_ms: Optional[int] = None) -> None:
    """Forget every room's memory (tests; a restart does this by itself)."""
    global _started_ms
    with _runtimes_lock:
        _runtimes.clear()
    _started_ms = clock_ms() if started_ms is None else started_ms


@contextmanager
def room_lock(db: Session, room_id: Any):
    """Serialise every change to one room. In-process lock first, then the row
    lock (`FOR UPDATE`; a no-op on SQLite). Yields (runtime, fresh row or None).
    The caller commits inside the block; an error rolls back before the lock goes."""
    rt = runtime(room_id)
    taken = False
    if USE_INPROCESS_LOCK:
        rt.lock.acquire()
        taken = True
    try:
        stmt = select(WatchRoom).where(WatchRoom.id == room_id).execution_options(
            populate_existing=True)
        if USE_ROW_LOCK:
            stmt = stmt.with_for_update()
        row = db.execute(stmt).scalar_one_or_none()
        try:
            yield rt, row
        except BaseException:
            db.rollback()
            raise
    finally:
        if taken:
            rt.lock.release()


class Outbox:
    """Events collected while the room is locked and published after the commit."""

    def __init__(self) -> None:
        self.items: list[tuple[list[str], str, dict]] = []
        # Set by the queue service when the queue changed; `_apply_emits` then
        # publishes `room.queue` (after any `room.state` of the same change).
        self.queue_dirty = False

    def to(self, user_ids: Iterable[Any], type: str, data: dict) -> None:
        ids = [str(u) for u in user_ids]
        if ids:
            self.items.append((ids, type, data))

    def flush(self) -> None:
        items, self.items = self.items, []
        for ids, type, data in items:
            live_hub.hub.publish_to(ids, type, data)


# ---- settings, access ----------------------------------------------------------
def require_enabled(db: Session) -> room_settings.RoomSettings:
    s = room_settings.get(db)
    if not s.enabled:
        raise RoomError(404, "feature_disabled")
    return s


def media_ready(mf: MediaFile) -> bool:
    return (mf.scan_state == ScanState.ready and mf.missing_since is None
            and (mf.duration_sec or 0) > 0)


def watch_denial(db: Session, user: User, mf: Optional[MediaFile]) -> Optional[str]:
    """Why `user` cannot watch `mf` in a room, or None. `media_not_found` covers
    an unknown file AND a hidden library (the caller cannot tell them apart);
    `kind_not_supported` and `not_ready` are only ever reported after that check."""
    if mf is None or not user.is_active or user.role == UserRole.system:
        return "media_not_found"
    if not library_access.can_access_media_file(db, user, mf):
        return "media_not_found"
    if not room_policy.media_kind_allowed(mf.kind):
        return "kind_not_supported"
    if not media_ready(mf):
        return "not_ready"
    return None


def can_watch(db: Session, user: User, mf: Optional[MediaFile]) -> bool:
    """The one permission function a room uses (spec 3.8). If ratings are ever
    added, this is where they go."""
    return watch_denial(db, user, mf) is None


def may_stay(db: Session, user: User, room: WatchRoom, mf: Optional[MediaFile]) -> bool:
    """Whether a joined member may remain in the room given the file it is playing.
    A video room keeps spec 3.8: whoever cannot watch the file leaves. A music room does
    not: a member whose library hides the playing track stays, sees "Hidden song" and
    plays nothing for it (Jon, 12-26); only an account that may not use rooms leaves."""
    if room.media_kind == "track":
        return bool(user.is_active) and user.role != UserRole.system
    return can_watch(db, user, mf)


def media_title(db: Session, mf: MediaFile) -> str:
    """Display title snapshot for a room (cleaned by the caller's `clean_title`).

    A track reads "Artist - Title" (Q1: music is in v1). A kind added to
    `room_policy.ROOM_MEDIA_KINDS` needs a branch here or its room shows "Untitled"."""
    if mf.kind == MediaKind.track:
        tr = db.get(Track, mf.ref_id)
        if tr is not None:
            album = db.get(Album, tr.album_id)
            artist = db.get(Artist, album.artist_id) if album is not None else None
            return f"{artist.name} - {tr.title}" if artist is not None and artist.name else tr.title
    elif mf.kind == MediaKind.movie:
        m = db.get(Movie, mf.ref_id)
        if m is not None:
            return f"{m.title} ({m.year})" if m.year else m.title
    elif mf.kind == MediaKind.episode:
        ep = db.get(Episode, mf.ref_id)
        if ep is not None:
            series = db.get(Series, ep.series_id)
            label = f"S{ep.season_number:02d}E{ep.episode_number:02d}"
            parts = [series.title if series else "", label, ep.title or ""]
            return " ".join(p for p in parts if p)
    elif mf.kind == MediaKind.music_video:
        mv = db.get(MusicVideo, mf.ref_id)
        if mv is not None:
            return mv.title
    return "Untitled"


# ---- state in and out of the row ------------------------------------------------
def _duration_ms(db: Session, rt: RoomRuntime, media_file_id: Optional[uuid.UUID]) -> int:
    if media_file_id is None:
        return 0
    key = str(media_file_id)
    if key not in rt.durations:
        mf = db.get(MediaFile, media_file_id)
        rt.durations[key] = int((mf.duration_sec or 0) * 1000) if mf else 0
    return rt.durations[key]


def _load_brain(db: Session, rt: RoomRuntime, row: WatchRoom) -> RoomBrain:
    prev = rt.brain.state.last_transition_ms if rt.brain is not None else 0
    st = RoomState(
        rev=row.rev, playing=row.playing, anchor_pos_ms=int(row.anchor_pos_ms),
        anchor_server_ms=int(row.anchor_server_ms),
        media_file_id=str(row.media_file_id) if row.media_file_id else None,
        duration_ms=_duration_ms(db, rt, row.media_file_id),
        hold_reason=row.hold_reason,
        hold_since_ms=int(row.hold_since_ms) if row.hold_since_ms is not None else None,
        last_transition_ms=prev,
    )
    if rt.brain is None:
        rt.brain = RoomBrain(st, str(row.id))
    else:
        rt.brain.state = st
    return rt.brain


def _store_state(row: WatchRoom, st: RoomState) -> None:
    row.rev = st.rev
    row.playing = st.playing
    row.anchor_pos_ms = st.anchor_pos_ms
    row.anchor_server_ms = st.anchor_server_ms
    row.hold_reason = st.hold_reason
    row.hold_since_ms = st.hold_since_ms


def state_payload(room: WatchRoom, st: RoomState, cmd: Optional[str] = None,
                  by: Optional[str] = None, *, db: Optional[Session] = None,
                  viewer: Optional[User] = None) -> dict:
    """The room clock as one member sees it. A music room's payload is built per member
    (`viewer` is required there, a missing one is a bug): the playing file and the next
    one are withheld from a member whose library hides them."""
    nxt: dict = {"next_media_file_id": None, "handover_at_ms": None}
    media_file_id = st.media_file_id
    if room.media_kind == "track":
        from app.services import room_queue  # room_queue imports this module

        if db is None or viewer is None:
            raise ValueError("a music room's state is built for one member")
        v = room_queue.Viewer(db, viewer)
        nxt = room_queue.derived(db, room, st, v)
        if room_queue.current_hidden(db, room, v):
            media_file_id = None
    return {
        "room_id": str(room.id),
        "rev": st.rev,
        "playing": st.playing,
        "anchor_pos_ms": st.anchor_pos_ms,
        "anchor_server_ms": st.anchor_server_ms,
        "media_file_id": media_file_id,
        "hold": ({"reason": st.hold_reason, "since_ms": st.hold_since_ms}
                 if st.hold_reason else None),
        "cmd": cmd,
        "by_user_id": by,
        "server_ms": clock_ms(),
        **nxt,
    }


# ---- members -------------------------------------------------------------------
def _joined_rows(db: Session, room_id: Any) -> list[tuple[RoomMember, User]]:
    return list(db.execute(
        select(RoomMember, User).join(User, User.id == RoomMember.user_id)
        .where(RoomMember.room_id == room_id, RoomMember.status == MEMBER_JOINED)
        .order_by(RoomMember.joined_at, RoomMember.id)
    ).all())


def _joined_ids(db: Session, room_id: Any) -> list[str]:
    return [str(u) for u in db.scalars(
        select(RoomMember.user_id).where(
            RoomMember.room_id == room_id, RoomMember.status == MEMBER_JOINED))]


def _member_row(db: Session, room_id: Any, user_id: Any) -> Optional[RoomMember]:
    return db.scalar(select(RoomMember).where(
        RoomMember.room_id == room_id, RoomMember.user_id == user_id))


def has_control(room: WatchRoom, member: RoomMember) -> bool:
    return (room.host_user_id == member.user_id or bool(member.can_control)
            or bool(room.everyone_controls))


def _is_here(rt: RoomRuntime, user_id: Any) -> bool:
    """Here while a stream is open, and for 30 s after it closes (a reconnect, a
    token-expiry reopen) so a blip does not flicker the member list."""
    if live_hub.hub.has_stream(user_id):
        return True
    seen = rt.last_here.get(str(user_id))
    return seen is None or clock_ms() - seen < PRESENCE_AWAY_MS


def members_payload(db: Session, room: WatchRoom, rt: RoomRuntime) -> list[dict]:
    out = []
    for m, u in _joined_rows(db, room.id):
        uid = str(u.id)
        here = _is_here(rt, u.id)
        sync = rt.brain.member_label(uid) if rt.brain is not None else "ready"
        out.append({
            "id": uid,
            "display_name": clean_name(u.display_name),
            "role": "host" if room.host_user_id == u.id else "member",
            "can_control": bool(m.can_control),
            "has_control": has_control(room, m),
            "presence": "here" if here else "away",
            "sync": "away" if not here else sync,
        })
    return out


def _settle(db: Session, rt: RoomRuntime, room: WatchRoom, out: Outbox,
            now: Optional[int] = None) -> RoomBrain:
    """The room's brain, with every music-room handover that is due applied first
    (`room_queue.settle`). Video rooms just load the brain."""
    if room.media_kind != "track":
        return _load_brain(db, rt, room)
    from app.services import room_queue  # room_queue imports this module

    return room_queue.settle(db, rt, room, clock_ms() if now is None else now, out)


def snapshot(db: Session, room: WatchRoom, user: User, rt: RoomRuntime, *,
             chat: bool = False) -> dict:
    """The room as one member sees it. `chat=True` (reads, create, join) adds the
    last 50 messages and the room's message seq; command and control replies
    leave it out."""
    brain = _load_brain(db, rt, room)
    member = _member_row(db, room.id, user.id)
    music = room.media_kind == "track"
    snap = {
        "room": {
            "id": str(room.id),
            "host_user_id": str(room.host_user_id),
            "media_file_id": str(room.media_file_id) if room.media_file_id else None,
            "media_kind": room.media_kind,
            "title": clean_title(room.title),
            "state": room.state,
            "everyone_controls": bool(room.everyone_controls),
            "max_members": room.max_members,
        },
        "state": state_payload(room, brain.state, db=db, viewer=user),
        "queue": [],
        "queue_rev": int(room.queue_rev or 0),
        "members": members_payload(db, room, rt),
        "me": {
            "user_id": str(user.id),
            "is_host": room.host_user_id == user.id,
            "has_control": bool(member and has_control(room, member)),
        },
    }
    if music:
        from app.services import room_queue  # room_queue imports this module

        v = room_queue.Viewer(db, user)
        snap["queue"] = room_queue.queue_view(db, room, v)
        if room_queue.current_hidden(db, room, v):
            snap["room"]["media_file_id"] = None
            snap["room"]["title"] = room_queue.HIDDEN_TITLE
    if chat:
        from app.services import room_chat  # room_chat imports this module

        snap["chat"] = room_chat.recent(db, room)
    return snap


def _publish_members(db: Session, room: WatchRoom, rt: RoomRuntime, out: Outbox) -> None:
    out.to(_joined_ids(db, room.id), "room.members",
           {"room_id": str(room.id), "members": members_payload(db, room, rt)})


def _apply_emits(db: Session, room: WatchRoom, rt: RoomRuntime, emits: list[Emit],
                 out: Outbox, *, touch: bool = False) -> None:
    """Persist the brain's state and queue one `room.state` for the last change,
    then `room.queue` when the queue service marked the queue changed."""
    brain = rt.brain
    if emits:
        assert brain is not None
        _store_state(room, brain.state)
        if touch:
            room.last_activity_at = utcnow()
        last = emits[-1]
        if room.media_kind == "track":
            # A music room's state goes out built for each member (hidden items).
            for _m, u in _joined_rows(db, room.id):
                out.to([u.id], "room.state",
                       state_payload(room, brain.state, last.cmd, last.by_user_id, db=db, viewer=u))
        else:
            out.to(_joined_ids(db, room.id), "room.state",
                   state_payload(room, brain.state, last.cmd, last.by_user_id, db=db))
    if out.queue_dirty and brain is not None:
        from app.services import room_queue  # room_queue imports this module

        out.queue_dirty = False
        room_queue.publish(db, room, brain.state, out)


def _get_user(db: Session, user_id: Any) -> Optional[User]:
    return db.get(User, user_id)


# ---- ending, leaving, removing --------------------------------------------------
def _end_room(db: Session, room: WatchRoom, rt: RoomRuntime, reason: str, out: Outbox) -> None:
    ids = _joined_ids(db, room.id)
    now = utcnow()
    room.state = ROOM_ENDED
    room.ended_at = now
    room.ended_reason = reason
    for m in db.scalars(select(RoomMember).where(
            RoomMember.room_id == room.id, RoomMember.status == MEMBER_JOINED)):
        m.status = MEMBER_LEFT
        m.left_at = now
    db.flush()
    out.to(ids, "room.ended", {"room_id": str(room.id), "reason": reason})
    log.info("room %s ended (%s), %d members", room.id, reason, len(ids))


def _leave_member(db: Session, room: WatchRoom, rt: RoomRuntime, member: RoomMember,
                  status: str, out: Outbox, *, removed_reason: Optional[str] = None) -> None:
    """A joined member goes (leave, removal, access lost, away too long). The host
    role and an empty room are settled here, once, for every path."""
    uid = str(member.user_id)
    member.status = status
    member.left_at = utcnow()
    db.flush()
    brain = rt.brain
    emits: list[Emit] = []
    if brain is not None:
        now = clock_ms()
        for cid in [c.client_id for c in brain.clients.values() if c.user_id == uid]:
            emits.extend(brain.drop_client(cid, now))
    rt.last_here.pop(uid, None)
    rt.presence.pop(uid, None)
    if removed_reason is not None:
        out.to([uid], "room.removed", {"room_id": str(room.id), "reason": removed_reason})
    remaining = _joined_rows(db, room.id)
    if room.host_user_id == member.user_id:
        decision = room_policy.on_host_leaves([
            room_policy.Seat(u.id, m.joined_at, bool(m.can_control)) for m, u in remaining])
        if decision.action == "transfer" and decision.new_host_user_id is not None:
            room.host_user_id = decision.new_host_user_id
            db.flush()
        else:
            _end_room(db, room, rt, decision.reason or "empty", out)
            return
    elif not remaining:
        _end_room(db, room, rt, "empty", out)
        return
    _apply_emits(db, room, rt, emits, out)
    _publish_members(db, room, rt, out)


def _require_member(db: Session, rt: RoomRuntime, room: Optional[WatchRoom], user: User,
                    out: Outbox) -> tuple[WatchRoom, RoomMember]:
    """The caller must be a joined member of an open room whose file they can still
    watch. Everything else is a 404 (no existence oracle); a member who lost access
    is dropped on the spot and still gets the 404."""
    if room is None or room.state != ROOM_OPEN:
        raise _not_found()
    member = _member_row(db, room.id, user.id)
    if member is None or member.status != MEMBER_JOINED:
        raise _not_found()
    mf = db.get(MediaFile, room.media_file_id) if room.media_file_id else None
    if not may_stay(db, user, room, mf):
        _load_brain(db, rt, room)
        _leave_member(db, room, rt, member, MEMBER_LEFT, out, removed_reason="no_access")
        db.commit()
        out.flush()
        raise _not_found()
    return room, member


def _require_host(room: WatchRoom, user: User) -> None:
    """Host-only routes. Callers are already joined members (they know the room
    exists), so a plain 403 reveals nothing; a non-member never reaches this."""
    if room.host_user_id != user.id:
        raise RoomError(403, "host_only")


# ---- create / invite / join ------------------------------------------------------
def _invite(db: Session, room: WatchRoom, host: User, user_ids: list[uuid.UUID],
            mf: Optional[MediaFile], out: Outbox) -> dict:
    if len(user_ids) > room_limits.MAX_INVITES_PER_CALL:
        raise RoomError(422, "too_many_invitees")
    invited: list[str] = []
    skipped: list[str] = []
    now = utcnow()
    asked = db.scalar(select(func.count()).select_from(RoomMember).where(
        RoomMember.room_id == room.id, RoomMember.invited_by.is_not(None))) or 0
    for uid in dict.fromkeys(user_ids):
        sid = str(uid)
        target = db.get(User, uid)
        if target is None or uid == host.id or not can_watch(db, target, mf):
            skipped.append(sid)
            continue
        row = _member_row(db, room.id, uid)
        if row is not None and row.status in (MEMBER_JOINED, MEMBER_DECLINED, MEMBER_REMOVED):
            skipped.append(sid)  # in already; no re-invite after a decline; removed stays out
            continue
        if row is not None and row.status == MEMBER_INVITED:
            invited.append(sid)  # already invited: idempotent, no second event
            continue
        pending = db.scalar(select(func.count()).select_from(RoomMember)
                            .join(WatchRoom, WatchRoom.id == RoomMember.room_id)
                            .where(RoomMember.user_id == uid, RoomMember.status == MEMBER_INVITED,
                                   WatchRoom.state == ROOM_OPEN)) or 0
        if pending >= room_limits.MAX_PENDING_INVITES or asked >= room_limits.MAX_ROOM_INVITES:
            skipped.append(sid)
            continue
        room_limits.hit("invite_user", str(host.id), room_limits.INVITE_USER)
        room_limits.hit("invite_pair", (str(host.id), sid), room_limits.INVITE_PAIR)
        if row is None:
            row = RoomMember(room_id=room.id, user_id=uid)
            db.add(row)
        row.status = MEMBER_INVITED
        row.invited_by = host.id
        row.invited_at = now
        row.left_at = None
        asked += 1
        invited.append(sid)
        out.to([sid], "room.invite", {
            "room_id": str(room.id),
            "host": {"id": str(host.id), "display_name": clean_name(host.display_name)},
            "title": clean_title(room.title),
            "media_kind": room.media_kind,
        })
    db.flush()
    return {"invited": invited, "skipped": skipped}


def _already_in_a_room(db: Session, user_id: Any) -> bool:
    return db.scalar(select(RoomMember.id).where(
        RoomMember.user_id == user_id, RoomMember.status == MEMBER_JOINED)) is not None


def _hosts_an_open_room(db: Session, user_id: Any) -> bool:
    return db.scalar(select(WatchRoom.id).where(
        WatchRoom.host_user_id == user_id, WatchRoom.state == ROOM_OPEN)) is not None


def create_room(db: Session, user: User, media_file_id: uuid.UUID,
                start_sec: Optional[int] = None,
                invite_user_ids: Optional[list[uuid.UUID]] = None) -> dict:
    settings = require_enabled(db)
    mf = db.get(MediaFile, media_file_id)
    denial = watch_denial(db, user, mf)
    if denial == "media_not_found":
        raise RoomError(404, "media_not_found")
    if denial is not None:
        raise RoomError(422, denial)
    assert mf is not None
    room_limits.hit("create_room", str(user.id), room_limits.CREATE_ROOM)
    if _already_in_a_room(db, user.id):
        raise RoomError(409, "already_in_room")
    if _hosts_an_open_room(db, user.id):
        raise RoomError(409, "room_open")
    open_rooms = db.scalar(select(func.count()).select_from(WatchRoom)
                           .where(WatchRoom.state == ROOM_OPEN)) or 0
    if open_rooms >= room_limits.MAX_OPEN_ROOMS:
        raise RoomError(429, "too_many_rooms", {"Retry-After": "60"})
    duration_ms = int(mf.duration_sec) * 1000
    pos = min(max(0, int(start_sec or 0) * 1000), duration_ms)
    now = utcnow()
    room = WatchRoom(
        id=uuid.uuid4(), host_user_id=user.id, media_file_id=mf.id,
        media_kind=getattr(mf.kind, "value", str(mf.kind)),
        title=clean_title(media_title(db, mf)), state=ROOM_OPEN, created_at=now,
        last_activity_at=now, everyone_controls=False, max_members=settings.max_members,
        rev=0, playing=False, anchor_pos_ms=pos, anchor_server_ms=clock_ms(),
    )
    out = Outbox()
    try:
        db.add(room)
        db.flush()
        db.add(RoomMember(room_id=room.id, user_id=user.id, status=MEMBER_JOINED,
                          can_control=False, joined_at=now, invited_at=None))
        db.flush()
        if room.media_kind == "track":
            from app.services import room_queue  # room_queue imports this module

            room_queue.seed_on_create(db, room, user)
        if invite_user_ids:
            _invite(db, room, user, list(invite_user_ids), mf, out)
        rt = runtime(room.id)
        rt.last_here[str(user.id)] = clock_ms()
        snap = snapshot(db, room, user, rt, chat=True)
        db.commit()
    except IntegrityError:
        db.rollback()
        if _already_in_a_room(db, user.id):
            raise RoomError(409, "already_in_room")
        raise RoomError(409, "room_open")
    except BaseException:
        db.rollback()
        raise
    out.flush()
    return snap


def invite(db: Session, user: User, room_id: uuid.UUID, user_ids: list[uuid.UUID]) -> dict:
    require_enabled(db)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        room, _m = _require_member(db, rt, row, user, out)
        _require_host(room, user)
        mf = db.get(MediaFile, room.media_file_id) if room.media_file_id else None
        try:
            result = _invite(db, room, user, user_ids, mf, out)
        except RateLimited:
            db.rollback()
            raise
        db.commit()
    out.flush()
    return result


def join_room(db: Session, user: User, room_id: uuid.UUID) -> dict:
    require_enabled(db)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        if row is None:
            raise _not_found()
        member = _member_row(db, row.id, user.id)
        if member is None or member.status not in (MEMBER_INVITED, MEMBER_JOINED):
            raise _not_found()
        mf = db.get(MediaFile, row.media_file_id) if row.media_file_id else None
        if row.state != ROOM_OPEN:
            if mf is not None and not library_access.can_access_media_file(db, user, mf):
                raise _not_found()  # the pinned 404 for a hidden title beats the 410
            raise RoomError(410, "room_ended")
        if not can_watch(db, user, mf):
            raise _not_found()  # a hidden title looks like a room that is not there
        brain = _settle(db, rt, row, out)
        if member.status == MEMBER_INVITED:
            joined = db.scalar(select(func.count()).select_from(RoomMember).where(
                RoomMember.room_id == row.id, RoomMember.status == MEMBER_JOINED)) or 0
            if joined >= row.max_members:
                raise RoomError(409, "room_full")
            if _already_in_a_room(db, user.id):
                raise RoomError(409, "already_in_room")
            member.status = MEMBER_JOINED
            member.joined_at = utcnow()
            member.left_at = None
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                raise RoomError(409, "already_in_room")
            row.last_activity_at = utcnow()
            rt.last_here[str(user.id)] = clock_ms()
            _publish_members(db, row, rt, out)
        snap = snapshot(db, row, user, rt, chat=True)
        db.commit()
    out.flush()
    return snap


def decline(db: Session, user: User, room_id: uuid.UUID) -> None:
    require_enabled(db)
    with room_lock(db, room_id) as (rt, row):
        member = _member_row(db, room_id, user.id) if row is not None else None
        if member is None:
            raise _not_found()
        if member.status == MEMBER_INVITED:
            member.status = MEMBER_DECLINED
            member.left_at = utcnow()
        db.commit()


def leave(db: Session, user: User, room_id: uuid.UUID) -> None:
    require_enabled(db)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        member = _member_row(db, room_id, user.id) if row is not None else None
        if member is None:
            raise _not_found()
        if member.status == MEMBER_INVITED:
            member.status = MEMBER_DECLINED
            member.left_at = utcnow()
        elif member.status == MEMBER_JOINED and row.state == ROOM_OPEN:
            _load_brain(db, rt, row)
            _leave_member(db, row, rt, member, MEMBER_LEFT, out)
        db.commit()
    out.flush()


def end_room(db: Session, user: User, room_id: uuid.UUID) -> None:
    require_enabled(db)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        room, _m = _require_member(db, rt, row, user, out)
        _require_host(room, user)
        _end_room(db, room, rt, "host_ended", out)
        db.commit()
    forget_runtime(room_id)
    out.flush()


def patch_room(db: Session, user: User, room_id: uuid.UUID, *,
               everyone_controls: Optional[bool] = None,
               host_user_id: Optional[uuid.UUID] = None) -> dict:
    require_enabled(db)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        room, _m = _require_member(db, rt, row, user, out)
        _require_host(room, user)
        if host_user_id is not None and host_user_id != room.host_user_id:
            target = _member_row(db, room.id, host_user_id)
            if target is None or target.status != MEMBER_JOINED:
                raise _not_found("member_not_found")
            room.host_user_id = host_user_id
        if everyone_controls is not None:
            room.everyone_controls = bool(everyone_controls)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise RoomError(409, "room_open")
        _load_brain(db, rt, room)
        _publish_members(db, room, rt, out)
        snap = snapshot(db, room, user, rt)
        db.commit()
    out.flush()
    return snap


def set_member_control(db: Session, user: User, room_id: uuid.UUID, target_id: uuid.UUID,
                       can_control: bool) -> dict:
    require_enabled(db)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        room, _m = _require_member(db, rt, row, user, out)
        _require_host(room, user)
        target = _member_row(db, room.id, target_id)
        if target is None or target.status != MEMBER_JOINED:
            raise _not_found("member_not_found")
        target.can_control = bool(can_control)
        db.flush()
        _load_brain(db, rt, room)
        _publish_members(db, room, rt, out)
        snap = snapshot(db, room, user, rt)
        db.commit()
    out.flush()
    return snap


def remove_member(db: Session, user: User, room_id: uuid.UUID, target_id: uuid.UUID) -> dict:
    require_enabled(db)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        room, _m = _require_member(db, rt, row, user, out)
        _require_host(room, user)
        if target_id == user.id:
            raise RoomError(409, "cannot_remove_self")
        target = _member_row(db, room.id, target_id)
        if target is None or target.status not in (MEMBER_JOINED, MEMBER_INVITED):
            raise _not_found("member_not_found")
        _load_brain(db, rt, room)
        if target.status == MEMBER_JOINED:
            _leave_member(db, room, rt, target, MEMBER_REMOVED, out, removed_reason="kicked")
        else:
            target.status = MEMBER_REMOVED
            target.left_at = utcnow()
            db.flush()
        snap = snapshot(db, room, user, rt)
        db.commit()
    out.flush()
    return snap


# ---- commands -------------------------------------------------------------------
def apply_command(db: Session, user: User, room_id: uuid.UUID, cmd_id: str, ctype: str,
                  pos_ms: Optional[int] = None) -> dict:
    require_enabled(db)
    room_limits.hit("command", (str(user.id), str(room_id)), room_limits.COMMANDS)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        room, member = _require_member(db, rt, row, user, out)
        if not has_control(room, member):
            raise RoomError(403, "no_control")
        key = (str(user.id), str(cmd_id))
        seen = rt.cmd_ids.get(key)
        if seen is not None:
            return seen  # a retry: same snapshot, no second bump
        if _race_hook is not None:
            _race_hook(room_id)
        now = clock_ms()
        brain = _settle(db, rt, room, out)
        uid = str(user.id)
        if ctype == "next":
            emits = _do_next(db, rt, room, brain, user, now, out)
        elif ctype in ("play", "pause", "seek"):
            if ctype == "seek" and pos_ms is None:
                raise RoomError(422, "pos_ms_required")
            emits = brain.command(ctype, now, pos_ms, uid)
        else:
            raise RoomError(422, "unknown_command")
        _apply_emits(db, room, rt, emits, out, touch=True)
        if not emits:
            room.last_activity_at = utcnow()
        snap = snapshot(db, room, user, rt)
        db.commit()
        rt.cmd_ids[key] = snap
        while len(rt.cmd_ids) > CMD_ID_MEMORY:
            rt.cmd_ids.popitem(last=False)
    out.flush()
    return snap


def _do_next(db: Session, rt: RoomRuntime, room: WatchRoom, brain: RoomBrain, user: User,
             now: int, out: Outbox) -> list[Emit]:
    mf = db.get(MediaFile, room.media_file_id) if room.media_file_id else None
    if mf is not None and mf.kind == MediaKind.track and room.media_kind == "track":
        # A music room's `next` advances the queue (A4.2); an empty queue is no_next.
        from app.services import room_queue  # room_queue imports this module

        room_queue.ensure_current(db, room, user.id)
        emits = room_queue.advance(db, rt, room, brain, now, out, by=str(user.id))
        if not emits:
            raise RoomError(409, "no_next")
        return emits
    if mf is None or mf.kind != MediaKind.episode:
        raise RoomError(409, "no_next")
    nxt = next_episode.next_episode_for_user(db, user, mf)
    if nxt is None:
        raise RoomError(409, "no_next")
    nf = db.get(MediaFile, uuid.UUID(nxt["media_file_id"]))
    if nf is None or not media_ready(nf):
        raise RoomError(409, "not_ready")
    if not room_policy.media_kind_allowed(nf.kind):
        raise RoomError(409, "no_next")
    # Everyone who cannot watch the new file leaves the room; nobody is left
    # watching something different from the room.
    for m, u in _joined_rows(db, room.id):
        if not can_watch(db, u, nf):
            _leave_member(db, room, rt, m, MEMBER_LEFT, out, removed_reason="no_access")
            if room.state != ROOM_OPEN:
                return []
    room.media_file_id = nf.id
    room.media_kind = getattr(nf.kind, "value", str(nf.kind))
    room.title = clean_title(media_title(db, nf))
    rt.durations[str(nf.id)] = int(nf.duration_sec) * 1000
    brain = _load_brain(db, rt, room)
    return brain.load(str(nf.id), int(nf.duration_sec) * 1000, now, str(user.id))


# ---- sync reports ---------------------------------------------------------------
def report_sync(db: Session, user: User, room_id: uuid.UUID, *, client_id: str, state: str,
                has_player: bool, pos_ms: int, rev: int) -> dict:
    require_enabled(db)
    if state not in CLIENT_REPORT_STATES:
        raise RoomError(422, "invalid_state")
    room_limits.hit("sync_client", client_id, room_limits.SYNC_CLIENT)
    room_limits.hit("sync_user", str(user.id), room_limits.SYNC_USER)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        room, _m = _require_member(db, rt, row, user, out)
        hub = live_hub.hub
        if not hub.is_bound(user.id, client_id):
            raise RoomError(409, "unknown_client")
        brain = _settle(db, rt, room, out)
        if room.media_kind == "track":
            # A member who cannot see the playing track has no player for it: it can
            # never hold the room, whatever the client reports.
            from app.services import room_queue  # room_queue imports this module

            if room_queue.current_hidden(db, room, room_queue.Viewer(db, user)):
                has_player, state = False, "ready"
        uid = str(user.id)
        known = brain.clients.get(client_id)
        if has_player and (known is None or not known.has_player):
            bound = hub.bound_clients(user.id)
            players = [c for c in brain.clients.values()
                       if c.user_id == uid and c.has_player and c.client_id in bound
                       and c.client_id != client_id]
            if len(players) >= room_limits.MAX_PLAYER_CLIENTS:
                raise RoomError(409, "too_many_clients")
        before = brain.member_label(uid)
        emits = brain.report(client_id, uid, state, has_player, int(pos_ms), int(rev), clock_ms())
        rt.unbound_since.pop(client_id, None)
        _apply_emits(db, room, rt, emits, out)
        after = brain.member_label(uid)
        if after != before:
            out.to(_joined_ids(db, room.id), "room.member_sync",
                   {"room_id": str(room.id), "user_id": uid, "sync": after})
        result = {"rev": brain.state.rev, "state": state_payload(room, brain.state, db=db, viewer=user)}
        db.commit()
    out.flush()
    return result


# ---- reads -------------------------------------------------------------------------
def get_snapshot(db: Session, user: User, room_id: uuid.UUID) -> dict:
    require_enabled(db)
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        room, _m = _require_member(db, rt, row, user, out)
        _settle(db, rt, room, out)
        snap = snapshot(db, room, user, rt, chat=True)
        db.commit()
    out.flush()
    return snap


def current_room(db: Session, user: User) -> dict:
    require_enabled(db)
    room_id = db.scalar(
        select(RoomMember.room_id).join(WatchRoom, WatchRoom.id == RoomMember.room_id)
        .where(RoomMember.user_id == user.id, RoomMember.status == MEMBER_JOINED,
               WatchRoom.state == ROOM_OPEN))
    if room_id is None:
        return {"room": None}
    try:
        return get_snapshot(db, user, room_id)
    except RoomError as e:
        if e.status == 404:
            return {"room": None}
        raise


def list_invites(db: Session, user: User) -> dict:
    require_enabled(db)
    rows = db.execute(
        select(RoomMember, WatchRoom, User)
        .join(WatchRoom, WatchRoom.id == RoomMember.room_id)
        .join(User, User.id == WatchRoom.host_user_id)
        .where(RoomMember.user_id == user.id, RoomMember.status == MEMBER_INVITED,
               WatchRoom.state == ROOM_OPEN)
        .order_by(RoomMember.invited_at.desc())
    ).all()
    items = []
    for _m, room, host in rows:
        mf = db.get(MediaFile, room.media_file_id) if room.media_file_id else None
        if not can_watch(db, user, mf):
            continue
        items.append({
            "room_id": str(room.id),
            "host": {"id": str(host.id), "display_name": clean_name(host.display_name)},
            "title": clean_title(room.title),
            "media_kind": room.media_kind,
        })
    return {"count": len(items), "items": items}


def people(db: Session, user: User, media_file_id: uuid.UUID) -> list[dict]:
    """Accounts that could be invited to a room on this file. The caller must be
    able to watch it themselves (else the same 404 as an unknown id)."""
    require_enabled(db)
    room_limits.hit("people", str(user.id), room_limits.PEOPLE)
    mf = db.get(MediaFile, media_file_id)
    if not can_watch(db, user, mf):
        raise RoomError(404, "media_not_found")
    out = []
    for u in db.scalars(select(User).where(
            User.is_active.is_(True), User.role != UserRole.system, User.id != user.id
    ).order_by(User.display_name, User.id)):
        if can_watch(db, u, mf):
            out.append({"id": str(u.id), "display_name": clean_name(u.display_name)})
    return out


# ---- the ticker -----------------------------------------------------------------
def tick_all(db: Session, now_ms: Optional[int] = None) -> int:
    """One pass over every open room (the scheduler runs it every 2 s). Returns the
    number of rooms looked at. Each room is its own locked transaction."""
    now = clock_ms() if now_ms is None else now_ms
    ids = list(db.scalars(select(WatchRoom.id).where(WatchRoom.state == ROOM_OPEN)))
    db.rollback()  # end the read transaction before the first room lock
    settings = room_settings.get(db)
    for rid in ids:
        try:
            _tick_room(db, rid, now, settings)
        except Exception:
            db.rollback()
            log.exception("room tick failed for %s", rid)
    open_set = {str(r) for r in ids}
    with _runtimes_lock:
        stale = [k for k in _runtimes if k not in open_set]
    for k in stale:
        forget_runtime(k)
    room_limits.windows.prune()
    return len(ids)


def _tick_room(db: Session, room_id: Any, now: int, settings: room_settings.RoomSettings) -> None:
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        if row is None or row.state != ROOM_OPEN:
            db.rollback()
            return
        brain = _load_brain(db, rt, row)
        # What each person looked like to the others before this pass: the
        # presence pass, the settle and the tick all move labels with no report
        # from the member (catching_up -> behind -> ready), and a changed label
        # must be announced like report_sync does or the icon sticks.
        labels_before = {c.user_id: brain.member_label(c.user_id) for c in brain.clients.values()}
        if not settings.enabled:
            _end_room(db, row, rt, "disabled", out)
            db.commit()
            out.flush()
            return
        if row.media_file_id is None:
            _end_room(db, row, rt, "media_gone", out)
            db.commit()
            out.flush()
            return
        if now - rt.last_access_check_ms >= ACCESS_CHECK_MS:
            rt.last_access_check_ms = now
            if _check_access(db, row, rt, out):
                db.commit()
                out.flush()
                return
        grace = (now - _started_ms) < RESTART_GRACE_MS
        _presence_pass(db, row, rt, brain, now, grace, out)
        if row.state != ROOM_OPEN:
            db.commit()
            out.flush()
            return
        if row.media_kind == "track":
            brain = _settle(db, rt, row, out, now)
            if row.state != ROOM_OPEN:
                db.commit()
                out.flush()
                return
        emits = brain.tick(now)
        _apply_emits(db, row, rt, emits, out)
        _announce_label_changes(db, row, brain, labels_before, out)
        if not grace and (now - int(_utc(row.last_activity_at).timestamp() * 1000)) >= IDLE_END_MS:
            _end_room(db, row, rt, "idle", out)
        db.commit()
    out.flush()


def _announce_label_changes(db: Session, room: WatchRoom, brain: RoomBrain,
                            before: dict[str, str], out: Outbox) -> None:
    """room.member_sync for each joined member whose label differs from `before`
    (same payload as report_sync's). A member with no client counts as ready."""
    uids = set(before) | {c.user_id for c in brain.clients.values()}
    changed = [u for u in sorted(uids) if brain.member_label(u) != before.get(u, READY)]
    if not changed:
        return
    joined = _joined_ids(db, room.id)
    for uid in changed:
        if uid in joined:
            out.to(joined, "room.member_sync",
                   {"room_id": str(room.id), "user_id": uid, "sync": brain.member_label(uid)})


def _check_access(db: Session, room: WatchRoom, rt: RoomRuntime, out: Outbox) -> bool:
    """Every 30 s: the file is still there, and every member may still watch it.
    Returns True when the room ended."""
    mf = db.get(MediaFile, room.media_file_id) if room.media_file_id else None
    if mf is None or not media_ready(mf):
        _end_room(db, room, rt, "media_gone", out)
        return True
    for m, u in _joined_rows(db, room.id):
        if not may_stay(db, u, room, mf):
            _leave_member(db, room, rt, m, MEMBER_LEFT, out, removed_reason="no_access")
            if room.state != ROOM_OPEN:
                return True
    return False


def _host_lost(db: Session, room: WatchRoom, rt: RoomRuntime, host_uid: str, now: int,
               out: Outbox) -> bool:
    """The host's presence has been gone for 60 s. The ROLE passes (per the Q3
    policy) to a member who is actually here; the old host stays a member, as an
    away one, until the 5-minute drop. With nobody else here there is nobody to
    hand it to and nothing changes. Returns True when the room ended."""
    here = [(m, u) for m, u in _joined_rows(db, room.id)
            if str(u.id) != host_uid and live_hub.hub.has_stream(u.id)]
    decision = room_policy.on_host_leaves([
        room_policy.Seat(u.id, m.joined_at, bool(m.can_control)) for m, u in here]) if here else None
    if decision is None:
        return False
    if decision.action == "transfer" and decision.new_host_user_id is not None:
        room.host_user_id = decision.new_host_user_id
        db.flush()
        rt.presence.pop(host_uid, None)
        _publish_members(db, room, rt, out)
        return False
    _end_room(db, room, rt, decision.reason or "host_left", out)
    return True


def _presence_pass(db: Session, room: WatchRoom, rt: RoomRuntime, brain: RoomBrain, now: int,
                   grace: bool, out: Outbox) -> None:
    hub = live_hub.hub
    emits: list[Emit] = []
    # Clients whose stream closed: out of the wait-set now, forgotten after 30 s.
    for c in list(brain.clients.values()):
        if hub.is_bound(c.user_id, c.client_id):
            rt.unbound_since.pop(c.client_id, None)
            continue
        since = rt.unbound_since.setdefault(c.client_id, now)
        if c.state != AWAY:
            emits.extend(brain.mark_away(c.client_id, now))
        if now - since >= CLIENT_DROP_MS:
            emits.extend(brain.drop_client(c.client_id, now))
            rt.unbound_since.pop(c.client_id, None)
    _apply_emits(db, room, rt, emits, out)
    changed = False
    anyone_here = False
    for m, u in _joined_rows(db, room.id):
        uid = str(u.id)
        if hub.has_stream(u.id):
            rt.last_here[uid] = now
            anyone_here = True
        else:
            rt.last_here.setdefault(uid, now)
        away_ms = now - rt.last_here[uid]
        label = "away" if away_ms >= PRESENCE_AWAY_MS else "here"
        if rt.presence.get(uid) != label:
            rt.presence[uid] = label
            changed = True
        if grace:
            continue
        if room.host_user_id == u.id and away_ms >= HOST_LOST_MS:
            if _host_lost(db, room, rt, uid, now, out):
                return
        if away_ms >= MEMBER_DROP_MS:
            _leave_member(db, room, rt, m, MEMBER_LEFT, out)
            if room.state != ROOM_OPEN:
                return
    if changed:
        _publish_members(db, room, rt, out)
    if anyone_here:
        rt.nobody_here_since = None
    elif rt.nobody_here_since is None:
        rt.nobody_here_since = now
    elif not grace and now - rt.nobody_here_since >= EMPTY_END_MS:
        _end_room(db, room, rt, "empty", out)


# ---- admin ----------------------------------------------------------------------
ADMIN_LIST_DEFAULT = 100
ADMIN_LIST_MAX = 500


def admin_list(db: Session, *, limit: int = ADMIN_LIST_DEFAULT,
               before: uuid.UUID | None = None) -> list[dict]:
    """Rooms, open or ended, newest first, one page. Nothing expires (Q5): an ended
    room stays until an admin deletes it, so the list pages (A6): `limit` rows
    (default 100, max 500), and `before` = the id of the last room of the previous
    page. Keyset on (created_at, id), so a page never repeats or skips a room."""
    limit = max(1, min(int(limit), ADMIN_LIST_MAX))
    q = (select(WatchRoom, User).join(User, User.id == WatchRoom.host_user_id)
         .order_by(WatchRoom.created_at.desc(), WatchRoom.id.desc()))
    if before is not None:
        anchor = db.get(WatchRoom, before)
        if anchor is None:
            return []
        q = q.where(or_(WatchRoom.created_at < anchor.created_at,
                        and_(WatchRoom.created_at == anchor.created_at, WatchRoom.id < anchor.id)))
    rows = db.execute(q.limit(limit)).all()
    out = []
    for room, host in rows:
        ended = _utc(room.ended_at)
        members = db.scalar(select(func.count()).select_from(RoomMember).where(
            RoomMember.room_id == room.id, RoomMember.status == MEMBER_JOINED)) or 0
        messages = db.scalar(select(func.count()).select_from(RoomMessage).where(
            RoomMessage.room_id == room.id, RoomMessage.deleted_at.is_(None))) or 0
        out.append({
            "id": str(room.id),
            "host": {"id": str(host.id), "display_name": clean_name(host.display_name)},
            "title": clean_title(room.title),
            "media_kind": room.media_kind,
            "state": room.state,
            "ended_reason": room.ended_reason,
            "members": members,
            "messages": messages,
            "created_at": _utc(room.created_at),
            "ended_at": ended,
        })
    return out


def admin_end(db: Session, room_id: uuid.UUID) -> None:
    out = Outbox()
    with room_lock(db, room_id) as (rt, row):
        if row is None:
            raise _not_found()
        if row.state == ROOM_OPEN:
            _end_room(db, row, rt, "admin", out)
        db.commit()
    forget_runtime(room_id)
    out.flush()
