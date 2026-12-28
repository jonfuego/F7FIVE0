"""Room playback state machine (spec sections 3.2 to 3.4). Pure: no database, no
clock, no network. Every function takes `now_ms` (server wall clock, integer
milliseconds) so the shared vectors in docs/room-sync-vectors.json reproduce
exactly.

`RoomState` is what the database row persists. `RoomBrain` adds the memory-only
parts: per-client sync state, per-member hold budgets, the hold history for the
storm guard. The service builds a brain around the row's state under the room
lock, applies one operation, writes the state back and publishes what the
operation emitted.

Hold budget (Checker v2 S2). A hold costs the room its duration PLUS the
`LEAD_MS` restart delay that follows it, so the charge to each member who was
buffering is `resume_anchor - hold_start` = duration + LEAD_MS. A member is
`behind` as soon as `spent + elapsed + LEAD_MS` would reach `HOLD_BUDGET_MS`, so
one member can stall the room for at most `HOLD_BUDGET_MS` (10 s) per file in
total, restart delays included, however many short holds make it up (without
the delay the same budget allowed about 20 holds of 1.7 s each, 34 s). In
production the "would reach" test runs on the 2 s ticker or the next report, so
the real figure is the budget plus at most one ticker interval.
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Optional

log = logging.getLogger("f7five0.room_clock")

LEAD_MS = 1200                 # start scheduled this far ahead so devices land together
HOLD_MIN_MS = 500              # a hold lasts at least this long before it can resume
HOLD_MAX_MS = 10_000           # a single hold never lasts longer
HOLD_BUDGET_MS = 10_000        # per member, per file, hold + restart delay
HOLD_RETURN_MS = 10_000        # a `behind` member rejoins the wait-set after this long in the dead zone
HOLDS_PER_MINUTE = 6           # storm guard
BACKSTOP_DRIFT_MS = 2_000      # a `buffering` report this far from the room is a catch-up
TRANSITION_QUIET_MS = 5_000    # ... once the last room transition is this old
CATCHUP_MAX_MS = 15_000        # still catching up after this long -> behind
ANCHOR_BACK_MS = 2_000         # a hold may anchor at most this far behind the server position
ZONE_TOL_MS = 400              # a `ready` report's allowed distance from the room (one stale round trip)

READY = "ready"
BUFFERING = "buffering"
CATCHING_UP = "catching_up"
BEHIND = "behind"
AWAY = "away"
JOINING = "joining"
CLIENT_REPORT_STATES = (READY, BUFFERING, CATCHING_UP)

HOLD_BUFFERING = "buffering"


@dataclass
class RoomState:
    rev: int = 0
    playing: bool = False
    anchor_pos_ms: int = 0
    anchor_server_ms: int = 0
    media_file_id: Optional[str] = None
    duration_ms: int = 0
    hold_reason: Optional[str] = None
    hold_since_ms: Optional[int] = None
    # Memory only: when `rev` last changed. The backstop (3.4) reads it.
    last_transition_ms: int = 0

    def copy(self) -> "RoomState":
        return replace(self)


def position_at(state: RoomState, t_ms: int) -> int:
    """Source position (ms) at server time `t_ms`."""
    if not state.playing:
        return state.anchor_pos_ms
    return state.anchor_pos_ms + max(0, t_ms - state.anchor_server_ms)


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def handover_at(state: RoomState, has_next: bool) -> Optional[int]:
    """Server time (ms) at which a music room moves to the next queue item, or None.

    Only while a track plays with a next item queued: `anchor_server_ms +
    (duration_ms - anchor_pos_ms)`. Not playing, held, no next, or no known duration
    means no handover, so a pause, a hold or an emptied queue cancels it and the next
    play, resume or queue edit recomputes it (it is derived, never stored). The same
    function is in web and app, checked against `handover` in the shared vectors."""
    if not has_next or not state.playing or state.hold_reason is not None:
        return None
    if state.duration_ms <= 0:
        return None
    return state.anchor_server_ms + max(0, state.duration_ms - state.anchor_pos_ms)


@dataclass(frozen=True)
class Emit:
    """One accepted state change. `cmd` is the `room.state` cmd field."""

    cmd: str            # play | pause | seek | load | hold | resume
    by_user_id: Optional[str] = None


@dataclass
class ClientSync:
    client_id: str
    user_id: str
    state: str = JOINING
    has_player: bool = True
    pos_ms: int = 0
    rev: int = 0
    state_since_ms: int = 0
    reported_ms: int = 0
    last_incoming: str = READY
    zone_since_ms: Optional[int] = None


class RoomBrain:
    def __init__(self, state: RoomState, room_id: str = "") -> None:
        self.state = state
        self.room_id = room_id
        self.clients: dict[str, ClientSync] = {}
        self.spent: dict[str, int] = {}           # user id -> hold ms charged for this file
        self.hold_users: set[str] = set()         # members buffering during the current hold
        self._hold_starts: deque[int] = deque()
        self._storm_logged_ms: Optional[int] = None

    # ---- helpers ---------------------------------------------------------
    def pos_now(self, now_ms: int) -> int:
        p = position_at(self.state, now_ms)
        d = self.state.duration_ms
        return min(p, d) if d > 0 else p

    def _bump(self, now_ms: int, cmd: str, by: Optional[str]) -> Emit:
        self.state.rev += 1
        self.state.last_transition_ms = now_ms
        return Emit(cmd, by)

    def _wait_set(self) -> list[ClientSync]:
        return [c for c in self.clients.values()
                if c.has_player and c.state in (READY, BUFFERING)]

    def _set_state(self, c: ClientSync, new: str, now_ms: int) -> None:
        if c.state != new:
            c.state = new
            c.state_since_ms = now_ms
            if new != BEHIND:
                c.zone_since_ms = None

    def _clear_hold(self) -> None:
        s = self.state
        s.hold_reason = None
        s.hold_since_ms = None
        self.hold_users = set()

    def _can_afford(self, user_id: str) -> bool:
        """Room left in this member's budget for one minimum hold (the hold's
        floor plus the restart delay that follows it)."""
        return self.spent.get(user_id, 0) + HOLD_MIN_MS + LEAD_MS <= HOLD_BUDGET_MS

    def _charge_hold(self, users: set[str], amount_ms: int) -> None:
        for u in users:
            self.spent[u] = self.spent.get(u, 0) + max(0, amount_ms)

    # ---- commands ----------------------------------------------------------
    def command(self, ctype: str, now_ms: int, pos_ms: Optional[int] = None,
                by: Optional[str] = None) -> list[Emit]:
        """play | pause | seek. `next` is a `load` the service resolves first.
        An accepted command bumps rev by exactly 1; a no-op returns []."""
        s = self.state
        if ctype == "play":
            if s.hold_reason is not None:
                # The controller overrode the wait: resume at once.
                elapsed = now_ms - (s.hold_since_ms or now_ms)
                self._charge_hold(self.hold_users, elapsed + LEAD_MS)
                self._clear_hold()
            elif s.playing:
                return []
            elif s.duration_ms > 0 and s.anchor_pos_ms >= s.duration_ms:
                return []  # at the end there is nothing to play
            s.playing = True
            s.anchor_server_ms = now_ms + LEAD_MS
            return [self._bump(now_ms, "play", by)]
        if ctype == "pause":
            if s.hold_reason is not None:
                elapsed = now_ms - (s.hold_since_ms or now_ms)
                self._charge_hold(self.hold_users, elapsed)
                self._clear_hold()
                s.anchor_server_ms = now_ms
                return [self._bump(now_ms, "pause", by)]
            if not s.playing:
                return []
            s.anchor_pos_ms = self.pos_now(now_ms)
            s.anchor_server_ms = now_ms
            s.playing = False
            return [self._bump(now_ms, "pause", by)]
        if ctype == "seek":
            if pos_ms is None:
                raise ValueError("seek needs pos_ms")
            target = clamp(pos_ms, 0, s.duration_ms) if s.duration_ms > 0 else max(0, pos_ms)
            s.anchor_pos_ms = target
            s.anchor_server_ms = now_ms + LEAD_MS if s.playing else now_ms
            return [self._bump(now_ms, "seek", by)]
        raise ValueError(f"unknown command {ctype!r}")

    def load(self, media_file_id: str, duration_ms: int, now_ms: int,
             by: Optional[str] = None) -> list[Emit]:
        """A new file (next episode, host picks another): position 0, playing,
        LEAD applied, budgets and holds reset. Clients keep their place in the
        room, so their post-load buffering holds like any other."""
        s = self.state
        s.media_file_id = media_file_id
        s.duration_ms = duration_ms
        s.anchor_pos_ms = 0
        s.anchor_server_ms = now_ms + LEAD_MS
        s.playing = True
        self._clear_hold()
        self.spent.clear()
        for c in self.clients.values():
            if c.state != AWAY:
                self._set_state(c, READY, now_ms)
        return [self._bump(now_ms, "load", by)]

    def handover(self, media_file_id: str, duration_ms: int, at_ms: int, now_ms: int,
                 by: Optional[str] = None) -> list[Emit]:
        """The server-scheduled queue advance (music rooms). Like `load`, but the new
        item starts at `at_ms`, the exact instant the previous one ended, never at
        "now" and never with LEAD: every client has already computed the same
        boundary from `handover_at` and has the next track loading to start on it."""
        s = self.state
        s.media_file_id = media_file_id
        s.duration_ms = duration_ms
        s.anchor_pos_ms = 0
        s.anchor_server_ms = at_ms
        s.playing = True
        self._clear_hold()
        self.spent.clear()
        for c in self.clients.values():
            if c.state != AWAY:
                self._set_state(c, READY, now_ms)
        return [self._bump(now_ms, "load", by)]

    # ---- client reports ---------------------------------------------------
    def report(self, client_id: str, user_id: str, state_in: str, has_player: bool,
               pos_ms: int, rev: int, now_ms: int) -> list[Emit]:
        c = self.clients.get(client_id)
        if c is None:
            c = ClientSync(client_id, user_id, JOINING, state_since_ms=now_ms)
            self.clients[client_id] = c
        prior = c.state
        c.user_id = user_id
        c.has_player = has_player
        c.pos_ms = pos_ms
        c.rev = rev
        c.reported_ms = now_ms
        c.last_incoming = state_in
        drift = abs(pos_ms - self.pos_now(now_ms))
        eff = self._effective(c, prior, state_in, drift, now_ms)
        self._set_state(c, eff, now_ms)
        if eff == BUFFERING and has_player and self.state.hold_reason is not None:
            self.hold_users.add(user_id)
        return self._evaluate(now_ms)

    def _effective(self, c: ClientSync, prior: str, incoming: str, drift: int,
                   now_ms: int) -> str:
        s = self.state
        if incoming == CATCHING_UP:
            return BEHIND if prior == BEHIND else CATCHING_UP
        if incoming == BUFFERING:
            if prior == BEHIND:
                return BEHIND
            if prior in (JOINING, CATCHING_UP, AWAY):
                # A joiner, a member recovering from behind/away, or a catch-up
                # in progress never holds the room (Checker B3).
                return CATCHING_UP
            if drift > BACKSTOP_DRIFT_MS and now_ms - s.last_transition_ms > TRANSITION_QUIET_MS:
                return CATCHING_UP     # the backstop for a client that forgot the flag
            if not self._can_afford(c.user_id):
                return BEHIND   # cannot afford even a minimum hold: out for this file
            return BUFFERING
        # incoming == READY
        if prior == BEHIND:
            if not self._can_afford(c.user_id):
                return BEHIND
            if drift <= ZONE_TOL_MS:
                if c.zone_since_ms is None:
                    c.zone_since_ms = now_ms
                return READY if now_ms - c.zone_since_ms >= HOLD_RETURN_MS else BEHIND
            c.zone_since_ms = None
            return BEHIND
        if prior in (JOINING, CATCHING_UP, AWAY):
            return READY if drift <= ZONE_TOL_MS else CATCHING_UP
        return READY

    def mark_away(self, client_id: str, now_ms: int) -> list[Emit]:
        """Its stream closed. Out of the wait-set at once; state kept 30 s."""
        c = self.clients.get(client_id)
        if c is None:
            return []
        self._set_state(c, AWAY, now_ms)
        return self._evaluate(now_ms)

    def drop_client(self, client_id: str, now_ms: int) -> list[Emit]:
        if self.clients.pop(client_id, None) is None:
            return []
        return self._evaluate(now_ms)

    # ---- time -------------------------------------------------------------
    def tick(self, now_ms: int) -> list[Emit]:
        s = self.state
        emits: list[Emit] = []
        for c in self.clients.values():
            if c.state == CATCHING_UP and now_ms - c.state_since_ms >= CATCHUP_MAX_MS:
                self._set_state(c, BEHIND, now_ms)
            elif (c.state == BEHIND and c.zone_since_ms is not None and c.last_incoming == READY
                  and self._can_afford(c.user_id)
                  and now_ms - c.zone_since_ms >= HOLD_RETURN_MS):
                self._set_state(c, READY, now_ms)
        if (s.playing and s.hold_reason is None and s.duration_ms > 0
                and position_at(s, now_ms) >= s.duration_ms):
            s.anchor_pos_ms = s.duration_ms
            s.anchor_server_ms = now_ms
            s.playing = False
            emits.append(self._bump(now_ms, "pause", None))
        emits.extend(self._evaluate(now_ms))
        return emits

    # ---- holds ------------------------------------------------------------
    def _evaluate(self, now_ms: int) -> list[Emit]:
        s = self.state
        emits: list[Emit] = []
        if s.playing and s.hold_reason is None:
            buffering = [c for c in self._wait_set() if c.state == BUFFERING]
            if buffering:
                e = self._create_hold(buffering, now_ms)
                if e is not None:
                    emits.append(e)
        if s.hold_reason is not None:
            emits.extend(self._progress_hold(now_ms))
        return emits

    def _create_hold(self, buffering: list[ClientSync], now_ms: int) -> Optional[Emit]:
        s = self.state
        while self._hold_starts and now_ms - self._hold_starts[0] >= 60_000:
            self._hold_starts.popleft()
        if len(self._hold_starts) >= HOLDS_PER_MINUTE:
            if self._storm_logged_ms is None or now_ms - self._storm_logged_ms >= 60_000:
                self._storm_logged_ms = now_ms
                log.warning("room %s: hold storm guard, no more holds this minute", self.room_id)
            return None
        first = min(buffering, key=lambda c: (c.state_since_ms, c.pos_ms))
        here = self.pos_now(now_ms)
        s.anchor_pos_ms = clamp(first.pos_ms, max(0, here - ANCHOR_BACK_MS), here)
        s.anchor_server_ms = now_ms
        s.playing = False
        s.hold_reason = HOLD_BUFFERING
        s.hold_since_ms = now_ms
        self.hold_users = {c.user_id for c in buffering}
        self._hold_starts.append(now_ms)
        return self._bump(now_ms, "hold", None)

    def _progress_hold(self, now_ms: int) -> list[Emit]:
        s = self.state
        elapsed = now_ms - (s.hold_since_ms or now_ms)
        # Members out of patience or out of budget stop holding the room.
        done: set[str] = set()
        for c in self._wait_set():
            if c.state != BUFFERING or c.user_id in done:
                continue
            spent = self.spent.get(c.user_id, 0)
            if elapsed >= HOLD_MAX_MS or spent + elapsed + LEAD_MS >= HOLD_BUDGET_MS:
                done.add(c.user_id)
        for u in done:
            self.spent[u] = self.spent.get(u, 0) + elapsed + LEAD_MS
            self.hold_users.discard(u)
            for c in self.clients.values():
                if c.user_id == u and c.state in (BUFFERING, READY):
                    self._set_state(c, BEHIND, now_ms)
        still = [c for c in self._wait_set() if c.state == BUFFERING]
        # A member dropped for patience or budget is a reason to resume now, not
        # to wait out HOLD_MIN_MS: the room has already waited longer than it owes.
        if not still and (elapsed >= HOLD_MIN_MS or done):
            self._charge_hold(self.hold_users, elapsed + LEAD_MS)
            self._clear_hold()
            s.playing = True
            s.anchor_server_ms = now_ms + LEAD_MS
            return [self._bump(now_ms, "resume", None)]
        return []

    # ---- reading ----------------------------------------------------------
    def member_label(self, user_id: str) -> str:
        """What other members see for this person: ready, buffering, behind, away."""
        states = [c.state for c in self.clients.values() if c.user_id == user_id and c.has_player]
        if not states:
            return READY
        if BEHIND in states:
            return BEHIND
        if any(x in (BUFFERING, CATCHING_UP, JOINING) for x in states):
            return BUFFERING
        if all(x == AWAY for x in states):
            return AWAY
        return READY
