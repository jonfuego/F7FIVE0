"""The handover rows of the shared vectors (docs/room-sync-vectors.json), run against the
real clock module, and against mutants that must fail them. Web and app read the same rows."""
from __future__ import annotations

from app.services import room_clock
from app.services.room_clock import RoomBrain

from tests.services.test_room_vectors import VECTORS, _state


def check_handover_at(fn) -> list[str]:
    bad = []
    for v in VECTORS["handover_at"]:
        got = fn(_state(v["state"]), v["has_next"])
        if got != v["expect"]:
            bad.append(f"{v['name']}: got {got}, want {v['expect']}")
    return bad


def apply_due(brain: RoomBrain, has_next: bool, next_duration_ms: int, now: int, at_fn=None):
    """What `room_queue.settle` does with the pure parts: compute the boundary, and when
    the clock has reached it start the next item exactly there."""
    at = (at_fn or room_clock.handover_at)(brain.state, has_next)
    if at is None or now < at:
        return []
    return brain.handover("next", next_duration_ms, at, now)


def check_handover_apply(at_fn=None) -> list[str]:
    bad = []
    for v in VECTORS["handover_apply"]:
        brain = RoomBrain(_state(v["state"]))
        emits = apply_due(brain, v["has_next"], v["next_duration_ms"], v["now"], at_fn)
        s = brain.state
        got = {"applies": bool(emits), "rev": s.rev, "playing": s.playing,
               "anchor_pos_ms": s.anchor_pos_ms, "anchor_server_ms": s.anchor_server_ms,
               "duration_ms": s.duration_ms}
        if got != v["expect"]:
            bad.append(f"{v['name']}: got {got}, want {v['expect']}")
    return bad


def test_handover_at_vectors():
    assert check_handover_at(room_clock.handover_at) == []


def test_handover_apply_vectors():
    assert check_handover_apply() == []


def test_the_handover_vectors_are_not_empty():
    assert len(VECTORS["handover_at"]) >= 9 and len(VECTORS["handover_apply"]) >= 5


# ---- mutants the vectors must catch --------------------------------------------------------
def test_mutant_handover_that_ignores_a_pause_or_a_hold_is_caught():
    def mutant(state, has_next):
        if not has_next or state.duration_ms <= 0:
            return None
        return state.anchor_server_ms + max(0, state.duration_ms - state.anchor_pos_ms)

    bad = check_handover_at(mutant)
    assert any("paused" in b for b in bad) and any("hold" in b for b in bad)


def test_mutant_handover_that_ignores_the_anchor_position_is_caught():
    def mutant(state, has_next):
        if not has_next or not state.playing or state.hold_reason is not None or state.duration_ms <= 0:
            return None
        return state.anchor_server_ms + state.duration_ms

    assert any("seek" in b for b in check_handover_at(mutant))


def test_mutant_handover_applied_at_now_is_caught(monkeypatch):
    def at_now(self, media_file_id, duration_ms, at_ms, now_ms, by=None):
        s = self.state
        s.media_file_id, s.duration_ms, s.anchor_pos_ms = media_file_id, duration_ms, 0
        s.anchor_server_ms, s.playing = now_ms, True
        return [self._bump(now_ms, "load", by)]

    monkeypatch.setattr(RoomBrain, "handover", at_now)
    assert any("never at now" in b for b in check_handover_apply())
