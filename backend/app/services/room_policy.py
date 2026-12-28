"""The two room rules Jon answered on 2026-12-23, each behind one small function.

Q1 (media kinds allowed in rooms) and Q3 (what happens when the host leaves) used to
be open questions. Everything else calls these two functions, so a different answer
is a few-line change here and one test, not a hunt through the service.

Answers: Q1(b) music tracks are in v1, so `track` is allowed; the queue, gapless
playback and background player that make a music room usable are Range E, and until
then no client offers a music room and `next` in a track room is `no_next`.
Podcasts stay out. Q3(a) the host role passes to the next member and the room
continues.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Sequence

# Q1. `rooms.media_title` has a branch for every kind in this set; add one together
# with any new kind.
ROOM_MEDIA_KINDS = frozenset({"movie", "episode", "music_video", "track"})


def media_kind_allowed(kind: object) -> bool:
    """Q1: may a room be built on a media file of this kind?"""
    value = getattr(kind, "value", kind)
    return value in ROOM_MEDIA_KINDS


@dataclass(frozen=True)
class Seat:
    """One joined member as the host-leave rule sees it."""

    user_id: uuid.UUID
    joined_at: Optional[datetime]
    can_control: bool


@dataclass(frozen=True)
class HostLeave:
    """`action` is "transfer" (new_host_user_id set) or "end" (reason set)."""

    action: str
    new_host_user_id: Optional[uuid.UUID] = None
    reason: Optional[str] = None


def _join_key(seat: Seat):
    # Joined first wins. A missing timestamp sorts last; the id keeps it stable.
    return (seat.joined_at is None, seat.joined_at, str(seat.user_id))


def on_host_leaves(remaining: Sequence[Seat]) -> HostLeave:
    """Q3: the host left (explicit leave, or presence lost for 60 s). `remaining`
    are the OTHER joined members. Default (a): the member with `can_control` who
    joined first, else the member who joined first; no one left ends the room.
    Option (b) would be: `return HostLeave("end", reason="host_left")`."""
    if not remaining:
        return HostLeave("end", reason="empty")
    ordered = sorted(remaining, key=_join_key)
    controllers = [s for s in ordered if s.can_control]
    pick = controllers[0] if controllers else ordered[0]
    return HostLeave("transfer", new_host_user_id=pick.user_id)
