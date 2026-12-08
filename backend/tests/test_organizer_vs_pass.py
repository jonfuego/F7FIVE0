"""The organizer against a running library pass (Checker's checkpoint, blocker 1).

A pass holds the organizer lock for its whole length. The organizer endpoints
must refuse (409 scan_running) while one runs, and an apply, undo or preview
that still loses the check-to-start race must change nothing AND say so on the
journal. Everything here uses the REAL locks and the real `run_pass`; only the
pass body is a fake that waits for the test.
"""
from __future__ import annotations

import threading
import uuid
from unittest.mock import patch

import pytest

from app import scheduler
from app.models.organizer import OrganizerJournal
from app.services import organizer
from tests.api.test_admin_organizer import _journal, _lib

WAIT = 10.0
BASE = "/api/admin/library/organizer"


@pytest.fixture(autouse=True)
def _queue(monkeypatch):
    scheduler.reset_queue_for_tests()
    yield
    scheduler.reset_queue_for_tests()


class RunningPass:
    """A real `run_pass` on a thread, held inside its body until released."""

    def __init__(self, monkeypatch):
        self.inside = threading.Event()
        self.release = threading.Event()

        def body(batch):
            self.inside.set()
            assert self.release.wait(WAIT), "pass never released"

        monkeypatch.setattr(scheduler, "_execute_batch", body)
        self.thread = threading.Thread(
            target=lambda: scheduler.run_pass(scheduler._Batch("full", {}, set())), daemon=True)

    def __enter__(self):
        self.thread.start()
        assert self.inside.wait(WAIT)
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.thread.join(WAIT)
        assert not self.thread.is_alive()


def _journal_row(db, jid):
    db.expire_all()
    return db.get(OrganizerJournal, jid)


# ------------------------------------------------------------- the API refuses
@pytest.mark.parametrize("verb,state", [("apply", "preview"), ("undo", "done"), ("preview", None)])
def test_endpoints_refuse_409_while_a_pass_runs(client, db_session, monkeypatch, verb, state):
    lib = _lib(db_session)
    j = _journal(db_session, lib.id, state) if state else None
    db_session.commit()
    path = f"{BASE}/{lib.id}/{verb}" + (f"/{j.id}" if j else "")
    with RunningPass(monkeypatch), \
         patch("app.scheduler.trigger_organizer_apply") as ap, \
         patch("app.scheduler.trigger_organizer_undo") as un, \
         patch("app.scheduler.trigger_organizer_preview") as pv:
        # Isolate the new check: the older checks must not be what answers.
        with patch("app.services.scan_status.is_running", return_value=False), \
             patch("app.services.scan_status.arr_is_running", return_value=False), \
             patch("app.services.organizer.is_organizer_running", return_value=False):
            r = client.post(path)
    assert r.status_code == 409 and r.json()["detail"] == "scan_running"
    assert not (ap.called or un.called or pv.called), "nothing may be queued"
    if j:
        assert _journal_row(db_session, j.id).state == state and _journal_row(db_session, j.id).error is None


def test_endpoints_accept_when_no_pass_runs(client, db_session):
    lib = _lib(db_session)
    j = _journal(db_session, lib.id, "preview")
    db_session.commit()
    with patch("app.scheduler.trigger_organizer_apply") as ap:
        r = client.post(f"{BASE}/{lib.id}/apply/{j.id}")
    assert r.status_code == 202 and ap.called


# --------------------------------------------- the race: API passed, pass got there first
def _race_trigger(fn_name):
    """Stands in for the queued job: the API's checks already passed, and by the
    time the job runs a pass holds the lock. Calls the real scheduler job."""
    real = getattr(scheduler, fn_name)

    def run(*args):
        real(*args)
    return run


@pytest.mark.parametrize("verb,state,job", [
    ("apply", "preview", "_run_organizer_apply"),
    ("undo", "done", "_run_organizer_undo"),
])
def test_a_lost_race_changes_nothing_and_is_reported_on_the_journal(
        client, db_session, monkeypatch, verb, state, job):
    lib = _lib(db_session)
    j = _journal(db_session, lib.id, state)
    db_session.commit()
    jid = j.id
    run_job = _race_trigger(job)
    with RunningPass(monkeypatch):
        # The check-to-start window: both checks saw an idle organizer.
        with patch("app.scheduler.pass_in_progress", return_value=False), \
             patch("app.services.organizer.is_organizer_running", return_value=False), \
             patch("app.services.scan_status.is_running", return_value=False), \
             patch("app.services.scan_status.arr_is_running", return_value=False), \
             patch(f"app.scheduler.trigger_organizer_{verb}", side_effect=lambda jid_, uid: run_job(jid_, uid)):
            r = client.post(f"{BASE}/{lib.id}/{verb}/{jid}")
    assert r.status_code == 202, "the request itself was accepted: the outcome must show on the journal"

    row = _journal_row(db_session, jid)
    assert row.state == state, "state unchanged"
    assert row.error and "Not started" in row.error and "Nothing was changed" in row.error
    body = client.get(f"{BASE}/journals/{jid}").json()
    assert body["state"] == state and "Not started" in (body["error"] or ""), "visible through the API"


def test_a_lost_preview_race_leaves_a_visible_failed_journal(client, db_session, monkeypatch):
    from tests.conftest import make_active_session
    user = make_active_session(db_session)[0]
    lib = _lib(db_session)
    db_session.commit()
    before = db_session.query(OrganizerJournal).count()
    with RunningPass(monkeypatch):
        scheduler._run_organizer_preview(lib.id, user.id)
    db_session.expire_all()
    rows = db_session.query(OrganizerJournal).all()
    assert len(rows) == before + 1
    new = [r for r in rows if r.state == "failed"][0]
    assert new.library_id == lib.id and "Preview not started" in new.error and new.item_count == 0


def test_apply_runs_normally_when_no_pass_holds_the_lock(db_session, tmp_path):
    lib = _lib(db_session)
    j = _journal(db_session, lib.id, "preview")
    db_session.commit()
    organizer.apply_run(j.id, uuid.uuid4())
    row = _journal_row(db_session, j.id)
    assert row.state == "done" and row.error is None


def test_pass_in_progress_covers_the_taken_batch_and_clears_afterwards(monkeypatch):
    seen = {}
    hold = threading.Event()
    reached = threading.Event()

    def hook(name):
        if name == "after_take":
            seen["during_take"] = scheduler.pass_in_progress()
            reached.set()
            assert hold.wait(WAIT)

    monkeypatch.setattr(scheduler, "_execute_batch", lambda b: None)
    monkeypatch.setattr(scheduler, "_seam_hook", hook)
    assert scheduler.pass_in_progress() is False
    scheduler.request_pass(["movies"], "full")
    assert reached.wait(WAIT)
    assert seen["during_take"] is True, "between the take and run_pass is already 'in progress'"
    hold.set()
    end = __import__("time").time() + WAIT
    while scheduler.pass_in_progress() and __import__("time").time() < end:
        __import__("time").sleep(0.02)
    assert scheduler.pass_in_progress() is False
