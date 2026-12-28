"""Room lifecycle at the service level: create, invite, join, leave, end, removal,
host transfer, room limits and the two policy functions in place (Q1, Q3)."""
from __future__ import annotations

import logging
import uuid

import pytest

from app.models.media_file import MediaKind, ScanState
from app.models.room import RoomMember, WatchRoom
from app.services import room_limits, room_policy, rooms
from app.services.room_limits import RateLimited
from sqlalchemy import select

from tests.rooms_support import (
    drain, enable_rooms, hide_library, mk_episode_files, mk_library, mk_movie_file, mk_track_file,
    mk_user, open_stream, types,
)


@pytest.fixture()
def world(db_session):
    db = db_session
    enable_rooms(db)
    w = type("W", (), {})()
    w.db = db
    w.host, w.b, w.c, w.d = (mk_user(db, n) for n in ("host", "bee", "cee", "dee"))
    w.movie = mk_movie_file(db)
    return w


def _create(w, user=None, **kw):
    return rooms.create_room(w.db, user or w.host, w.movie.id, **kw)


def _join(w, user, snap):
    return rooms.join_room(w.db, user, uuid.UUID(snap["room"]["id"]))


def _members(w, snap) -> dict[str, str]:
    return {m.user_id: m.status for m in w.db.scalars(
        select(RoomMember).where(RoomMember.room_id == uuid.UUID(snap["room"]["id"])))}


# ---- create -------------------------------------------------------------------------
def test_create_returns_a_paused_room_with_the_host_as_member(world):
    snap = _create(world, start_sec=30)
    assert snap["room"]["host_user_id"] == str(world.host.id)
    assert snap["room"]["media_kind"] == "movie"
    assert snap["state"]["playing"] is False and snap["state"]["rev"] == 0
    assert snap["state"]["anchor_pos_ms"] == 30_000
    assert [m["role"] for m in snap["members"]] == ["host"]
    assert snap["me"] == {"user_id": str(world.host.id), "is_host": True, "has_control": True}


def test_create_with_invites_sends_room_invite_events(world):
    sb, _ = open_stream(world.b)
    snap = _create(world, invite_user_ids=[world.b.id, world.c.id])
    ev = drain(sb)
    assert types(ev) == ["room.invite"]
    assert ev[0].data["room_id"] == snap["room"]["id"]
    assert ev[0].data["host"]["id"] == str(world.host.id)
    assert ev[0].data["title"] == "Test Movie (2020)"
    inv = rooms.list_invites(world.db, world.b)
    assert inv["count"] == 1 and inv["items"][0]["room_id"] == snap["room"]["id"]


def test_create_statuses_for_unknown_unsupported_and_not_ready(world):
    db = world.db
    with pytest.raises(rooms.RoomError) as e:
        rooms.create_room(db, world.host, uuid.uuid4())
    assert (e.value.status, e.value.code) == (404, "media_not_found")
    track = mk_movie_file(db, kind=MediaKind.podcast_episode)
    with pytest.raises(rooms.RoomError) as e:
        rooms.create_room(db, world.host, track.id)
    assert (e.value.status, e.value.code) == (422, "kind_not_supported")
    for bad in (mk_movie_file(db, ready=False), mk_movie_file(db, duration_sec=None),
                mk_movie_file(db, duration_sec=0), mk_movie_file(db, missing=True)):
        with pytest.raises(rooms.RoomError) as e:
            rooms.create_room(db, world.host, bad.id)
        assert (e.value.status, e.value.code) == (422, "not_ready")


def test_hidden_title_is_the_same_404_as_an_unknown_id_and_is_checked_first(world):
    db = world.db
    lib = mk_library(db)
    hidden = mk_movie_file(db, library=lib, ready=False)      # also not ready: access wins
    hide_library(db, world.b, lib)
    with pytest.raises(rooms.RoomError) as hid:
        rooms.create_room(db, world.b, hidden.id)
    with pytest.raises(rooms.RoomError) as unk:
        rooms.create_room(db, world.b, uuid.uuid4())
    assert (hid.value.status, hid.value.code, hid.value.headers) == \
           (unk.value.status, unk.value.code, unk.value.headers) == (404, "media_not_found", {})


def test_one_open_room_per_host_and_one_joined_room_per_user(world):
    snap = _create(world)
    with pytest.raises(rooms.RoomError) as e:
        _create(world)
    assert e.value.code == "already_in_room"                  # the host is joined in it
    rooms.invite(world.db, world.host, uuid.UUID(snap["room"]["id"]), [world.b.id])
    _join(world, world.b, snap)
    with pytest.raises(rooms.RoomError) as e:
        _create(world, world.b)
    assert e.value.code == "already_in_room"
    rooms.leave(world.db, world.host, uuid.UUID(snap["room"]["id"]))   # b becomes host
    again = _create(world)                                     # a left host is free to host anew
    assert again["room"]["id"] != snap["room"]["id"]


def test_room_open_when_a_host_with_an_open_room_is_not_joined(world):
    """The partial index and the pre-check agree: an open room hosted by the
    caller, whatever their member row says, blocks a second one."""
    snap = _create(world)
    row = world.db.get(WatchRoom, uuid.UUID(snap["room"]["id"]))
    m = world.db.scalar(select(RoomMember).where(RoomMember.room_id == row.id,
                                                 RoomMember.user_id == world.host.id))
    m.status = "left"
    world.db.commit()
    with pytest.raises(rooms.RoomError) as e:
        _create(world)
    assert e.value.code == "room_open"


def test_disabled_feature_is_404_feature_disabled_everywhere(world):
    from tests.rooms_support import disable_rooms
    disable_rooms(world.db)
    for call in (lambda: _create(world), lambda: rooms.current_room(world.db, world.host),
                 lambda: rooms.list_invites(world.db, world.host),
                 lambda: rooms.people(world.db, world.host, world.movie.id)):
        with pytest.raises(rooms.RoomError) as e:
            call()
        assert (e.value.status, e.value.code) == (404, "feature_disabled")


def test_create_is_rate_limited_per_user(world):
    db = world.db
    for i in range(room_limits.CREATE_ROOM[0]):
        snap = _create(world)
        rooms.end_room(db, world.host, uuid.UUID(snap["room"]["id"]))
    with pytest.raises(RateLimited) as e:
        _create(world)
    assert e.value.retry_after >= 1
    assert db.scalar(select(WatchRoom).where(WatchRoom.state == "open")) is None


def test_ten_open_rooms_server_wide(world):
    db = world.db
    for i in range(room_limits.MAX_OPEN_ROOMS):
        u = mk_user(db, f"h{i}")
        rooms.create_room(db, u, world.movie.id)
    with pytest.raises(rooms.RoomError) as e:
        _create(world)
    assert (e.value.status, e.value.code) == (429, "too_many_rooms")
    assert e.value.headers.get("Retry-After")


# ---- invite / join / decline ---------------------------------------------------------
def test_join_needs_an_invite_and_returns_the_snapshot(world):
    snap = _create(world)
    rid = uuid.UUID(snap["room"]["id"])
    with pytest.raises(rooms.RoomError) as e:
        rooms.join_room(world.db, world.b, rid)                # not invited
    assert (e.value.status, e.value.code) == (404, "room_not_found")
    assert rooms.invite(world.db, world.host, rid, [world.b.id]) == \
        {"invited": [str(world.b.id)], "skipped": []}
    joined = rooms.join_room(world.db, world.b, rid)
    assert {m["id"] for m in joined["members"]} == {str(world.host.id), str(world.b.id)}
    assert rooms.join_room(world.db, world.b, rid)["room"]["id"] == snap["room"]["id"]  # idempotent


def test_invite_skips_self_unknown_hidden_and_declined(world):
    db = world.db
    lib = mk_library(db)
    snap = rooms.create_room(db, world.host, mk_movie_file(db, library=lib).id)
    rid = uuid.UUID(snap["room"]["id"])
    hide_library(db, world.c, lib)
    out = rooms.invite(db, world.host, rid, [world.host.id, uuid.uuid4(), world.c.id, world.b.id])
    assert out["invited"] == [str(world.b.id)]
    assert set(out["skipped"]) == {str(world.host.id), str(world.c.id)} | {out["skipped"][1]}
    assert len(out["skipped"]) == 3
    rooms.decline(db, world.b, rid)
    assert rooms.invite(db, world.host, rid, [world.b.id])["skipped"] == [str(world.b.id)]


def test_invite_limits_per_call_and_per_room(world):
    db = world.db
    snap = _create(world)
    rid = uuid.UUID(snap["room"]["id"])
    with pytest.raises(rooms.RoomError) as e:
        rooms.invite(db, world.host, rid, [uuid.uuid4() for _ in range(9)])
    assert (e.value.status, e.value.code) == (422, "too_many_invitees")
    people = [mk_user(db, f"p{i}") for i in range(14)]
    out1 = rooms.invite(db, world.host, rid, [p.id for p in people[:8]])
    out2 = rooms.invite(db, world.host, rid, [p.id for p in people[8:14]])
    assert len(out1["invited"]) == 8
    assert len(out2["invited"]) == 4 and len(out2["skipped"]) == 2   # 12 invites per room


def test_pending_invites_per_user_are_capped_at_ten(world, monkeypatch):
    db = world.db
    monkeypatch.setattr(room_limits, "MAX_OPEN_ROOMS", 50)
    target = mk_user(db, "popular")
    for i in range(room_limits.MAX_PENDING_INVITES + 1):
        h = mk_user(db, f"h{i}")
        s = rooms.create_room(db, h, world.movie.id)
        out = rooms.invite(db, h, uuid.UUID(s["room"]["id"]), [target.id])
        if i < room_limits.MAX_PENDING_INVITES:
            assert out["invited"] == [str(target.id)]
        else:
            assert out == {"invited": [], "skipped": [str(target.id)]}
    assert rooms.list_invites(db, target)["count"] == room_limits.MAX_PENDING_INVITES


def test_room_full_and_two_seats_race(world):
    db = world.db
    snap = _create(world)
    rid = uuid.UUID(snap["room"]["id"])
    row = db.get(WatchRoom, rid)
    row.max_members = 2
    db.commit()
    rooms.invite(db, world.host, rid, [world.b.id, world.c.id])
    rooms.join_room(db, world.b, rid)
    with pytest.raises(rooms.RoomError) as e:
        rooms.join_room(db, world.c, rid)
    assert (e.value.status, e.value.code) == (409, "room_full")


def test_decline_and_leave_are_idempotent_and_hide_strangers(world):
    snap = _create(world)
    rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(world.db, world.host, rid, [world.b.id])
    rooms.decline(world.db, world.b, rid)
    rooms.decline(world.db, world.b, rid)
    rooms.leave(world.db, world.b, rid)
    for fn in (rooms.decline, rooms.leave):
        with pytest.raises(rooms.RoomError) as e:
            fn(world.db, world.c, rid)
        assert e.value.status == 404


def test_joining_an_ended_room_is_410_for_invitees_and_404_for_strangers(world):
    snap = _create(world)
    rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(world.db, world.host, rid, [world.b.id])
    rooms.end_room(world.db, world.host, rid)
    with pytest.raises(rooms.RoomError) as e:
        rooms.join_room(world.db, world.b, rid)
    assert (e.value.status, e.value.code) == (410, "room_ended")
    with pytest.raises(rooms.RoomError) as e:
        rooms.join_room(world.db, world.c, rid)
    assert e.value.status == 404
    assert rooms.list_invites(world.db, world.b) == {"count": 0, "items": []}   # open rooms only


def test_a_hidden_library_invitee_of_an_ended_room_gets_404_not_410(world):
    """Checker nit: the 404 pinned in spec 3.8 wins over the ended-room 410 for a
    caller who cannot see the title; an invitee who can see it still gets 410."""
    db = world.db
    lib = mk_library(db)
    snap = rooms.create_room(db, world.host, mk_movie_file(db, library=lib).id)
    rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, world.host, rid, [world.b.id, world.c.id])
    hide_library(db, world.c, lib)
    rooms.end_room(db, world.host, rid)
    with pytest.raises(rooms.RoomError) as e:
        rooms.join_room(db, world.c, rid)
    assert (e.value.status, e.value.code) == (404, "room_not_found")
    with pytest.raises(rooms.RoomError) as e:
        rooms.join_room(db, world.b, rid)
    assert (e.value.status, e.value.code) == (410, "room_ended")


def test_invitee_without_library_access_cannot_join(world):
    db = world.db
    lib = mk_library(db)
    snap = rooms.create_room(db, world.host, mk_movie_file(db, library=lib).id)
    rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, world.host, rid, [world.b.id])
    hide_library(db, world.b, lib)                              # hidden after the invite
    with pytest.raises(rooms.RoomError) as e:
        rooms.join_room(db, world.b, rid)
    assert (e.value.status, e.value.code) == (404, "room_not_found")
    assert rooms.list_invites(db, world.b)["count"] == 0


# ---- leaving, ending, host transfer ----------------------------------------------------
def _room_of(w, *members):
    snap = _create(w)
    rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(w.db, w.host, rid, [m.id for m in members])
    for m in members:
        rooms.join_room(w.db, m, rid)
    return rid


def test_host_leaving_passes_the_role_to_first_controller_else_first_joined(world):
    rid = _room_of(world, world.b, world.c, world.d)
    rooms.set_member_control(world.db, world.host, rid, world.d.id, True)
    rooms.leave(world.db, world.host, rid)
    assert world.db.get(WatchRoom, rid).host_user_id == world.d.id      # first with control
    rooms.leave(world.db, world.d, rid)
    assert world.db.get(WatchRoom, rid).host_user_id == world.b.id      # first joined


def test_last_member_leaving_ends_the_room(world):
    rid = _room_of(world, world.b)
    sb, _ = open_stream(world.b)
    rooms.leave(world.db, world.host, rid)
    assert world.db.get(WatchRoom, rid).state == "open"
    drain(sb)
    rooms.leave(world.db, world.b, rid)
    row = world.db.get(WatchRoom, rid)
    assert (row.state, row.ended_reason) == ("ended", "empty")


def test_host_end_ends_it_for_everyone_and_notifies(world):
    rid = _room_of(world, world.b, world.c)
    sb, _ = open_stream(world.b)
    sc, _ = open_stream(world.c)
    rooms.end_room(world.db, world.host, rid)
    for s in (sb, sc):
        ev = drain(s)
        assert types(ev) == ["room.ended"] and ev[0].data == {"room_id": str(rid), "reason": "host_ended"}
    assert all(st != "joined" for st in _members(world, {"room": {"id": str(rid)}}).values())
    with pytest.raises(rooms.RoomError):
        rooms.get_snapshot(world.db, world.b, rid)


def test_only_the_host_may_end_patch_or_remove(world):
    rid = _room_of(world, world.b)
    for fn in (lambda: rooms.end_room(world.db, world.b, rid),
               lambda: rooms.patch_room(world.db, world.b, rid, everyone_controls=True),
               lambda: rooms.set_member_control(world.db, world.b, rid, world.host.id, True),
               lambda: rooms.remove_member(world.db, world.b, rid, world.host.id),
               lambda: rooms.invite(world.db, world.b, rid, [world.c.id])):
        with pytest.raises(rooms.RoomError) as e:
            fn()
        assert (e.value.status, e.value.code) == (403, "host_only")


def test_remove_member_sends_room_removed_and_blocks_rejoin(world):
    rid = _room_of(world, world.b, world.c)
    sb, _ = open_stream(world.b)
    sc, _ = open_stream(world.c)
    rooms.remove_member(world.db, world.host, rid, world.b.id)
    assert [(e.type, e.data["reason"]) for e in drain(sb) if e.type == "room.removed"] == \
        [("room.removed", "kicked")]
    assert "room.members" in types(drain(sc))
    drain(sb)
    rooms.set_member_control(world.db, world.host, rid, world.c.id, True)
    assert drain(sb) == []                                     # a removed member hears nothing more
    with pytest.raises(rooms.RoomError):
        rooms.join_room(world.db, world.b, rid)
    assert rooms.invite(world.db, world.host, rid, [world.b.id])["skipped"] == [str(world.b.id)]
    with pytest.raises(rooms.RoomError) as e:
        rooms.remove_member(world.db, world.host, rid, world.host.id)
    assert e.value.code == "cannot_remove_self"
    with pytest.raises(rooms.RoomError) as e:
        rooms.remove_member(world.db, world.host, rid, world.d.id)     # not in this room
    assert e.value.status == 404


def test_patch_host_transfer_target_must_be_a_joined_member(world):
    rid = _room_of(world, world.b)
    with pytest.raises(rooms.RoomError) as e:
        rooms.patch_room(world.db, world.host, rid, host_user_id=world.c.id)
    assert e.value.status == 404
    snap = rooms.patch_room(world.db, world.host, rid, host_user_id=world.b.id, everyone_controls=True)
    assert snap["room"]["host_user_id"] == str(world.b.id) and snap["room"]["everyone_controls"]
    me = rooms.get_snapshot(world.db, world.host, rid)
    assert me["me"]["is_host"] is False and me["me"]["has_control"] is True   # everyone controls


def test_member_control_target_must_belong_to_that_room(world):
    rid = _room_of(world, world.b)
    with pytest.raises(rooms.RoomError) as e:
        rooms.set_member_control(world.db, world.host, rid, world.c.id, True)
    assert e.value.status == 404


def test_current_room_and_non_member_reads(world):
    assert rooms.current_room(world.db, world.host) == {"room": None}
    rid = _room_of(world, world.b)
    assert rooms.current_room(world.db, world.b)["room"]["id"] == str(rid)
    with pytest.raises(rooms.RoomError) as e:
        rooms.get_snapshot(world.db, world.c, rid)
    assert (e.value.status, e.value.code) == (404, "room_not_found")


def test_people_lists_only_watchers_and_cleans_names(world):
    db = world.db
    lib = mk_library(db)
    mf = mk_movie_file(db, library=lib)
    hide_library(db, world.c, lib)
    mk_user(db, "gone", active=False)
    mk_user(db, "sys", role="system")
    world.b.display_name = "<img src=x onerror=alert(1)>\u202e"
    db.commit()
    names = {p["id"]: p["display_name"] for p in rooms.people(db, world.host, mf.id)}
    assert str(world.c.id) not in names and str(world.host.id) not in names
    assert names[str(world.b.id)] == "<img src=x onerror=alert(1)>"
    assert str(world.d.id) in names and len(names) == 2
    with pytest.raises(rooms.RoomError) as hid:
        rooms.people(db, world.c, mf.id)
    with pytest.raises(rooms.RoomError) as unk:
        rooms.people(db, world.c, uuid.uuid4())
    assert (hid.value.status, hid.value.code) == (unk.value.status, unk.value.code) == (404, "media_not_found")


def test_people_is_limited_to_thirty_a_minute(world):
    for _ in range(room_limits.PEOPLE[0]):
        rooms.people(world.db, world.host, world.movie.id)
    with pytest.raises(RateLimited):
        rooms.people(world.db, world.host, world.movie.id)


# ---- the two open questions, wired in -----------------------------------------------------
def test_q3_policy_decides_what_a_leaving_host_does(world, monkeypatch):
    rid = _room_of(world, world.b)
    monkeypatch.setattr(room_policy, "on_host_leaves",
                        lambda remaining: room_policy.HostLeave("end", reason="host_left"))
    rooms.leave(world.db, world.host, rid)
    row = world.db.get(WatchRoom, rid)
    assert (row.state, row.ended_reason) == ("ended", "host_left")


def test_q1_policy_decides_which_media_may_be_in_a_room(world, monkeypatch):
    track = mk_track_file(world.db)
    snap = rooms.create_room(world.db, world.host, track.id)
    assert snap["room"]["media_kind"] == "track"
    rooms.end_room(world.db, world.host, uuid.UUID(snap["room"]["id"]))
    monkeypatch.setattr(room_policy, "ROOM_MEDIA_KINDS",
                        room_policy.ROOM_MEDIA_KINDS - {"track"})
    with pytest.raises(rooms.RoomError) as e:
        rooms.create_room(world.db, world.host, track.id)
    assert (e.value.status, e.value.code) == (422, "kind_not_supported")


def test_titles_and_names_are_cleaned_in_every_payload(world):
    world.host.display_name = "<script>x</script>\u202e"
    world.movie.library_id = None
    from app.models.movie import Movie
    world.db.get(Movie, world.movie.ref_id).title = "T\u200bitle\x07<b>"   # NUL is covered in test_room_text; PostgreSQL cannot store it
    world.db.commit()
    sb, _ = open_stream(world.b)
    snap = _create(world, invite_user_ids=[world.b.id])
    ev = drain(sb)[0]
    assert ev.data["host"]["display_name"] == "<script>x</script>"
    assert ev.data["title"] == "Title<b> (2020)"
    assert snap["members"][0]["display_name"] == "<script>x</script>"


def test_room_logs_carry_ids_not_titles_or_names(world, caplog):
    world.host.display_name = "SecretDisplayName"
    world.db.commit()
    with caplog.at_level(logging.DEBUG):
        rid = _room_of(world, world.b)
        rooms.end_room(world.db, world.host, rid)
    text = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("f7five0"))
    assert "SecretDisplayName" not in text and "Test Movie" not in text
    assert str(rid) in text


def test_next_episode_replaces_the_file_and_resets_the_clock(world):
    db = world.db
    eps = mk_episode_files(db, 3)
    snap = rooms.create_room(db, world.host, eps[0].id)
    rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, world.host, rid, [world.b.id])
    rooms.join_room(db, world.b, rid)
    sb, _ = open_stream(world.b)
    out = rooms.apply_command(db, world.host, rid, str(uuid.uuid4()), "next")
    assert out["room"]["media_file_id"] == str(eps[1].id)
    assert out["state"]["playing"] is True and out["state"]["anchor_pos_ms"] == 0
    ev = [e for e in drain(sb) if e.type == "room.state"]
    assert ev and ev[-1].data["cmd"] == "load"
    rooms.apply_command(db, world.host, rid, str(uuid.uuid4()), "next")
    with pytest.raises(rooms.RoomError) as e:
        rooms.apply_command(db, world.host, rid, str(uuid.uuid4()), "next")
    assert (e.value.status, e.value.code) == (409, "no_next")


def test_next_on_a_movie_is_no_next_and_next_onto_an_unready_file_is_not_ready(world):
    db = world.db
    rid = uuid.UUID(_create(world)["room"]["id"])
    with pytest.raises(rooms.RoomError) as e:
        rooms.apply_command(db, world.host, rid, str(uuid.uuid4()), "next")
    assert e.value.code == "no_next"
    eps = mk_episode_files(db, 2)
    rooms.end_room(db, world.host, rid)
    rid = uuid.UUID(rooms.create_room(db, world.host, eps[0].id)["room"]["id"])
    eps[1].duration_sec = None
    db.commit()
    with pytest.raises(rooms.RoomError) as e:
        rooms.apply_command(db, world.host, rid, str(uuid.uuid4()), "next")
    assert (e.value.status, e.value.code) == (409, "not_ready")
    assert world.db.get(WatchRoom, rid).media_file_id == eps[0].id       # stays on its file


def test_next_removes_members_who_cannot_see_the_new_file(world):
    db = world.db
    lib = mk_library(db)
    series_files = mk_episode_files(db, 2)
    series_files[1].library_id = lib.id
    db.commit()
    snap = rooms.create_room(db, world.host, series_files[0].id)
    rid = uuid.UUID(snap["room"]["id"])
    rooms.invite(db, world.host, rid, [world.b.id])
    rooms.join_room(db, world.b, rid)
    hide_library(db, world.b, lib)
    sb, _ = open_stream(world.b)
    out = rooms.apply_command(db, world.host, rid, str(uuid.uuid4()), "next")
    assert out["room"]["media_file_id"] == str(series_files[1].id)
    assert [m["id"] for m in out["members"]] == [str(world.host.id)]
    removed = [e for e in drain(sb) if e.type == "room.removed"]
    assert removed and removed[0].data["reason"] == "no_access"
