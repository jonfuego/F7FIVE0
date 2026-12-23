"""refresh_movie and refresh_series log the same sync summary refresh_artist does
(HQ f7-refresh-summary-logs). A webhook refresh used to say nothing, so a
record left alone by the library boundary (deferred, refused alias) never
reached the log on that path. Synthetic payloads on the in-memory database."""
from __future__ import annotations

import logging

import pytest

from app.config import settings
from app.services import sync


@pytest.fixture(autouse=True)
def _arr(monkeypatch):
    monkeypatch.setattr(settings, "path_rewrite_rules", "")
    monkeypatch.setattr(sync.arr_settings, "configured", lambda app: True)
    monkeypatch.setattr(sync.arr_settings, "creds", lambda app: ("http://arr.invalid", "key"))


class _Base:
    def __init__(self, *_a):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def _messages(caplog) -> str:
    return "\n".join(r.getMessage() for r in caplog.records)


def test_refresh_movie_logs_its_sync_summary(db_session, monkeypatch, caplog):
    class Radarr(_Base):
        def get_movie(self, _id):
            return {"id": 5, "title": "Heat", "year": 1995, "path": "/movies/Heat (1995)"}

    monkeypatch.setattr(sync, "RadarrClient", Radarr)
    with caplog.at_level(logging.INFO, logger=sync.log.name):
        movie = sync.refresh_movie(db_session, 5)
    assert movie is not None and movie.radarr_id == 5
    assert "sync complete: movies=1 " in _messages(caplog)


def test_refresh_series_logs_its_sync_summary(db_session, monkeypatch, caplog):
    class Sonarr(_Base):
        def get_series(self, _id):
            return {"id": 7, "title": "Fargo", "tvdbId": 269613, "path": "/tv/Fargo"}

        def list_episodes(self, _id):
            return []

        def list_episode_files(self, _id):
            return []

    monkeypatch.setattr(sync, "SonarrClient", Sonarr)
    with caplog.at_level(logging.INFO, logger=sync.log.name):
        series = sync.refresh_series(db_session, 7)
    assert series is not None and series.sonarr_id == 7
    assert "sync complete: movies=0 series=1 " in _messages(caplog)


def test_refresh_series_still_logs_when_the_record_is_left_alone(db_session, monkeypatch, caplog):
    class Sonarr(_Base):
        def get_series(self, _id):
            return {"id": 7, "title": "Fargo", "path": "/tv/Fargo"}

        def list_episodes(self, _id):
            return []

        def list_episode_files(self, _id):
            return []

    monkeypatch.setattr(sync, "SonarrClient", Sonarr)
    monkeypatch.setattr(sync, "_upsert_series", lambda *a, **k: None)
    with caplog.at_level(logging.INFO, logger=sync.log.name):
        assert sync.refresh_series(db_session, 7) is None
    assert "sync complete:" in _messages(caplog)
