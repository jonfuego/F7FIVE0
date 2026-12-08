"""An *arr app that is down, refusing the key, or lost part way is a warning on its row, never a red
error, and the probe keeps a down app from costing one timeout per item (spec v2 5.2 and 5.4).

Fixtures and the fake client come from test_arr_sync_progress.py.
"""
from __future__ import annotations

import httpx
import pytest
from sqlalchemy import func, select

from app import scheduler
from app.models.movie import Movie
from app.services import scan_status, sync
from app.services.arr import RadarrClient
from app.services.arr._base import ArrAuthError, ArrClientError, ArrUnreachableError
from tests.test_arr_sync_progress import (  # noqa: F401  (fixtures are used by name)
    FakeRadarr, _count, _radarr, _radarr_key, file_db, libs, radarr60,
)


@pytest.fixture(autouse=True)
def _reset_fake(monkeypatch):
    monkeypatch.setattr(FakeRadarr, "probe_error", None)
    monkeypatch.setattr(FakeRadarr, "probed", [])
    monkeypatch.setattr(FakeRadarr, "listed", 0)


def _status(file_db) -> dict:
    with file_db() as db:
        return scan_status.arr_read(db)


def test_a_down_app_is_a_warning_and_the_probe_spares_the_listing(file_db, radarr60, monkeypatch):
    monkeypatch.setattr(FakeRadarr, "probe_error", ArrUnreachableError("radarr probe failed: timed out"))

    scheduler._run_full_sync(["radarr"])

    entry = _radarr(file_db)
    assert entry["state"] == "unreachable"
    assert entry["warning"] == "Folder scan done; Radarr unreachable, details skipped."
    assert "error" not in entry and entry["errors"] == 0
    st = _status(file_db)
    assert st["state"] == "idle" and st["last_error"] is None, "a warning is not a red error"
    assert FakeRadarr.probed == [5.0] and FakeRadarr.listed == 0, "no listing and no per-item waiting"
    assert _count(file_db, Movie) == 0


def test_a_refused_key_is_its_own_warning(file_db, radarr60, monkeypatch):
    monkeypatch.setattr(FakeRadarr, "probe_error", ArrAuthError("radarr rejected API key (401)", status_code=401))
    scheduler._run_full_sync(["radarr"])
    entry = _radarr(file_db)
    assert entry["state"] == "rejected"
    assert entry["warning"] == "Folder scan done; Radarr rejected the API key, details skipped."
    assert "error" not in entry and _status(file_db)["last_error"] is None


def test_losing_the_app_part_way_keeps_the_saved_batch_and_says_how_far_it_got(file_db, radarr60, monkeypatch):
    real = sync._match_movie
    calls = {"n": 0}

    def lose(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 31:
            raise ArrUnreachableError("radarr GET movie failed: connection reset")
        return real(*args, **kwargs)

    monkeypatch.setattr(sync, "_match_movie", lose)
    scheduler._run_full_sync(["radarr"])

    entry = _radarr(file_db)
    assert entry["state"] == "unreachable"
    assert entry["warning"] == (f"Folder scan done; Radarr stopped answering after {sync.BATCH_SIZE} of 60 movies, "
                                "the rest of its details were skipped.")
    assert entry["errors"] == 0 and "error" not in entry and _status(file_db)["last_error"] is None
    assert _count(file_db, Movie) == sync.BATCH_SIZE


def test_our_own_exception_is_still_a_red_failure(file_db, radarr60, monkeypatch):
    def bug(*a, **k):
        raise RuntimeError("a bug of ours")
    monkeypatch.setattr(sync, "_match_movie", bug)
    scheduler._run_full_sync(["radarr"])
    entry = _radarr(file_db)
    assert entry["state"] == "failed" and "warning" not in entry
    assert "a bug of ours" in (_status(file_db)["last_error"] or "")


def test_last_ok_at_survives_a_warning_and_the_warning_clears_on_the_next_good_pass(file_db, radarr60, monkeypatch):
    scheduler._run_full_sync(["radarr"])
    ok = _radarr(file_db)
    assert ok["state"] == "done" and ok["last_ok_at"] and "warning" not in ok

    monkeypatch.setattr(FakeRadarr, "probe_error", ArrUnreachableError("down"))
    scheduler._run_full_sync(["radarr"])
    down = _radarr(file_db)
    assert down["state"] == "unreachable" and down["last_ok_at"] == ok["last_ok_at"]
    assert _count(file_db, Movie) == 60, "a down app removes nothing"

    monkeypatch.setattr(FakeRadarr, "probe_error", None)
    scheduler._run_full_sync(["radarr"])
    back = _radarr(file_db)
    assert back["state"] == "done" and "warning" not in back and back["last_ok_at"] >= ok["last_ok_at"]


def test_a_warning_does_not_stop_the_next_app(file_db, radarr60, monkeypatch):
    from app.config import settings
    from app.services import arr_settings
    monkeypatch.setattr(settings, "sonarr_api_key", "abc")
    arr_settings.reset_cache()
    ran = []
    monkeypatch.setattr(sync, "_run_sonarr", lambda db, stats: ran.append("sonarr"))
    monkeypatch.setattr(FakeRadarr, "probe_error", ArrUnreachableError("down"))
    stats = sync.full_sync(file_db(), only=["radarr", "sonarr"])
    assert ran == ["sonarr"]
    assert stats.warnings == {"radarr": "Folder scan done; Radarr unreachable, details skipped."} and stats.errors == 0


# -- the real client's probe -------------------------------------------------------------------------
def _client(handler) -> RadarrClient:
    c = RadarrClient("http://radarr.test", "k")
    c._client = httpx.Client(base_url="http://radarr.test/api/v3", transport=httpx.MockTransport(handler))
    return c


def test_the_probe_maps_answers_to_the_three_states_and_uses_a_5_second_timeout():
    seen = {}

    def ok(request):
        seen["timeout"] = request.extensions["timeout"]
        seen["path"] = request.url.path
        return httpx.Response(200, json={"appName": "Radarr"})

    assert _client(ok).probe() == {"appName": "Radarr"}
    assert seen["path"] == "/api/v3/system/status"
    assert seen["timeout"]["read"] == 5.0 and seen["timeout"]["connect"] == 5.0
    assert _client(ok).probe(timeout=2.0) and seen["timeout"]["read"] == 2.0

    with pytest.raises(ArrAuthError):
        _client(lambda r: httpx.Response(401)).probe()
    for code in (500, 502, 503):
        with pytest.raises(ArrUnreachableError):
            _client(lambda r, c=code: httpx.Response(c)).probe()

    def refuse(request):
        raise httpx.ConnectError("refused")

    def slow(request):
        raise httpx.ReadTimeout("timed out")

    for h in (refuse, slow):
        with pytest.raises(ArrUnreachableError):
            _client(h).probe()
    with pytest.raises(ArrClientError) as e:
        _client(lambda r: httpx.Response(404)).probe()
    assert not isinstance(e.value, (ArrUnreachableError, ArrAuthError))
    assert sync._reachability(e.value) == "unreachable", "a non-*arr answer is still a warning, not a red failure"
    assert sync._reachability(RuntimeError("x")) is None
