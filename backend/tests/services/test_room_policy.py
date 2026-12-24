"""The two open-question rules, each behind one small function (Q1 and Q3)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.media_file import MediaKind
from app.services import room_policy
from app.services.room_policy import HostLeave, Seat, media_kind_allowed, on_host_leaves

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


# ---- Q1: which media kinds may be in a room ------------------------------------------
@pytest.mark.parametrize("kind", ["movie", "episode", "music_video", "track",
                                  MediaKind.movie, MediaKind.episode, MediaKind.music_video,
                                  MediaKind.track])
def test_q1_default_allows_video_and_music_track_kinds(kind):
    assert media_kind_allowed(kind) is True


@pytest.mark.parametrize("kind", ["podcast_episode", MediaKind.podcast_episode, "", None,
                                  "audiobook", "TRACK"])
def test_q1_default_still_refuses_podcasts_and_unknown_kinds(kind):
    assert media_kind_allowed(kind) is False


def test_q1_removing_track_from_the_set_blocks_music_again(monkeypatch):
    """Q1 (Jon, 2026-12-23): music is in v1. The set stays the one place to change it
    (`watch_denial` and `next` both call `media_kind_allowed`)."""
    monkeypatch.setattr(room_policy, "ROOM_MEDIA_KINDS",
                        room_policy.ROOM_MEDIA_KINDS - {"track"})
    assert media_kind_allowed("track") is False
    assert media_kind_allowed(MediaKind.track) is False
    assert media_kind_allowed("movie") is True


# ---- Q3: what happens when the host leaves -------------------------------------------
def _seat(minutes: int, control: bool = False) -> Seat:
    return Seat(uuid.uuid4(), T0 + timedelta(minutes=minutes), control)


def test_q3_default_passes_host_to_first_member_with_control():
    a, b, c = _seat(1), _seat(2, control=True), _seat(3, control=True)
    d = on_host_leaves([c, a, b])  # input order must not matter
    assert d == HostLeave("transfer", new_host_user_id=b.user_id)


def test_q3_default_without_controllers_passes_to_first_joined():
    a, b, c = _seat(5), _seat(2), _seat(9)
    assert on_host_leaves([a, b, c]).new_host_user_id == b.user_id


def test_q3_default_ends_when_nobody_is_left():
    assert on_host_leaves([]) == HostLeave("end", reason="empty")


def test_q3_missing_join_time_sorts_last():
    a = Seat(uuid.uuid4(), None, False)
    b = _seat(30)
    assert on_host_leaves([a, b]).new_host_user_id == b.user_id


def test_q3_option_b_is_one_function_body(monkeypatch):
    """Option (b), the room ends when the host leaves, replaces only this function;
    callers act on `.action`, never on the policy itself."""
    monkeypatch.setattr(room_policy, "on_host_leaves",
                        lambda remaining: HostLeave("end", reason="host_left"))
    d = room_policy.on_host_leaves([_seat(1)])
    assert d.action == "end" and d.reason == "host_left"
