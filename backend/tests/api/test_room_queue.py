"""Music rooms (Range E, spec v2.1 A4.2): the shared queue, its limits and access rules,
and the server-scheduled handover on an injected clock. The negative controls at the
bottom run the same scenarios against a mutant that must fail them."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.media_file import MediaKind
from app.models.room import RoomQueueItem, WatchRoom
from app.services import room_clock, room_limits, room_queue, rooms
from app.services.room_clock import LEAD_MS, RoomBrain
from app.services.room_limits import RateLimited

from tests.rooms_support import (
    drain, enable_rooms, hide_library, mk_library, mk_movie_file, mk_track_file, mk_user,
    open_stream,
)

T0 = 70_000_000


class World:
    pass


@pytest.fixture()
def w(db_session, monkeypatch):
    db = db_session
    enable_rooms(db)
    room_limits.windows.reset()
    w = World()
    w.db = db
    w.clock = [T0]
    monkeypatch.setattr(rooms, "clock_ms", lambda: w.clock[0])
    w.host, w.b, w.c = mk_user(db, "host"), mk_user(db, "bee"), mk_user(db, "cee")
    w.lib = mk_library(db)
    w.hidden = mk_user(db, "hid")
    w.tracks = [mk_track_file(db, title=f"Song {i}", duration_sec=d)
                for i, d in enumerate((200, 180, 240, 90), start=1)]
    w.A, w.B, w.C, w.D = w.tracks
    snap = rooms.create_room(db, w.host, w.A.id)
    w.id = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, w.host, w.id, [w.b.id, w.c.id])
    rooms.join_room(db, w.b, w.id)
    rooms.join_room(db, w.c, w.id)
    w.streams, w.cid, w.user = {}, {}, {"host": w.host, "b": w.b, "c": w.c}
    for name, u in w.user.items():
        w.streams[name], w.cid[name] = open_stream(u)
    for s in w.streams.values():
        drain(s)
    return w


def add(w, user, *files):
    return room_queue.add(w.db, user, w.id, [f.id for f in files])


def snap(w, user=None):
    return rooms.get_snapshot(w.db, user or w.host, w.id)


def state(w):
    return snap(w)["state"]


def cmd(w, ctype, pos=None, user=None):
    return rooms.apply_command(w.db, user or w.host, w.id, str(uuid.uuid4()), ctype, pos)


def titles(q):
    return [i["title"] for i in q]


def events(w, who, type_):
    return [e for e in drain(w.streams[who]) if e.type == type_]


def tick(w, at):
    w.clock[0] = at
    rooms.tick_all(w.db, at)


def err(fn):
    """(status, code) of the RoomError `fn` raises; asserts that it raises one."""
    try:
        fn()
    except rooms.RoomError as e:
        return (e.status, e.code)
    assert False, "no RoomError raised"


def start_playing(w):
    """Host presses play at T0; the track's own clock starts LEAD later."""
    cmd(w, "play")
    return T0 + LEAD_MS


# ---- the queue -----------------------------------------------------------------------
def test_a_music_room_starts_with_its_playing_track_as_the_only_queue_item(w):
    s = snap(w)
    assert [i["current"] for i in s["queue"]] == [True]
    assert s["queue"][0]["media_file_id"] == str(w.A.id)
    assert s["queue"][0]["title"] == "Test Artist - Song 1" and s["queue"][0]["duration_ms"] == 200_000
    assert s["queue_rev"] == 1
    assert (s["state"]["next_media_file_id"], s["state"]["handover_at_ms"]) == (None, None)


def test_a_video_room_has_an_empty_queue_and_no_handover(db_session):
    db = db_session
    enable_rooms(db)
    host = mk_user(db, "vhost")
    snap_ = rooms.create_room(db, host, mk_movie_file(db).id)
    assert (snap_["queue"], snap_["queue_rev"]) == ([], 0)
    assert (snap_["state"]["next_media_file_id"], snap_["state"]["handover_at_ms"]) == (None, None)
    assert err(lambda: room_queue.add(db, host, uuid.UUID(snap_["room"]["id"]), [uuid.uuid4()])) == (
        409, "not_music_room")


def test_a_controller_adds_removes_and_moves_and_queue_rev_never_skips(w):
    rooms.set_member_control(w.db, w.host, w.id, w.b.id, True)
    revs = [snap(w)["queue_rev"]]
    out = add(w, w.b, w.B, w.C)                      # one call is one revision
    revs.append(out["queue_rev"])
    assert titles(out["queue"]) == ["Test Artist - Song 1", "Test Artist - Song 2", "Test Artist - Song 3"]
    ids = [i["id"] for i in out["queue"]]
    out = room_queue.move(w.db, w.b, w.id, uuid.UUID(ids[2]), 1)
    revs.append(out["queue_rev"])
    assert [i["id"] for i in out["queue"]] == [ids[0], ids[2], ids[1]]
    out = room_queue.remove(w.db, w.host, w.id, uuid.UUID(ids[2]))
    revs.append(out["queue_rev"])
    assert [i["id"] for i in out["queue"]] == [ids[0], ids[1]]
    assert revs == [1, 2, 3, 4]
    assert out["next_media_file_id"] == str(w.B.id)


def test_a_member_without_control_cannot_touch_the_queue(w):
    assert err(lambda: add(w, w.b, w.B)) == (403, "no_control")
    first = add(w, w.host, w.B)["queue"]
    assert err(lambda: room_queue.move(w.db, w.b, w.id, uuid.UUID(first[1]["id"]), 1)) == (403, "no_control")
    assert err(lambda: room_queue.remove(w.db, w.b, w.id, uuid.UUID(first[1]["id"]))) == (403, "no_control")
    rooms.patch_room(w.db, w.host, w.id, everyone_controls=True)      # Everyone can control
    assert titles(add(w, w.b, w.C)["queue"])[-1] == "Test Artist - Song 3"


def test_a_stranger_gets_404_never_403_on_the_queue(w):
    out = mk_user(w.db, "outsider")
    assert err(lambda: add(w, out, w.B)) == (404, "room_not_found")
    assert err(lambda: room_queue.remove(w.db, out, w.id, uuid.uuid4())) == (404, "room_not_found")


def test_add_refuses_what_the_caller_cannot_watch_with_the_unknown_id_answer(w):
    lib = mk_library(w.db)
    secret = mk_track_file(w.db, title="Secret", library=lib)
    hide_library(w.db, w.host, lib)
    hidden = err(lambda: add(w, w.host, secret))
    unknown = err(lambda: room_queue.add(w.db, w.host, w.id, [uuid.uuid4()]))
    assert hidden == unknown == (404, "media_not_found")
    assert len(snap(w)["queue"]) == 1


def test_add_is_all_or_nothing_and_only_tracks_play(w):
    movie = mk_movie_file(w.db)
    pod = mk_movie_file(w.db, kind=MediaKind.podcast_episode)
    assert err(lambda: add(w, w.host, w.B, movie)) == (422, "kind_not_supported")
    assert err(lambda: add(w, w.host, pod)) == (422, "kind_not_supported")
    assert err(lambda: add(w, w.host, mk_track_file(w.db, ready=False))) == (422, "not_ready")
    assert err(lambda: add(w, w.host, mk_track_file(w.db, duration_sec=0))) == (422, "not_ready")
    assert len(snap(w)["queue"]) == 1                 # the good first id was not kept


def test_the_101st_item_is_409_queue_full_and_deleting_frees_room(w):
    for _ in range(2):
        room_limits.windows.reset()
        add(w, w.host, *[mk_track_file(w.db) for _ in range(49)])      # 1 + 49 + 49 = 99
    room_limits.windows.reset()
    assert len(add(w, w.host, w.B)["queue"]) == 100
    assert err(lambda: add(w, w.host, w.C)) == (409, "queue_full")
    assert len(snap(w)["queue"]) == 100
    last = snap(w)["queue"][-1]["id"]
    room_queue.remove(w.db, w.host, w.id, uuid.UUID(last))
    assert len(add(w, w.host, w.C)["queue"]) == 100


def test_queue_edits_are_rate_limited_per_user_and_room(w):
    for _ in range(room_limits.QUEUE[0]):
        add(w, w.host, w.B)
        if len(snap(w)["queue"]) >= 90:
            break
    room_limits.windows.reset()
    hits = 0
    with pytest.raises(RateLimited):
        for _ in range(room_limits.QUEUE[0] + 1):
            room_queue.move(w.db, w.host, w.id, uuid.UUID(snap(w)["queue"][1]["id"]), 2)
            hits += 1
    assert hits == room_limits.QUEUE[0]


def test_move_keeps_the_playing_item_first_and_refuses_to_move_it(w):
    q = add(w, w.host, w.B, w.C, w.D)["queue"]
    ids = [uuid.UUID(i["id"]) for i in q]
    assert err(lambda: room_queue.move(w.db, w.host, w.id, ids[0], 2)) == (409, "current_item")
    out = room_queue.move(w.db, w.host, w.id, ids[3], 0)          # index 0 is the playing item: clamps to 1
    assert [i["id"] for i in out["queue"]][:2] == [str(ids[0]), str(ids[3])]
    out = room_queue.move(w.db, w.host, w.id, ids[3], 99)         # past the end: last
    assert out["queue"][-1]["id"] == str(ids[3])
    rev = out["queue_rev"]
    assert room_queue.move(w.db, w.host, w.id, ids[3], 99)["queue_rev"] == rev      # no change, no bump
    assert err(lambda: room_queue.move(w.db, w.host, w.id, uuid.uuid4(), 1)) == (404, "item_not_found")


def test_an_item_of_another_room_is_item_not_found(w):
    other_host = mk_user(w.db, "other")
    other = rooms.create_room(w.db, other_host, mk_track_file(w.db).id)
    oid = uuid.UUID(other["room"]["id"])
    foreign = uuid.UUID(other["queue"][0]["id"])
    assert err(lambda: room_queue.remove(w.db, w.host, w.id, foreign)) == (404, "item_not_found")
    assert err(lambda: room_queue.move(w.db, w.host, w.id, foreign, 1)) == (404, "item_not_found")
    assert len(snap(w)["queue"]) == 1 and oid != w.id


def test_titles_in_the_queue_are_cleaned_text(w):
    evil = mk_track_file(w.db, title="<img src=x onerror=alert(1)>\u202e\u200b", artist="<script>alert(1)</script>")
    out = add(w, w.host, evil)
    t = out["queue"][1]["title"]
    assert "\u202e" not in t and "\u200b" not in t
    assert t == "<script>alert(1)</script> - <img src=x onerror=alert(1)>"       # text, never markup


def test_queue_changes_reach_the_joined_members_only(w):
    invitee = mk_user(w.db, "inv")
    rooms.invite(w.db, w.host, w.id, [invitee.id])
    si, _ = open_stream(invitee)
    outsider = mk_user(w.db, "out")
    so, _ = open_stream(outsider)
    drain(si), drain(so)
    for s in w.streams.values():
        drain(s)
    add(w, w.host, w.B)
    for who in ("host", "b", "c"):
        ev = events(w, who, "room.queue")
        assert len(ev) == 1
        d = ev[0].data
        assert d["room_id"] == str(w.id) and d["queue_rev"] == 2
        assert d["next_media_file_id"] == str(w.B.id) and len(d["queue"]) == 2
    assert not [e for e in drain(si) if e.type == "room.queue"]
    assert not drain(so)


def test_removing_the_playing_item_advances_and_the_last_item_cannot_be_removed(w):
    only = snap(w)["queue"][0]["id"]
    assert err(lambda: room_queue.remove(w.db, w.host, w.id, uuid.UUID(only))) == (409, "no_next")
    assert len(snap(w)["queue"]) == 1
    add(w, w.host, w.B)
    start_playing(w)
    rev = state(w)["rev"]
    for st in w.streams.values():
        drain(st)
    out = room_queue.remove(w.db, w.host, w.id, uuid.UUID(only))
    s = snap(w)
    assert s["room"]["media_file_id"] == str(w.B.id) and s["room"]["title"] == "Test Artist - Song 2"
    assert (s["state"]["rev"], s["state"]["playing"], s["state"]["anchor_pos_ms"]) == (rev + 1, True, 0)
    assert s["state"]["anchor_server_ms"] == T0 + LEAD_MS            # a manual advance is a load with LEAD
    assert [i["current"] for i in out["queue"]] == [True] and out["queue"][0]["media_file_id"] == str(w.B.id)
    ev = events(w, "b", "room.state")
    assert [e.data["cmd"] for e in ev] == ["load"]


def test_next_in_a_music_room_advances_the_queue_and_an_empty_queue_is_no_next(w):
    assert err(lambda: cmd(w, "next")) == (409, "no_next")
    add(w, w.host, w.B, w.C)
    out = cmd(w, "next")
    assert out["room"]["media_file_id"] == str(w.B.id)
    assert out["state"]["next_media_file_id"] == str(w.C.id)
    assert [i["current"] for i in snap(w)["queue"]] == [True, False]       # Song 1 was dropped
    out = cmd(w, "next")
    assert out["room"]["media_file_id"] == str(w.C.id)
    assert err(lambda: cmd(w, "next")) == (409, "no_next")


def test_a_track_room_made_before_the_queue_existed_gets_its_playing_item_on_first_use(w):
    s = snap(w)
    from sqlalchemy import delete

    w.db.execute(delete(RoomQueueItem))
    room = w.db.get(WatchRoom, w.id)
    room.queue_current_id, room.queue_rev = None, 0
    w.db.commit()
    out = add(w, w.host, w.B)
    assert [i["current"] for i in out["queue"]] == [True, False]
    assert out["queue"][0]["media_file_id"] == s["room"]["media_file_id"]


def test_an_admin_room_delete_leaves_no_queue_rows(w):
    add(w, w.host, w.B)
    rooms.end_room(w.db, w.host, w.id)
    from app.services import room_chat

    admin = mk_user(w.db, "adm", role="admin")
    room_chat.admin_delete_room(w.db, admin, w.id)
    assert w.db.scalars(select(RoomQueueItem)).all() == []


# ---- the handover, on an injected clock ----------------------------------------------------
def _handover_world(w):
    add(w, w.host, w.B, w.C)
    anchor = start_playing(w)
    return anchor, anchor + 200_000                 # (track starts, track 1 ends)


def scenario_handover_is_anchored_at_the_boundary(w):
    anchor, boundary = _handover_world(w)
    s = state(w)
    assert (s["handover_at_ms"], s["next_media_file_id"]) == (boundary, str(w.B.id))
    rev = s["rev"]
    for st in w.streams.values():
        drain(st)
    tick(w, boundary + 1_700)                       # the ticker runs 1.7 s late
    s = state(w)
    assert s["anchor_server_ms"] == boundary        # the boundary to the millisecond, never "now"
    assert (s["rev"], s["playing"], s["anchor_pos_ms"]) == (rev + 1, True, 0)
    assert snap(w)["room"]["media_file_id"] == str(w.B.id)
    assert (s["next_media_file_id"], s["handover_at_ms"]) == (str(w.C.id), boundary + 180_000)
    return boundary


def test_the_handover_starts_the_next_track_exactly_at_the_boundary(w):
    boundary = scenario_handover_is_anchored_at_the_boundary(w)
    ev = events(w, "c", "room.state")
    assert [(e.data["cmd"], e.data["anchor_server_ms"]) for e in ev] == [("load", boundary)]
    q = snap(w)["queue"]
    assert [i["current"] for i in q] == [True, False] and q[0]["media_file_id"] == str(w.B.id)


def test_every_handover_is_exact_and_chained_when_the_server_stalls(w):
    add(w, w.host, w.D)                                         # Song 1 (200 s) then Song 4 (90 s)
    add(w, w.host, w.D)
    anchor = start_playing(w)
    tick(w, anchor + 200_000 + 90_000 + 5_000)                  # two boundaries passed
    s = state(w)
    assert s["anchor_server_ms"] == anchor + 290_000 and snap(w)["room"]["media_file_id"] == str(w.D.id)
    assert [i["current"] for i in snap(w)["queue"]] == [True]


def scenario_pause_cancels_the_handover(w):
    anchor, boundary = _handover_world(w)
    w.clock[0] = anchor + 50_000
    paused = cmd(w, "pause")["state"]
    assert (paused["handover_at_ms"], paused["playing"]) == (None, False)
    tick(w, boundary + 10_000)
    assert snap(w)["room"]["media_file_id"] == str(w.A.id)       # still the same track
    w.clock[0] = boundary + 20_000
    resumed = cmd(w, "play")["state"]
    assert resumed["anchor_pos_ms"] == 50_000
    assert resumed["handover_at_ms"] == boundary + 20_000 + LEAD_MS + 150_000
    return resumed


def test_pause_cancels_the_handover_and_play_reschedules_from_the_held_position(w):
    scenario_pause_cancels_the_handover(w)


def test_a_seek_recomputes_the_handover(w):
    anchor, boundary = _handover_world(w)
    w.clock[0] = anchor + 10_000
    s = cmd(w, "seek", 5_000)["state"]                           # back to near the start: later boundary
    new_boundary = w.clock[0] + LEAD_MS + 195_000
    assert s["handover_at_ms"] == new_boundary and new_boundary > boundary
    tick(w, boundary + 1_000)                                    # the OLD boundary passes: nothing happens
    assert snap(w)["room"]["media_file_id"] == str(w.A.id)
    tick(w, new_boundary + 1)
    assert snap(w)["room"]["media_file_id"] == str(w.B.id) and state(w)["anchor_server_ms"] == new_boundary


def test_a_command_after_the_boundary_acts_on_the_new_track_without_waiting_for_the_ticker(w):
    anchor, boundary = _handover_world(w)
    w.clock[0] = boundary + 3_000
    out = cmd(w, "pause")
    assert out["room"]["media_file_id"] == str(w.B.id)
    assert (out["state"]["playing"], out["state"]["anchor_pos_ms"]) == (False, 3_000)


def test_editing_the_next_item_changes_next_media_file_id_and_its_event(w):
    add(w, w.host, w.B, w.C)
    start_playing(w)
    for s in w.streams.values():
        drain(s)
    q = snap(w)["queue"]
    assert state(w)["next_media_file_id"] == str(w.B.id)
    room_queue.remove(w.db, w.host, w.id, uuid.UUID(q[1]["id"]))
    ev = events(w, "b", "room.queue")
    assert len(ev) == 1 and ev[0].data["next_media_file_id"] == str(w.C.id)
    assert ev[0].data["handover_at_ms"] == T0 + LEAD_MS + 200_000
    assert state(w)["next_media_file_id"] == str(w.C.id)


def test_an_emptied_queue_ends_playback_at_the_end_of_the_track_and_the_room_stays_open(w):
    anchor = start_playing(w)
    tick(w, anchor + 200_000 + 500)
    s = snap(w)
    assert s["room"]["state"] == "open"
    assert (s["state"]["playing"], s["state"]["anchor_pos_ms"]) == (False, 200_000)
    assert s["room"]["media_file_id"] == str(w.A.id)


def test_unplayable_items_are_skipped_and_dropped_at_the_handover(w):
    gone = mk_track_file(w.db, title="Gone")
    add(w, w.host, w.B, gone, w.C)
    gone.missing_since = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    w.db.commit()
    anchor = start_playing(w)
    assert state(w)["next_media_file_id"] == str(w.B.id)
    tick(w, anchor + 200_000 + 100)
    tick(w, anchor + 200_000 + 180_000 + 100)                    # Song 2 ends: Gone is skipped, Song 3 plays
    s = snap(w)
    assert s["room"]["media_file_id"] == str(w.C.id)
    assert state(w)["anchor_server_ms"] == anchor + 380_000
    assert [i["current"] for i in s["queue"]] == [True]


def test_a_member_who_cannot_see_the_next_track_stays_and_is_not_removed_at_the_handover(w):
    secret = mk_track_file(w.db, title="Secret", library=w.lib)
    hide_library(w.db, w.b, w.lib)
    add(w, w.host, secret, w.C)
    anchor = start_playing(w)
    for s in w.streams.values():
        drain(s)
    tick(w, anchor + 200_000 + 100)
    assert events(w, "b", "room.removed") == []              # Jon, 12-26: the member stays
    members = [m["id"] for m in snap(w)["members"]]
    assert str(w.b.id) in members and str(w.c.id) in members
    assert snap(w)["room"]["media_file_id"] == str(secret.id)
    assert snap(w, w.b)["room"]["media_file_id"] is None     # but is not told which file


def test_a_joiner_mid_track_lands_inside_the_window_and_a_joiner_at_the_boundary_gets_the_new_track(w):
    anchor, boundary = _handover_world(w)
    late = mk_user(w.db, "late")
    rooms.invite(w.db, w.host, w.id, [late.id])
    w.clock[0] = anchor + 100_000
    s = rooms.join_room(w.db, late, w.id)
    here = s["state"]["anchor_pos_ms"] + (w.clock[0] - s["state"]["anchor_server_ms"])
    assert abs(here - 100_000) <= 8_000 and s["room"]["media_file_id"] == str(w.A.id)
    other = mk_user(w.db, "late2")
    rooms.invite(w.db, w.host, w.id, [other.id])
    w.clock[0] = boundary + 400                                  # the ticker has not run yet
    s = rooms.join_room(w.db, other, w.id)
    assert s["room"]["media_file_id"] == str(w.B.id)
    assert s["state"]["anchor_server_ms"] == boundary


def test_a_host_leave_during_playback_passes_the_host_and_the_music_continues(w):
    anchor, boundary = _handover_world(w)
    rooms.leave(w.db, w.host, w.id)
    s = snap(w, w.b)
    assert s["room"]["host_user_id"] in (str(w.b.id), str(w.c.id))
    tick(w, boundary + 100)
    s = snap(w, w.b)
    assert s["room"]["media_file_id"] == str(w.B.id) and s["state"]["playing"] is True
    assert s["state"]["anchor_server_ms"] == boundary


def _ready_everyone(w, pos):
    for who in ("host", "b", "c"):
        rooms.report_sync(w.db, w.user[who], w.id, client_id=w.cid[who], state="ready",
                          has_player=True, pos_ms=pos, rev=0)


def test_a_member_still_loading_the_next_track_at_the_boundary_holds_the_room_normally(w):
    anchor, boundary = _handover_world(w)
    w.clock[0] = anchor + 5_000
    _ready_everyone(w, 5_000)
    tick(w, boundary + 100)
    w.clock[0] = boundary + 300
    rooms.report_sync(w.db, w.b, w.id, client_id=w.cid["b"], state="buffering", has_player=True,
                      pos_ms=0, rev=state(w)["rev"])
    s = state(w)
    assert s["hold"] is not None and s["hold"]["reason"] == "buffering" and s["playing"] is False
    assert s["handover_at_ms"] is None                           # a hold cancels the schedule


def test_a_tv_member_without_a_player_never_creates_a_hold_at_the_boundary(w):
    anchor, boundary = _handover_world(w)
    w.clock[0] = anchor + 5_000
    _ready_everyone(w, 5_000)
    tick(w, boundary + 100)
    w.clock[0] = boundary + 300
    rooms.report_sync(w.db, w.c, w.id, client_id=w.cid["c"], state="buffering", has_player=False,
                      pos_ms=0, rev=state(w)["rev"])
    assert state(w)["hold"] is None and state(w)["playing"] is True


# ---- negative controls: the same scenarios against a mutant must fail ------------------------
def test_mutant_handover_anchored_at_now_fails_the_exact_boundary_scenario(w, monkeypatch):
    def at_now(self, media_file_id, duration_ms, at_ms, now_ms, by=None):
        s = self.state
        s.media_file_id, s.duration_ms, s.anchor_pos_ms = media_file_id, duration_ms, 0
        s.anchor_server_ms, s.playing = now_ms, True            # "now", the rejected design
        return [self._bump(now_ms, "load", by)]

    monkeypatch.setattr(RoomBrain, "handover", at_now)
    with pytest.raises(AssertionError):
        scenario_handover_is_anchored_at_the_boundary(w)


def test_mutant_a_handover_that_pause_does_not_cancel_fails_the_pause_scenario(w, monkeypatch):
    real = room_clock.handover_at

    def ignores_pause(state, has_next):
        if not has_next or state.duration_ms <= 0:
            return None
        return state.anchor_server_ms + max(0, state.duration_ms - state.anchor_pos_ms)

    monkeypatch.setattr(room_clock, "handover_at", ignores_pause)
    with pytest.raises(AssertionError):
        scenario_pause_cancels_the_handover(w)
    monkeypatch.setattr(room_clock, "handover_at", real)


def test_mutant_without_can_watch_at_add_fails_the_hidden_track_scenario(w, monkeypatch):
    lib = mk_library(w.db)
    secret = mk_track_file(w.db, title="Secret", library=lib)
    hide_library(w.db, w.host, lib)
    monkeypatch.setattr(rooms, "watch_denial", lambda db, user, mf: None)
    with pytest.raises(AssertionError):
        assert err(lambda: add(w, w.host, secret)) == (404, "media_not_found")


def test_mutant_without_the_controller_check_fails_the_no_control_scenario(w, monkeypatch):
    monkeypatch.setattr(rooms, "has_control", lambda room, member: True)
    with pytest.raises(AssertionError):
        assert err(lambda: add(w, w.b, w.B)) == (403, "no_control")
