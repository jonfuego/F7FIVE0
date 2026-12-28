"""The room brain beyond the shared vectors: bounds, the storm guard, wait-set
membership and bookkeeping that the vectors do not enumerate."""
from __future__ import annotations

import logging

from app.services import room_clock
from app.services.room_clock import (
    HOLD_BUDGET_MS, HOLD_MIN_MS, LEAD_MS, RoomBrain, RoomState, position_at,
)


def _brain(**kw) -> RoomBrain:
    st = RoomState(rev=3, playing=True, anchor_pos_ms=10_000, anchor_server_ms=0,
                   duration_ms=600_000, **kw)
    return RoomBrain(st, "r1")


def _ready(brain: RoomBrain, cid: str, uid: str, now: int = 0) -> None:
    brain.report(cid, uid, "ready", True, brain.pos_now(now), brain.state.rev, now)
    brain.clients[cid].state = "ready"


def test_a_flaky_member_cannot_stall_the_room_more_than_its_budget_per_file():
    """Checker v2 S2: ~20 short holds of 0.5 s + 1.2 s restart used to fit in a
    10 s budget (about 34 s of stall). With the restart delay charged, the total
    stall caused by one member stays inside the budget however often it buffers."""
    b = _brain()
    _ready(b, "a", "u1")
    _ready(b, "f", "flaky")
    t, stall, holds = 2_000, 0, 0
    for _ in range(60):
        emits = b.report("f", "flaky", "buffering", True, b.pos_now(t), b.state.rev, t)
        if any(e.cmd == "hold" for e in emits):
            holds += 1
            start = t
            t += 100
            b.report("f", "flaky", "ready", True, b.pos_now(t), b.state.rev, t)
            t = start + HOLD_MIN_MS
            emits = b.tick(t)
            assert [e.cmd for e in emits] == ["resume"]
            stall += b.state.anchor_server_ms - start       # duration + LEAD
        t = max(t, b.state.anchor_server_ms) + 3_000
        b.tick(t)
        if b.clients["f"].state == "behind":
            break
    assert holds >= 3
    assert stall <= HOLD_BUDGET_MS, (stall, holds)
    assert b.clients["f"].state == "behind"
    # ... and the old accounting (duration only) would have allowed more than 10 s.
    old_allowed_holds = HOLD_BUDGET_MS // HOLD_MIN_MS
    assert old_allowed_holds * (HOLD_MIN_MS + LEAD_MS) > HOLD_BUDGET_MS * 3


def test_budget_is_per_member_and_per_file():
    b = _brain()
    _ready(b, "a", "u1")
    _ready(b, "f", "flaky")
    b.spent["flaky"] = 9_000
    emits = b.report("f", "flaky", "buffering", True, b.pos_now(1000), 3, 1000)
    assert emits == [] and b.clients["f"].state == "behind"      # out for this file
    b.load("m2", 300_000, 5_000, "u1")
    assert b.spent == {}
    assert b.clients["f"].state == "ready"                        # budget reset by load
    emits = b.report("f", "flaky", "buffering", True, 0, b.state.rev, 5_200)
    assert [e.cmd for e in emits] == ["hold"]


def test_one_member_with_two_clients_is_charged_once():
    b = _brain()
    _ready(b, "p", "u2")
    _ready(b, "t", "u2")
    b.report("p", "u2", "buffering", True, b.pos_now(2000), 3, 2000)
    b.report("t", "u2", "buffering", True, b.pos_now(2000), 4, 2100)
    b.report("p", "u2", "ready", True, b.pos_now(2300), 4, 2300)
    b.report("t", "u2", "ready", True, b.pos_now(2300), 4, 2300)
    assert [e.cmd for e in b.tick(2500)] == ["resume"]
    assert b.spent["u2"] == 500 + LEAD_MS


def test_hold_storm_guard_stops_the_seventh_hold_in_a_minute(caplog):
    b = _brain()
    for i in range(8):
        _ready(b, f"c{i}", f"u{i}")
    t = 1_000
    made = 0
    with caplog.at_level(logging.WARNING, logger="f7five0.room_clock"):
        for i in range(8):
            emits = b.report(f"c{i}", f"u{i}", "buffering", True, b.pos_now(t), b.state.rev, t)
            if any(e.cmd == "hold" for e in emits):
                made += 1
                b.report(f"c{i}", f"u{i}", "ready", True, b.pos_now(t + 100), b.state.rev, t + 100)
                assert [e.cmd for e in b.tick(t + 500)] == ["resume"]
            t += 3_000
    assert made == 6
    assert b.state.playing and b.state.hold_reason is None   # the 7th and 8th never held
    storms = [r for r in caplog.records if "storm" in r.getMessage()]
    assert len(storms) == 1                                    # logged once, not per report
    # A minute after the first hold the guard lets one through again.
    t = 62_000
    emits = b.report("c7", "u7", "buffering", True, b.pos_now(t), b.state.rev, t)
    assert [e.cmd for e in emits] == ["hold"]


def test_a_client_without_a_player_never_holds():
    b = _brain()
    _ready(b, "p", "u1")
    emits = b.report("t", "u2", "buffering", False, 0, 3, 2000)
    assert emits == [] and b.state.playing


def test_a_buffering_client_whose_stream_closes_no_longer_holds_the_room():
    b = _brain()
    _ready(b, "a", "u1")
    _ready(b, "b", "u2")
    b.report("b", "u2", "buffering", True, b.pos_now(2000), 3, 2000)
    assert b.state.hold_reason is not None
    emits = b.mark_away("b", 2600)
    assert [e.cmd for e in emits] == ["resume"]
    assert b.clients["b"].state == "away"


def test_dropping_the_last_buffering_client_resumes():
    b = _brain()
    _ready(b, "b", "u2")
    b.report("b", "u2", "buffering", True, b.pos_now(2000), 3, 2000)
    assert [e.cmd for e in b.drop_client("b", 2700)] == ["resume"]


def test_hold_anchors_at_the_first_buffering_reporter():
    b = _brain()
    _ready(b, "a", "u1")
    _ready(b, "b", "u2")
    b.report("a", "u1", "buffering", True, 11_800, 3, 2000)
    assert b.state.hold_reason and b.state.anchor_pos_ms == 11_800
    b.report("b", "u2", "buffering", True, 10_500, 4, 2100)
    assert b.state.anchor_pos_ms == 11_800        # one hold, one anchor


def test_seek_during_a_hold_keeps_the_hold_and_stays_paused():
    b = _brain()
    _ready(b, "b", "u2")
    b.report("b", "u2", "buffering", True, b.pos_now(2000), 3, 2000)
    emits = b.command("seek", 3000, 50_000, "u9")
    assert [e.cmd for e in emits] == ["seek"]
    assert b.state.hold_reason is not None and not b.state.playing
    assert b.state.anchor_pos_ms == 50_000 and b.state.anchor_server_ms == 3000


def test_rev_moves_by_exactly_one_per_accepted_command():
    b = _brain()
    revs = [b.state.rev]
    for cmd, pos in (("pause", None), ("seek", 5_000), ("play", None), ("pause", None)):
        b.command(cmd, 20_000 + len(revs) * 100, pos, "u9")
        revs.append(b.state.rev)
    assert revs == [3, 4, 5, 6, 7]


def test_member_label_summarises_clients():
    b = _brain()
    assert b.member_label("nobody") == "ready"
    _ready(b, "p", "u2")
    assert b.member_label("u2") == "ready"
    b.report("p", "u2", "buffering", True, b.pos_now(2000), 3, 2000)
    assert b.member_label("u2") == "buffering"
    b.mark_away("p", 2100)
    assert b.member_label("u2") == "away"
    b.clients["p"].state = "behind"
    assert b.member_label("u2") == "behind"


def test_position_at_is_the_module_function_the_brain_uses():
    b = _brain()
    assert b.pos_now(5_000) == position_at(b.state, 5_000) == 15_000
    assert room_clock.position_at(b.state, 5_000) == 15_000
