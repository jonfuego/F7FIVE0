"""Q1 (Jon, 2026-12-23, spec v2.1 amendments): music tracks are in v1. Range A's part:
the policy lets a track be the media of a room, with its own title. The queue, the
handover and the client entry points are Range E (tests/api/test_room_queue.py); the
cases at the bottom pin what stays blocked after it (podcasts, an empty-queue `next`)."""
from __future__ import annotations

import uuid

import pytest

from app.models.media_file import MediaKind
from app.services import rooms

from tests.rooms_support import (
    enable_rooms, hide_library, mk_library, mk_movie_file, mk_track_file, mk_user,
    open_stream, drain,
)


@pytest.fixture()
def world(db_session):
    db = db_session
    enable_rooms(db)
    w = type("W", (), {})()
    w.db = db
    w.host, w.b, w.hidden = (mk_user(db, n) for n in ("host", "bee", "hid"))
    return w


def _rid(snap):
    return uuid.UUID(snap["room"]["id"])


def test_a_track_can_be_the_media_of_a_room_and_is_titled_artist_dash_song(world):
    track = mk_track_file(world.db, title="Song One", artist="The Band", duration_sec=215)
    snap = rooms.create_room(world.db, world.host, track.id)
    assert snap["room"]["media_kind"] == "track"
    assert snap["room"]["title"] == "The Band - Song One"
    assert snap["state"]["playing"] is False and snap["room"]["media_file_id"] == str(track.id)


def test_a_track_room_runs_the_same_clock_and_permissions_as_a_video_room(world):
    track = mk_track_file(world.db, duration_sec=200)
    rid = _rid(rooms.create_room(world.db, world.host, track.id))
    sb, _ = open_stream(world.b)
    rooms.invite(world.db, world.host, rid, [world.b.id])
    assert drain(sb)[0].data["title"] == "Test Artist - Test Song"
    rooms.join_room(world.db, world.b, rid)
    out = rooms.apply_command(world.db, world.host, rid, str(uuid.uuid4()), "seek", pos_ms=60_000)
    assert out["state"]["anchor_pos_ms"] == 60_000
    # a member without control still cannot drive it
    with pytest.raises(rooms.RoomError) as e:
        rooms.apply_command(world.db, world.b, rid, str(uuid.uuid4()), "pause")
    assert (e.value.status, e.value.code) == (403, "no_control")
    # the seek clamp uses the track's own duration
    out = rooms.apply_command(world.db, world.host, rid, str(uuid.uuid4()), "seek",
                              pos_ms=999_000)
    assert out["state"]["anchor_pos_ms"] <= 200_000


def test_a_track_in_a_hidden_library_is_the_same_404_as_an_unknown_id(world):
    lib = mk_library(world.db)
    track = mk_track_file(world.db, library=lib)
    hide_library(world.db, world.hidden, lib)
    with pytest.raises(rooms.RoomError) as hid:
        rooms.create_room(world.db, world.hidden, track.id)
    with pytest.raises(rooms.RoomError) as unk:
        rooms.create_room(world.db, world.hidden, uuid.uuid4())
    assert (hid.value.status, hid.value.code) == (unk.value.status, unk.value.code) == (
        404, "media_not_found")


def test_an_unready_or_zero_length_track_is_not_ready_like_any_other_file(world):
    for bad in (mk_track_file(world.db, ready=False), mk_track_file(world.db, duration_sec=0),
                mk_track_file(world.db, duration_sec=None)):
        with pytest.raises(rooms.RoomError) as e:
            rooms.create_room(world.db, world.host, bad.id)
        assert (e.value.status, e.value.code) == (422, "not_ready")


# ---- what stays blocked ---------------------------------------------------
def test_podcasts_stay_out_of_rooms(world):
    pod = mk_movie_file(world.db, kind=MediaKind.podcast_episode)
    with pytest.raises(rooms.RoomError) as e:
        rooms.create_room(world.db, world.host, pod.id)
    assert (e.value.status, e.value.code) == (422, "kind_not_supported")


def test_next_in_a_track_room_with_an_empty_queue_is_no_next(world):
    """Range E: `next` advances the room's queue; with nothing queued it is no_next
    (the queue's own cases are tests/api/test_room_queue.py)."""
    track = mk_track_file(world.db)
    rid = _rid(rooms.create_room(world.db, world.host, track.id))
    with pytest.raises(rooms.RoomError) as e:
        rooms.apply_command(world.db, world.host, rid, str(uuid.uuid4()), "next")
    assert (e.value.status, e.value.code) == (409, "no_next")


