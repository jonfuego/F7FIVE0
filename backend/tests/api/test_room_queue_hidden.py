"""Music rooms: a track in a library hidden from a member (Range E fix round 1, Checker B1,
Jon's decision 12-26). To that member the item is "Hidden song" with no artist, title,
file id or duration (only the opaque per-item id), `next_media_file_id` is withheld, the
playing file is withheld while it plays, and they stay in the room on the room clock.
Every path that carries the queue is checked: the `room.queue` and `room.state` events,
the snapshot (GET), command and sync replies and the queue routes' own answers. The
negative controls at the bottom run the same scenarios against a mutant that must fail."""
from __future__ import annotations

import json
import uuid

import pytest

from app.services import room_queue, rooms

from tests.api.test_room_queue import (  # noqa: F401  (fixture `w` and helpers)
    T0, _ready_everyone, add, cmd, events, snap, start_playing, state, tick, w,
)
from tests.rooms_support import drain, hide_library, mk_track_file, mk_user

HIDDEN_TITLE = "Hidden song"        # the contract's literal, not imported from the code under test
SECRET_TITLE, SECRET_ARTIST, SECRET_SEC = "Secret Song", "Hidden Artist", 123


def _secret(w):
    return mk_track_file(w.db, title=SECRET_TITLE, artist=SECRET_ARTIST,
                         duration_sec=SECRET_SEC, library=w.lib)


def _dump(*things) -> str:
    return json.dumps(things, default=str)


def _assert_nothing_of_it(w, secret, *seen):
    text = _dump(*seen)
    for needle in (str(secret.id), SECRET_TITLE, SECRET_ARTIST, str(w.lib.id)):
        assert needle not in text, f"{needle!r} reached the member who cannot see it"


def _hidden_rows(queue):
    return [i for i in queue if i["hidden"]]


# ---- the Checker's probe, plus every other path ------------------------------------------
def scenario_queue_paths_hide_the_item(w):
    secret = _secret(w)
    hide_library(w.db, w.b, w.lib)
    for s in w.streams.values():
        drain(s)
    routed = add(w, w.host, secret, w.C)                 # the host's own answer
    ev = {who: drain(w.streams[who]) for who in ("host", "b", "c")}
    b_queue = [e for e in ev["b"] if e.type == "room.queue"]
    assert len(b_queue) == 1
    d = b_queue[0].data
    assert [i["title"] for i in d["queue"]] == ["Test Artist - Song 1", HIDDEN_TITLE, "Test Artist - Song 3"]
    hid = _hidden_rows(d["queue"])
    assert len(hid) == 1
    assert (hid[0]["media_file_id"], hid[0]["duration_ms"], hid[0]["current"]) == (None, 0, False)
    assert hid[0]["id"] and hid[0]["id"] != str(secret.id)           # the opaque per-item id
    assert (d["next_media_file_id"], d["handover_at_ms"]) == (None, None)   # the next item is the hidden one
    # the snapshot (GET) and the other joined members' view
    gb, gh = snap(w, w.b), snap(w, w.host)
    assert [i["title"] for i in gb["queue"]] == [i["title"] for i in d["queue"]]
    assert gb["state"]["next_media_file_id"] is None
    assert gh["state"]["next_media_file_id"] == str(secret.id)       # control: the host sees it
    assert [i["title"] for i in gh["queue"]][1] == f"{SECRET_ARTIST} - {SECRET_TITLE}"
    assert gh["queue"][1]["media_file_id"] == str(secret.id) and gh["queue"][1]["duration_ms"] == SECRET_SEC * 1000
    host_q = [e for e in ev["host"] if e.type == "room.queue"][0].data
    assert host_q["next_media_file_id"] == str(secret.id)
    assert [e for e in ev["c"] if e.type == "room.queue"][0].data["queue"][1]["media_file_id"] == str(secret.id)
    assert routed["queue"][1]["media_file_id"] == str(secret.id)    # the caller can see it
    # a member's own route answer is built for that member too
    w.db.expire_all()
    from app.services import room_limits
    room_limits.windows.reset()
    rooms.set_member_control(w.db, w.host, w.id, w.b.id, True)
    for s in w.streams.values():
        drain(s)
    mine = room_queue.move(w.db, w.b, w.id, uuid.UUID(gb["queue"][2]["id"]), 1)
    assert mine["next_media_file_id"] == str(w.C.id)                 # C moved ahead of the hidden item
    assert _hidden_rows(mine["queue"]) and mine["queue"][2]["media_file_id"] is None
    _assert_nothing_of_it(w, secret, ev["b"], gb, mine, [e for e in drain(w.streams["b"])])
    return secret


def test_a_member_who_cannot_see_a_queued_track_gets_hidden_song_on_every_path(w):
    scenario_queue_paths_hide_the_item(w)


def scenario_playing_and_handover(w):
    secret = _secret(w)
    hide_library(w.db, w.b, w.lib)
    add(w, w.host, secret, w.C)
    anchor = start_playing(w)
    b1 = anchor + 200_000                       # Song 1 ends, the hidden track starts
    b2 = b1 + SECRET_SEC * 1000                 # the hidden track ends, Song 3 starts
    w.clock[0] = anchor + 5_000
    _ready_everyone(w, 5_000)
    for s in w.streams.values():
        drain(s)
    tick(w, b1 + 100)
    got = {who: drain(w.streams[who]) for who in ("host", "b", "c")}
    assert not [e for e in got["b"] if e.type == "room.removed"]       # b stays (Jon, 12-26)
    assert str(w.b.id) in [m["id"] for m in snap(w)["members"]]
    sb = [e for e in got["b"] if e.type == "room.state"]
    assert [e.data["cmd"] for e in sb] == ["load"] and sb[0].data["anchor_server_ms"] == b1
    assert sb[0].data["media_file_id"] is None                         # the playing file is withheld
    assert [e.data["media_file_id"] for e in got["c"] if e.type == "room.state"] == [str(secret.id)]
    # b's next item is Song 3, which b can see: preload on the room clock
    assert (sb[0].data["next_media_file_id"], sb[0].data["handover_at_ms"]) == (str(w.C.id), b2)
    gb = snap(w, w.b)
    assert gb["room"]["media_file_id"] is None and gb["room"]["title"] == HIDDEN_TITLE
    assert gb["state"]["media_file_id"] is None
    assert [i["title"] for i in gb["queue"] if i["current"]] == [HIDDEN_TITLE]
    assert snap(w, w.c)["room"]["media_file_id"] == str(secret.id)
    # a member with no player for it never holds the room, whatever the client reports
    rooms.report_sync(w.db, w.b, w.id, client_id=w.cid["b"], state="buffering", has_player=True,
                      pos_ms=0, rev=state(w)["rev"])
    s = state(w)
    assert s["hold"] is None and s["playing"] is True
    _assert_nothing_of_it(w, secret, sb, [e.data for e in got["b"]], gb)
    tick(w, b2 + 100)                                                  # on to Song 3, on the clock
    nb = [e for e in drain(w.streams["b"]) if e.type == "room.state"]
    assert [(e.data["media_file_id"], e.data["anchor_server_ms"]) for e in nb] == [(str(w.C.id), b2)]
    assert snap(w, w.b)["room"]["media_file_id"] == str(w.C.id)
    assert str(w.b.id) in [m["id"] for m in snap(w)["members"]]
    return secret


def test_a_hidden_track_plays_for_the_others_while_the_member_stays_and_rejoins_on_the_clock(w):
    scenario_playing_and_handover(w)


def test_a_command_and_a_sync_reply_to_the_member_withhold_the_playing_track(w):
    secret = _secret(w)
    hide_library(w.db, w.b, w.lib)
    rooms.patch_room(w.db, w.host, w.id, everyone_controls=True)
    add(w, w.host, secret)
    anchor = start_playing(w)
    tick(w, anchor + 200_000 + 100)
    out = cmd(w, "pause", user=w.b)                     # b has control and acts on the hidden track
    assert out["room"]["media_file_id"] is None and out["state"]["media_file_id"] is None
    assert out["room"]["title"] == HIDDEN_TITLE
    rep = rooms.report_sync(w.db, w.b, w.id, client_id=w.cid["b"], state="ready", has_player=True,
                            pos_ms=0, rev=out["state"]["rev"])
    assert rep["state"]["media_file_id"] is None
    _assert_nothing_of_it(w, secret, out, rep)


def test_an_admin_is_never_hidden_anything(w):
    secret = _secret(w)
    admin = mk_user(w.db, "adm2", role="admin")
    hide_library(w.db, admin, w.lib)                    # a deny row does not bind an admin
    rooms.invite(w.db, w.host, w.id, [admin.id])
    rooms.join_room(w.db, admin, w.id)
    add(w, w.host, secret)
    q = snap(w, admin)["queue"]
    assert q[1]["media_file_id"] == str(secret.id) and not q[1]["hidden"]


# ---- what stays true -------------------------------------------------------------------
def test_a_disabled_account_is_still_removed_from_a_music_room(w):
    w.b.is_active = False
    w.db.commit()
    w.clock[0] = T0 + rooms.ACCESS_CHECK_MS + 1_000
    rooms.tick_all(w.db, w.clock[0])
    assert [e.data["reason"] for e in events(w, "b", "room.removed")] == ["no_access"]


def test_a_library_hidden_from_a_member_mid_track_does_not_remove_them_from_a_music_room(w):
    w.A.library_id = w.lib.id                           # the playing track's own library
    w.db.commit()
    hide_library(w.db, w.b, w.lib)
    w.clock[0] = T0 + rooms.ACCESS_CHECK_MS + 1_000
    rooms.tick_all(w.db, w.clock[0])
    assert not events(w, "b", "room.removed")
    assert str(w.b.id) in [m["id"] for m in snap(w)["members"]]
    gb = snap(w, w.b)                                   # and sees it as a hidden song
    assert gb["room"]["title"] == HIDDEN_TITLE and gb["queue"][0]["title"] == HIDDEN_TITLE


def test_the_queue_still_works_for_everyone_who_sees_everything(w):
    out = add(w, w.host, w.B, w.C)
    assert [i["hidden"] for i in out["queue"]] == [False, False, False]
    assert out["queue"][1]["media_file_id"] == str(w.B.id) and out["next_media_file_id"] == str(w.B.id)


def test_a_music_room_state_is_never_built_without_a_member(w):
    from app.models.room import WatchRoom

    room = w.db.get(WatchRoom, w.id)
    with pytest.raises(ValueError):
        rooms.state_payload(room, rooms._load_brain(w.db, rooms.runtime(w.id), room).state, db=w.db)


# ---- negative controls: each mutant must fail the scenario ---------------------------------
def test_mutant_without_the_per_viewer_filter_fails_the_queue_scenario(w, monkeypatch):
    monkeypatch.setattr(room_queue.Viewer, "hides", lambda self, library_id: False)
    with pytest.raises(AssertionError):
        scenario_queue_paths_hide_the_item(w)


def test_mutant_one_payload_for_everyone_fails_the_queue_scenario(w, monkeypatch):
    def one_payload(db, room, st, out):                 # the rejected design (Checker B1): the host's view to all
        host = db.get(rooms.User, room.host_user_id)
        out.to(rooms._joined_ids(db, room.id), "room.queue",
               room_queue.queue_payload(db, room, st, room_queue.Viewer(db, host)))

    monkeypatch.setattr(room_queue, "publish", one_payload)
    with pytest.raises(AssertionError):
        scenario_queue_paths_hide_the_item(w)


def test_mutant_next_media_file_id_not_withheld_fails_the_queue_scenario(w, monkeypatch):
    real = room_queue.derived

    def leaky(db, room, st, viewer):
        nxt = room_queue.next_item(db, room)
        return {"next_media_file_id": str(nxt.media_file_id) if nxt else None,
                "handover_at_ms": room_queue.room_clock.handover_at(st, nxt is not None)}

    monkeypatch.setattr(room_queue, "derived", leaky)
    with pytest.raises(AssertionError):
        scenario_queue_paths_hide_the_item(w)
    monkeypatch.setattr(room_queue, "derived", real)


def test_mutant_the_playing_file_not_withheld_fails_the_handover_scenario(w, monkeypatch):
    monkeypatch.setattr(room_queue, "current_hidden", lambda db, room, viewer: False)
    with pytest.raises(AssertionError):
        scenario_playing_and_handover(w)


def test_mutant_a_member_without_access_removed_at_the_handover_fails_the_handover_scenario(w, monkeypatch):
    monkeypatch.setattr(rooms, "may_stay", lambda db, user, room, mf: rooms.can_watch(db, user, mf))
    with pytest.raises(AssertionError):
        scenario_playing_and_handover(w)


def test_mutant_a_hidden_viewer_report_that_can_hold_the_room_fails_the_handover_scenario(w, monkeypatch):
    real = room_queue.current_hidden

    def not_for_reports(db, room, viewer):
        import inspect

        if any(f.function == "report_sync" for f in inspect.stack()):
            return False
        return real(db, room, viewer)

    monkeypatch.setattr(room_queue, "current_hidden", not_for_reports)
    with pytest.raises(AssertionError):
        scenario_playing_and_handover(w)
