"""The library-pass queue: one long-lived worker, a pending union, run_pass as the
only owner of the locks (spec v3 section 1, v4 lock order).

Every test drives the REAL worker thread with a fake `_execute_batch`, so no
scan, database or network is involved. Seams (`scheduler._seam_hook`) let a test
inject a request at an exact point; each wait is bounded so a hang fails.
"""
from __future__ import annotations

import threading
import time

import pytest

from app import scheduler
from app.services import organizer

WAIT = 10.0
_RealThread = threading.Thread   # `scheduler.threading` IS this module: tests that patch Thread keep the real one here


@pytest.fixture(autouse=True)
def queue(monkeypatch):
    scheduler.reset_queue_for_tests()
    monkeypatch.setattr(scheduler, "_scheduler", object())  # triggers are no-ops without it
    monkeypatch.setattr(scheduler, "ORGANIZER_WAIT_SEC", 0.2)
    yield
    scheduler.reset_queue_for_tests()


class Fake:
    """A fake `_execute_batch`: records every batch, who ran it, and how many
    ran at once."""

    def __init__(self, monkeypatch, hold: dict | None = None):
        self.batches: list[dict] = []
        self.threads: list[int] = []
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.hold = hold or {}
        monkeypatch.setattr(scheduler, "_execute_batch", self)

    def __call__(self, batch):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.threads.append(threading.get_ident())
            self.batches.append(dict(batch.modes()))
            scheduler._pass_seam("mid_pass")
            ev = self.hold.get("run")
            if ev is not None:
                assert ev.wait(WAIT), "a held pass was never released"
        finally:
            with self.lock:
                self.active -= 1
            self.done.set()

    def wait_for(self, n: int, timeout: float = WAIT) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if len(self.batches) >= n and self.active == 0:
                return True
            time.sleep(0.02)
        return False


def settle(fake: Fake, n: int, extra: float = 0.4) -> None:
    assert fake.wait_for(n), f"expected {n} pass(es), saw {len(fake.batches)}: {fake.batches}"
    time.sleep(extra)  # no further pass may start
    assert len(fake.batches) == n, f"extra passes ran: {fake.batches}"


class Gate:
    """A seam hook that holds the worker at one named seam until released."""

    def __init__(self, name: str):
        self.name = name
        self.reached = threading.Event()
        self.release = threading.Event()
        self.first = True

    def __call__(self, seam: str) -> None:
        if seam == self.name and self.first:
            self.first = False
            self.reached.set()
            assert self.release.wait(WAIT), "seam never released"


# --------------------------------------------------------------------------- T1
def test_t1_request_after_last_check_is_served_by_the_same_worker(monkeypatch):
    fake = Fake(monkeypatch)
    gate = Gate("after_pass_before_recheck")
    monkeypatch.setattr(scheduler, "_seam_hook", gate)
    scheduler.request_pass(["tv"], "full")
    assert gate.reached.wait(WAIT)
    scheduler.request_pass(["movies"], "full")   # after the worker's last check
    gate.release.set()
    settle(fake, 2)
    assert fake.batches == [{"tv": "full"}, {"movies": "full"}]
    assert len(set(fake.threads)) == 1, "every pass must run on the one worker thread"
    assert fake.max_active == 1


def test_t1_mutant_fixed_id_dispatch_loses_the_request():
    """The v2 design (an APScheduler job with a fixed id, max_instances=1 and a
    `_running` flag cleared before the callable returns) skips a request that
    lands at the same seam. This mutant must FAIL the T1 scenario, which shows
    the scenario really detects the old design."""
    from apscheduler.schedulers.background import BackgroundScheduler

    lock = threading.Lock()
    pending: list[str] = []
    served: list[str] = []
    state = {"running": False}
    in_drain = threading.Event()
    release = threading.Event()
    sched = BackgroundScheduler(timezone="UTC")
    sched.start()

    def drain():
        while True:
            with lock:
                if not pending:
                    state["running"] = False   # v2: released before the callable returns
                    break
                served.append(pending.pop(0))
        in_drain.set()
        release.wait(WAIT)

    def request(name):
        with lock:
            pending.append(name)
            if state["running"]:
                return
            state["running"] = True
        sched.add_job(drain, id="folder_scan_drain", max_instances=1, replace_existing=False)

    try:
        request("tv")
        assert in_drain.wait(WAIT)
        request("movies")          # flag is clear, the old callable has not returned
        time.sleep(0.6)            # let the scheduler try (and refuse) the second instance
        release.set()
        time.sleep(0.8)
        assert served == ["tv"], "the mutant was expected to lose the second request"
        assert pending == ["movies"], "and leave it pending with nothing to run it"
    finally:
        release.set()
        sched.shutdown(wait=False)


# --------------------------------------------------------------------------- T2
@pytest.mark.parametrize("seam", ["before_take", "after_take", "mid_pass", "after_wait"])
def test_t2_a_request_at_every_seam_is_served_exactly_once(monkeypatch, seam):
    fake = Fake(monkeypatch)
    fired = []

    def hook(name):
        if name == seam and not fired:
            fired.append(name)
            scheduler.request_pass(["music"], "full")

    monkeypatch.setattr(scheduler, "_seam_hook", hook)
    scheduler.request_pass(["movies"], "full")
    expected = {"movies", "music"}
    if seam == "after_wait":
        # The worker only waits when idle: let the first pass finish, then wake
        # it with a second request; the hook adds Music right after the wake.
        assert fake.wait_for(1) and not fired
        scheduler.request_pass(["tv"], "full")
        expected = {"movies", "tv", "music"}
    end = time.time() + WAIT
    while time.time() < end and {m for b in fake.batches for m in b} != expected:
        time.sleep(0.02)
    time.sleep(0.5)                       # nothing may be repeated
    served = [m for b in fake.batches for m in b]
    assert fired == [seam], "the seam was never reached"
    assert sorted(served) == sorted(expected), f"each library exactly once, got {fake.batches}"
    assert fake.max_active == 1


# --------------------------------------------------------------------------- T3
class _FlakyThread(threading.Thread):
    fails_left = 0

    def start(self):
        if _FlakyThread.fails_left > 0:
            _FlakyThread.fails_left -= 1
            raise RuntimeError("can't start new thread")
        super().start()


# --------------------------------------------------------------------------- T3 (concurrent)
class _BarrierThread(threading.Thread):
    """`start` raises, but the FIRST failing call parks at a barrier between
    the caller's accept and its failure, so a second request can arrive there."""
    fails_left = 0
    in_start = threading.Event()
    proceed = threading.Event()
    first = True

    def start(self):
        if _BarrierThread.fails_left > 0:
            _BarrierThread.fails_left -= 1
            if _BarrierThread.first:
                _BarrierThread.first = False
                _BarrierThread.in_start.set()
                assert _BarrierThread.proceed.wait(WAIT)
            raise RuntimeError("can't start new thread")
        super().start()


@pytest.mark.parametrize("failures", [1, 2])
def test_t3_b_arrives_while_a_worker_start_is_failing(monkeypatch, failures):
    fake = Fake(monkeypatch)
    _BarrierThread.fails_left = failures
    _BarrierThread.in_start = threading.Event()
    _BarrierThread.proceed = threading.Event()
    _BarrierThread.first = True
    monkeypatch.setattr(scheduler.threading, "Thread", _BarrierThread)
    errors: list = []

    def ask(lib):
        try:
            scheduler.request_pass([lib], "full")
        except BaseException as exc:   # a request must never raise because of dispatch
            errors.append(exc)

    ta = _RealThread(target=ask, args=("movies",), daemon=True)
    tb = _RealThread(target=ask, args=("tv",), daemon=True)
    ta.start()
    assert _BarrierThread.in_start.wait(WAIT), "A never reached its worker start"
    tb.start()                       # B arrives between A's accept and A's failed start
    time.sleep(0.3)
    _BarrierThread.proceed.set()
    ta.join(WAIT)
    tb.join(WAIT)
    assert not ta.is_alive() and not tb.is_alive() and errors == []
    if failures == 2:
        with scheduler._cond:
            assert scheduler._lib_mode == {"movies": "full", "tv": "full"}, "both requests stay accepted"
        scheduler.ensure_worker()    # the watchdog tick
    end = time.time() + WAIT
    while time.time() < end and {m for b in fake.batches for m in b} != {"movies", "tv"}:
        time.sleep(0.02)
    time.sleep(0.4)
    served = [m for b in fake.batches for m in b]
    assert sorted(served) == ["movies", "tv"], f"each exactly once, got {fake.batches}"


@pytest.mark.parametrize("failures", [1, 2])
def test_t3_a_failed_worker_start_loses_nothing(monkeypatch, failures):
    fake = Fake(monkeypatch)
    _FlakyThread.fails_left = failures
    monkeypatch.setattr(scheduler.threading, "Thread", _FlakyThread)
    # A accepts Movies; the worker cannot start. B then accepts TV. Neither raises.
    scheduler.request_pass(["movies"], "full")
    scheduler.request_pass(["tv"], "full")
    assert fake.batches == []
    with scheduler._cond:
        assert scheduler._lib_mode == {"movies": "full", "tv": "full"}, "the pending union must be intact"
    # The watchdog tick (ensure_worker) is what retries.
    for _ in range(failures + 1):
        scheduler.ensure_worker()
    settle(fake, 1)
    assert fake.batches == [{"movies": "full", "tv": "full"}]


# --------------------------------------------------------------------------- T4
def _held_worker(monkeypatch):
    fake = Fake(monkeypatch)
    gate = Gate("before_take")
    monkeypatch.setattr(scheduler, "_seam_hook", gate)
    return fake, gate


@pytest.mark.parametrize("first,second,expected", [
    ((None, "details"), (["movies"], "full"),
     {"movies": "full", "tv": "details", "music": "details"}),
    ((["movies"], "full"), (None, "details"),
     {"movies": "full", "tv": "details", "music": "details"}),
    ((None, "full"), (["movies"], "details"),
     {"movies": "full", "tv": "full", "music": "full", "podcasts": "full", "music_videos": "full"}),
    ((["movies"], "details"), (None, "full"),
     {"movies": "full", "tv": "full", "music": "full", "podcasts": "full", "music_videos": "full"}),
])
def test_t4_modes_before_dispatch_in_either_order(monkeypatch, first, second, expected):
    fake, gate = _held_worker(monkeypatch)
    scheduler.request_pass(*first)             # starts the worker; it stops at before_take
    assert gate.reached.wait(WAIT)
    scheduler.request_pass(*second)
    gate.release.set()
    settle(fake, 1)
    assert fake.batches == [expected]


# --------------------------------------------------------------------------- T5
def test_t5_details_all_running_then_movies_full_runs_only_movies_next(monkeypatch):
    run = threading.Event()
    fake = Fake(monkeypatch, hold={"run": run})
    gate = Gate("mid_pass")
    monkeypatch.setattr(scheduler, "_seam_hook", gate)
    scheduler.request_pass(None, "details")
    assert gate.reached.wait(WAIT)
    scheduler.request_pass(["movies"], "full")   # arrives during the pass
    gate.release.set()
    run.set()
    settle(fake, 2)
    assert fake.batches[0] == {"movies": "details", "tv": "details", "music": "details"}
    assert fake.batches[1] == {"movies": "full"}


def test_t5_full_all_running_is_never_downgraded_by_a_details_request(monkeypatch):
    run = threading.Event()
    fake = Fake(monkeypatch, hold={"run": run})
    gate = Gate("mid_pass")
    monkeypatch.setattr(scheduler, "_seam_hook", gate)
    scheduler.request_pass(None, "full")
    assert gate.reached.wait(WAIT)
    scheduler.request_pass(["tv"], "details")
    gate.release.set()
    run.set()
    settle(fake, 2)
    assert set(fake.batches[0].values()) == {"full"} and "movies" in fake.batches[0]
    assert fake.batches[1] == {"tv": "details"}


# --------------------------------------------------------------------------- T6
def test_t6b_the_organizer_takes_its_lock_after_the_worker_took_the_batch(monkeypatch):
    """The REAL race, no faked run_pass: the worker has taken a batch, the
    organizer takes its lock before run_pass tries to, the real lock defers the
    pass, the batch goes back into the union, and it runs exactly once after
    the organizer finishes."""
    fake = Fake(monkeypatch)
    reached = threading.Event()
    go = threading.Event()

    def hook(name):
        if name == "after_take" and not reached.is_set():
            reached.set()
            assert go.wait(WAIT)

    monkeypatch.setattr(scheduler, "_seam_hook", hook)
    scheduler.request_pass(["movies"], "full")
    assert reached.wait(WAIT)
    assert scheduler.pass_in_progress(), "the taken batch counts as in progress for the API"
    assert organizer.try_take_lock(), "the organizer wins the lock in the gap"
    go.set()
    time.sleep(0.8)                     # run_pass is refused (real lock) and the worker waits
    assert fake.batches == [], "nothing ran while the organizer held its lock"
    with scheduler._cond:
        assert scheduler._lib_mode == {"movies": "full"}, "the deferred batch is back in the union"
    assert not scheduler.pass_in_progress()
    organizer.release_lock()
    settle(fake, 1)
    assert fake.batches == [{"movies": "full"}]    # exactly once


def test_t6_organizer_running_keeps_the_union_and_runs_one_pass(monkeypatch):
    fake = Fake(monkeypatch)
    assert organizer.try_take_lock()
    released = False
    try:
        threads_before = threading.active_count()
        scheduler.request_pass(["movies"], "full")
        scheduler.request_pass(["tv"], "details")
        scheduler.request_pass(["movies"], "details")
        time.sleep(0.8)                         # several organizer waits go by
        assert fake.batches == [], "nothing may run while the organizer holds its lock"
        with scheduler._cond:
            assert scheduler._lib_mode == {"movies": "full", "tv": "details"}
        assert threading.active_count() <= threads_before + 1   # the one worker, no retry thread
        organizer.release_lock()
        released = True
        settle(fake, 1)
        assert fake.batches == [{"movies": "full", "tv": "details"}]
    finally:
        if not released:
            organizer.release_lock()


# -------------------------------------------------------------------------- T11
def test_t11_run_pass_is_the_only_lock_owner_and_wrappers_do_not_deadlock(monkeypatch):
    seen = {}

    def fake_exec(batch):
        seen["organizer_held"] = organizer.is_organizer_running()
        seen["exec_held"] = scheduler._exec_lock.locked()

    monkeypatch.setattr(scheduler, "_execute_batch", fake_exec)
    monkeypatch.setattr(scheduler.arr_settings, "configured", lambda app: True)
    for call in (lambda: scheduler._run_folder_scan(), lambda: scheduler._run_folder_scan(["tv"]),
                 lambda: scheduler._run_full_sync(["radarr"]), lambda: scheduler._run_full_sync()):
        seen.clear()
        t = threading.Thread(target=call, daemon=True)
        t.start()
        t.join(30)
        assert not t.is_alive(), "a compat wrapper hung (self-deadlock)"
        assert seen == {"organizer_held": True, "exec_held": True}
    assert not scheduler._exec_lock.locked() and not organizer.is_organizer_running()


def test_t11_mutant_a_wrapper_that_holds_the_lock_deadlocks(monkeypatch):
    """The v3 pattern (the wrapper takes the plain lock, then run_pass takes it
    again) hangs. The bounded join proves the control detects it."""
    monkeypatch.setattr(scheduler, "_execute_batch", lambda b: None)
    batch = scheduler._Batch("full", {}, set())
    errors = []

    def mutant():
        try:
            with scheduler._exec_lock:
                scheduler.run_pass(batch)
        except RuntimeError as exc:   # the unblocking release below ends it
            errors.append(exc)

    t = threading.Thread(target=mutant, daemon=True)
    t.start()
    t.join(1.0)
    assert t.is_alive(), "the v3 pattern was expected to hang"
    scheduler._exec_lock.release()    # free the stuck thread so the suite ends clean
    t.join(10)
    assert not t.is_alive()


def test_run_pass_defers_when_the_organizer_holds_its_lock_and_runs_nothing(monkeypatch):
    ran = []
    monkeypatch.setattr(scheduler, "_execute_batch", lambda b: ran.append(1))
    assert organizer.try_take_lock()
    try:
        assert scheduler.run_pass(scheduler._Batch("full", {}, set())) == "deferred"
    finally:
        organizer.release_lock()
    assert ran == [] and not scheduler._exec_lock.locked()


def test_run_pass_releases_both_locks_when_the_pass_raises(monkeypatch):
    def boom(batch):
        raise RuntimeError("scan blew up")

    monkeypatch.setattr(scheduler, "_execute_batch", boom)
    assert scheduler.run_pass(scheduler._Batch("full", {}, set())) == "done"
    assert not scheduler._exec_lock.locked() and not organizer.is_organizer_running()


def test_deferred_batch_is_merged_back_and_run_after_the_organizer_finishes(monkeypatch):
    fake = Fake(monkeypatch)
    results = iter(["deferred", "done"])
    real_run_pass = scheduler.run_pass

    def flaky(batch):
        if next(results) == "deferred":
            return "deferred"
        return real_run_pass(batch)

    monkeypatch.setattr(scheduler, "run_pass", flaky)
    scheduler.request_pass(["music"], "full")
    settle(fake, 1)
    assert fake.batches == [{"music": "full"}]


# ------------------------------------------------------------------------ triggers
def test_two_triggers_for_different_libraries_before_dispatch_both_run(monkeypatch):
    """On 2ef3554 the second trigger replaced the queued job and its `only`, so
    one library was never scanned."""
    fake, gate = _held_worker(monkeypatch)
    scheduler.trigger_folder_scan_now(["movies"])
    assert gate.reached.wait(WAIT)
    scheduler.trigger_folder_scan_now(["tv"])
    gate.release.set()
    settle(fake, 1)
    assert fake.batches == [{"movies": "full", "tv": "full"}]


def test_arr_trigger_is_details_only_and_never_a_folder_scan(monkeypatch):
    fake = Fake(monkeypatch)
    scheduler.trigger_arr_sync_now(["radarr", "lidarr"])
    settle(fake, 1)
    assert fake.batches == [{"movies": "details", "music": "details"}]


def test_no_arr_job_is_registered_and_the_heartbeat_asks_for_a_pass(monkeypatch):
    assert not hasattr(scheduler, "JOB_FULL_SYNC")
    assert not hasattr(scheduler, "_arr_sync_lock") and not hasattr(scheduler, "_folder_scan_lock")
    fake = Fake(monkeypatch)
    scheduler._heartbeat()
    settle(fake, 1)
    assert set(fake.batches[0].values()) == {"full"} and "movies" in fake.batches[0]


def test_bad_mode_is_refused():
    with pytest.raises(ValueError):
        scheduler.request_pass(["movies"], "sideways")


def test_scheduler_registers_one_folder_heartbeat_at_the_approved_default(monkeypatch):
    from app.config import Settings, settings
    from apscheduler.schedulers.background import BackgroundScheduler

    default = Settings.model_fields["folder_scan_interval_minutes"].default
    monkeypatch.setattr(settings, "folder_scan_interval_minutes", default)
    monkeypatch.setattr(scheduler, "_scheduler", None)
    monkeypatch.setattr(scheduler, "ensure_worker", lambda: None)
    start = BackgroundScheduler.start
    monkeypatch.setattr(BackgroundScheduler, "start", lambda self: start(self, paused=True))
    try:
        service = scheduler.start()
        assert service.get_job("arr_full_sync") is None
        heartbeat = service.get_job(scheduler.JOB_FOLDER_SCAN)
        assert heartbeat.func is scheduler._heartbeat
        assert heartbeat.trigger.interval.total_seconds() == 900
        assert service.get_job(scheduler.JOB_PASS_WATCHDOG).func is scheduler.ensure_worker
    finally:
        scheduler.shutdown(wait=True)
