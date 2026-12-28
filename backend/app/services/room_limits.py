"""In-process sliding-window rate limits for rooms (spec section 8).

Single API worker, the same assumption as the live hub: the windows live in
process memory and a restart resets them. Every refusal carries the seconds to
wait, which the API turns into a 429 with `Retry-After`.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable, Hashable


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__(f"rate limited, retry in {retry_after}s")
        self.retry_after = max(1, int(retry_after))


# (limit, window seconds) per action. Keys are chosen by the caller.
CREATE_ROOM = (5, 3600.0)            # per user
INVITE_USER = (50, 3600.0)           # per user
INVITE_PAIR = (3, 3600.0)            # per (host, invitee)
COMMANDS = (10, 10.0)                # per (user, room)
SYNC_CLIENT = (20, 10.0)             # per client_id
SYNC_USER = (40, 10.0)               # per user (a made-up client id cannot dodge it)
PEOPLE = (30, 60.0)                  # per user
QUEUE = (30, 10.0)                   # per (user, room): queue add, remove and move

MAX_OPEN_ROOMS = 10                  # server-wide
MAX_ROOM_INVITES = 12                # rows per room
MAX_INVITES_PER_CALL = 8
MAX_PENDING_INVITES = 10             # per invited user
MAX_PLAYER_CLIENTS = 3               # open streams with a player, per member
MAX_BODY_BYTES = 4096
MAX_QUEUE_ITEMS = 100                # per room, the playing item included
MAX_QUEUE_ADD = 50                   # ids per add call (4 KB body cap)


class SlidingWindows:
    """Named sliding windows. `hit` records one event or raises RateLimited."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[tuple, deque] = {}

    def hit(self, name: str, key: Hashable, rule: tuple[int, float]) -> None:
        limit, window = rule
        now = self._clock()
        k = (name, key)
        with self._lock:
            q = self._hits.setdefault(k, deque())
            while q and now - q[0] >= window:
                q.popleft()
            if len(q) >= limit:
                raise RateLimited(math.ceil(window - (now - q[0])))
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def prune(self) -> None:
        """Drop empty or stale windows (called by the ticker; bounds memory)."""
        now = self._clock()
        with self._lock:
            for k in [k for k, q in self._hits.items() if not q or now - q[-1] > 3700.0]:
                del self._hits[k]


windows = SlidingWindows()


def hit(name: str, key: Hashable, rule: tuple[int, float]) -> None:
    windows.hit(name, key, rule)
