"""The shared room-sync vectors (docs/room-sync-vectors.json), run against the real
clock module, and against two mutants that must fail them (spec 12, Range A
negative controls: a `position_at` that ignores LEAD / the scheduled start)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import room_clock
from app.services.room_clock import RoomBrain, RoomState

VECTORS = json.loads(
    (Path(__file__).resolve().parents[3] / "docs" / "room-sync-vectors.json").read_text("utf-8")
)


def _state(d: dict) -> RoomState:
    return RoomState(
        rev=d.get("rev", 0), playing=d.get("playing", False),
        anchor_pos_ms=d.get("anchor_pos_ms", 0), anchor_server_ms=d.get("anchor_server_ms", 0),
        duration_ms=d.get("duration_ms", 0), last_transition_ms=d.get("last_transition_ms", 0),
        hold_reason=d.get("hold_reason"), hold_since_ms=d.get("hold_since_ms"),
    )


def check_position_vectors(position_at) -> list[str]:
    bad = []
    for v in VECTORS["position_at"]:
        got = position_at(_state(v["state"]), v["t"])
        if got != v["expect"]:
            bad.append(f"{v['name']}: got {got}, want {v['expect']}")
    return bad


def check_command_vectors() -> list[str]:
    bad = []
    for v in VECTORS["commands"]:
        brain = RoomBrain(_state(v["state"]))
        emits = brain.command(v["cmd"], v["now"], v["pos_ms"], "u9")
        s, want = brain.state, v["expect"]
        got = {"emit": emits[0].cmd if emits else None, "rev": s.rev, "playing": s.playing,
               "anchor_pos_ms": s.anchor_pos_ms, "anchor_server_ms": s.anchor_server_ms}
        if got != want:
            bad.append(f"{v['name']}: got {got}, want {want}")
    return bad


def _run_scenario(sc: dict) -> list[str]:
    bad = []
    brain = RoomBrain(_state(sc["state"]), "vec")
    brain.spent.update(sc.get("spent", {}))
    for c in sc["clients"]:
        brain.report(c["client_id"], c["user_id"], "ready", True, 0, 0, 0)  # registers it
        cs = brain.clients[c["client_id"]]
        cs.state = c["state"]
        cs.state_since_ms = 0
    brain.state.rev = sc["state"].get("rev", 0)  # the registration must not move the room
    for i, step in enumerate(sc["steps"]):
        t = step["t"]
        if step["op"] == "report":
            emits = brain.report(step["client"], step["user"], step["state"], True,
                                 step["pos_ms"], brain.state.rev, t)
        elif step["op"] == "tick":
            emits = brain.tick(t)
        elif step["op"] == "command":
            emits = brain.command(step["cmd"], t, step.get("pos_ms"), step["by"])
        elif step["op"] == "load":
            emits = brain.load(step["media_file_id"], step["duration_ms"], t, step["by"])
        else:
            raise AssertionError(step["op"])
        s, want = brain.state, step["expect"]
        got = {"emit": [e.cmd for e in emits]}
        for key in want:
            if key == "emit":
                continue
            if key == "hold":
                got[key] = s.hold_reason is not None
            elif key == "clients":
                got[key] = {cid: brain.clients[cid].state for cid in want[key]}
            elif key == "spent":
                got[key] = {u: brain.spent.get(u, 0) for u in want[key]} if want[key] else dict(brain.spent)
            else:
                got[key] = getattr(s, key)
        if got != want:
            bad.append(f"{sc['name']} / step {i} (t={t}): got {got}, want {want}")
    return bad


def check_scenarios() -> list[str]:
    bad = []
    for sc in VECTORS["scenarios"]:
        bad.extend(_run_scenario(sc))
    return bad


def test_vector_constants_match_the_module():
    for name, value in VECTORS["constants"].items():
        assert getattr(room_clock, name) == value, name


def test_position_vectors():
    assert check_position_vectors(room_clock.position_at) == []


def test_command_vectors():
    assert check_command_vectors() == []


def test_hold_and_catchup_scenarios():
    assert check_scenarios() == []


def test_vectors_are_not_empty():
    assert len(VECTORS["position_at"]) >= 5
    assert len(VECTORS["commands"]) >= 10
    assert len(VECTORS["scenarios"]) >= 15


# ---- mutants: each must be caught by the vectors --------------------------------------
def test_mutant_position_at_ignoring_the_scheduled_start_is_caught():
    def mutant(state, t_ms):
        if not state.playing:
            return state.anchor_pos_ms
        return state.anchor_pos_ms + (t_ms - state.anchor_server_ms)  # no max(0, ...)

    assert check_position_vectors(mutant) != []


def test_mutant_position_at_that_ignores_lead_entirely_is_caught():
    def mutant(state, t_ms):
        return state.anchor_pos_ms if not state.playing else state.anchor_pos_ms + t_ms

    assert check_position_vectors(mutant) != []


def test_mutant_commands_with_no_lead_are_caught(monkeypatch):
    monkeypatch.setattr(room_clock, "LEAD_MS", 0)
    assert check_command_vectors() != []
    assert check_scenarios() != []


def test_mutant_without_the_catchup_exemption_is_caught(monkeypatch):
    """Treat every buffering report as a real one (no joiner / behind / backstop
    exemption): the join, recovery and backstop scenarios must fail."""
    def mutant(self, c, prior, incoming, drift, now_ms):
        return incoming if incoming != "ready" else "ready"

    monkeypatch.setattr(RoomBrain, "_effective", mutant)
    bad = check_scenarios()
    names = " ".join(bad)
    assert "joiner" in names and "recovering from behind" in names and "backstop" in names


def test_mutant_without_the_backstop_is_caught(monkeypatch):
    monkeypatch.setattr(room_clock, "BACKSTOP_DRIFT_MS", 10**9)
    assert any("backstop" in b for b in check_scenarios())


def test_mutant_budget_that_ignores_the_restart_delay_is_caught(monkeypatch):
    """Charging only the hold's duration (the Checker v2 S2 finding) fails the vectors."""
    def mutant_charge(self, users, amount):
        for u in users:
            self.spent[u] = self.spent.get(u, 0) + max(0, amount - room_clock.LEAD_MS)

    monkeypatch.setattr(room_clock.RoomBrain, "_charge_hold", mutant_charge)
    assert any("duration plus LEAD" in b or "restart delays" in b for b in check_scenarios())
