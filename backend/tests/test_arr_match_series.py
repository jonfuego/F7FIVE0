"""Sonarr details onto folder-scan rows: collect every candidate, then decide (spec v2 3.1, 3.2, 3.3).
The details stage never writes `media_files`. Calls `sync._upsert_series` / `_upsert_episode` directly.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.playback import WatchHistory
from app.models.tv import Episode, Season, Series
from app.models.user import User
from app.services import fold, sync

LIB = r"\\nas\media\TV"


def _user(db):
    u = User(username=f"u{uuid.uuid4().hex[:6]}", display_name="U", password_hash="x", role="member", is_active=True)
    db.add(u)
    db.flush()
    return u


def _scan_series(db, title, eps, *, sonarr_id=None, tvdb_id=None, tmdb_id=None, show=None):
    """A folder-scan series with ready episode files. eps: [(season, episode)]."""
    s = Series(title=title, sonarr_id=sonarr_id, tvdb_id=tvdb_id, tmdb_id=tmdb_id)
    db.add(s)
    db.flush()
    files = {}
    for sn, en in eps:
        if db.scalar(select(Season).where(Season.series_id == s.id, Season.season_number == sn)) is None:
            db.add(Season(series_id=s.id, season_number=sn))
        e = Episode(series_id=s.id, season_number=sn, episode_number=en)
        db.add(e)
        db.flush()
        f = MediaFile(kind=MediaKind.episode, ref_id=e.id,
                      path=f"{LIB}\\{show or title}\\S{sn:02d}E{en:02d}.mkv", scan_state=ScanState.ready)
        db.add(f)
        db.flush()
        files[(sn, en)] = (e, f)
    return s, files


def _payload(sid, title, *, tvdb=None, tmdb=None):
    return {"id": sid, "title": title, "tvdbId": tvdb, "tmdbId": tmdb}


def _paths(show, eps):
    return [f"{LIB}\\{show}\\S{sn:02d}E{en:02d}.mkv" for sn, en in eps]


def _tables(db):
    return tuple(db.scalar(select(func.count()).select_from(t)) for t in (Series, Season, Episode, MediaFile, WatchHistory))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "path_rewrite_rules", "")


def test_a_fileless_sonarr_row_and_the_scan_row_that_owns_the_files_become_one_row(db_session):
    """On 2ef3554 the sonarr-id lookup stops at the file-less row and the scan row stays beside it."""
    db = db_session
    arr = Series(title="Fargo", sonarr_id=5)
    db.add(arr)
    scan, files = _scan_series(db, "Fargo", [(1, 1), (1, 2)])
    ids = {k: f.id for k, (e, f) in files.items()}
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _payload(5, "Fargo", tvdb=269613), stats, paths=_paths("Fargo", [(1, 1), (1, 2)]))
    db.flush()

    rows = db.scalars(select(Series)).all()
    assert len(rows) == 1 and rows[0].sonarr_id == 5 and rows[0].tvdb_id == 269613 and out.id == rows[0].id
    assert stats.folded == 1 and stats.conflicts == 0
    for (sn, en), fid in ids.items():
        mf = db.get(MediaFile, fid)
        ep = db.get(Episode, mf.ref_id)
        assert ep.series_id == rows[0].id and (ep.season_number, ep.episode_number) == (sn, en)
        assert mf.scan_state == ScanState.ready


def test_the_two_rows_may_also_be_found_by_external_id_alone(db_session):
    db = db_session
    arr = Series(title="Fargo", sonarr_id=5, tvdb_id=269613)
    db.add(arr)
    scan, files = _scan_series(db, "Fargo (2014)", [(1, 1)], tvdb_id=None, tmdb_id=60622)
    stats = sync.SyncStats()
    sync._upsert_series(db, _payload(5, "Fargo", tvdb=269613, tmdb=60622), stats, paths=[])
    db.flush()
    rows = db.scalars(select(Series)).all()
    assert len(rows) == 1 and (rows[0].sonarr_id, rows[0].tvdb_id, rows[0].tmdb_id) == (5, 269613, 60622)


def test_an_episode_both_rows_have_keeps_one_row_the_file_and_the_watch_history(db_session):
    """Episode collision (spec v2 3.2): files and history move to the survivor's episode, the loser's is deleted."""
    db = db_session
    user = _user(db)
    arr = Series(title="Fargo", sonarr_id=5)
    db.add(arr)
    db.flush()
    db.add(Season(series_id=arr.id, season_number=1))
    arr_ep = Episode(series_id=arr.id, season_number=1, episode_number=1, title="The Crocodile's Dilemma")
    db.add(arr_ep)
    scan, files = _scan_series(db, "Fargo", [(1, 1), (1, 2)])
    scan_ep, f = files[(1, 1)]
    h = WatchHistory(user_id=user.id, media_file_id=f.id, started_at=datetime.now(timezone.utc),
                     ref_kind="episode", ref_id=scan_ep.id)
    db.add(h)
    db.flush()
    fid, hid = f.id, h.id

    sync._upsert_series(db, _payload(5, "Fargo"), sync.SyncStats(), paths=_paths("Fargo", [(1, 1), (1, 2)]))
    db.flush()

    series = db.scalar(select(Series))
    eps = db.scalars(select(Episode).where(Episode.series_id == series.id).order_by(Episode.episode_number)).all()
    assert [(e.season_number, e.episode_number) for e in eps] == [(1, 1), (1, 2)]
    assert db.scalar(select(func.count()).select_from(Episode)) == 2
    assert db.get(MediaFile, fid).ref_id == eps[0].id
    assert db.get(WatchHistory, hid).ref_id == eps[0].id
    assert eps[0].title == "The Crocodile's Dilemma"
    assert db.scalar(select(func.count()).select_from(Season)) == 1


def test_a_scan_row_with_another_sonarr_id_is_refused_and_both_rows_stay(db_session):
    db = db_session
    arr = Series(title="Fargo", sonarr_id=5)
    db.add(arr)
    scan, files = _scan_series(db, "Fargo", [(1, 1)], sonarr_id=6)
    before = _tables(db)
    stats = sync.SyncStats()

    out = sync._upsert_series(db, _payload(5, "Fargo"), stats, paths=_paths("Fargo", [(1, 1)]))
    db.flush()

    assert out is None and stats.conflicts == 1 and stats.folded == 0
    assert "sonarr_id" in stats.conflict_samples[0]
    assert _tables(db) == before
    assert {s.sonarr_id for s in db.scalars(select(Series)).all()} == {5, 6}


def test_two_series_with_different_tvdb_ids_and_one_title_are_never_adopted_or_folded(db_session):
    db = db_session
    scan, _ = _scan_series(db, "Battlestar Galactica", [(1, 1)], tvdb_id=71173)
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _payload(9, "Battlestar Galactica", tvdb=73545), stats, paths=[])
    db.flush()
    rows = db.scalars(select(Series)).all()
    assert len(rows) == 2 and stats.folded == 0 and stats.matched_by_name == 0
    assert out.id != scan.id and db.get(Series, scan.id).tvdb_id == 71173


def test_a_title_match_adopts_one_unclaimed_row_and_ambiguity_adopts_none(db_session):
    db = db_session
    one, _ = _scan_series(db, "The Wire", [(1, 1)], show="a")
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _payload(3, "The Wire"), stats, paths=[])
    assert out.id == one.id and stats.matched_by_name == 1

    # two unclaimed rows of one title: not adopted, a new row is made, nothing merged
    a, _ = _scan_series(db, "Lost", [(1, 1)], show="x")
    b, _ = _scan_series(db, "Lost", [(1, 1)], show="y")
    stats2 = sync.SyncStats()
    out2 = sync._upsert_series(db, _payload(4, "Lost"), stats2, paths=[])
    db.flush()
    assert out2.id not in (a.id, b.id) and stats2.ambiguous == 1 and stats2.folded == 0
    assert db.scalar(select(func.count()).select_from(Series).where(Series.title == "Lost")) == 3


def test_a_second_and_a_third_pass_change_nothing(db_session):
    db = db_session
    arr = Series(title="Fargo", sonarr_id=5)
    db.add(arr)
    _scan_series(db, "Fargo", [(1, 1), (1, 2)])
    payload = _payload(5, "Fargo", tvdb=269613)
    paths = _paths("Fargo", [(1, 1), (1, 2)])
    sync._upsert_series(db, payload, sync.SyncStats(), paths=paths)
    db.flush()
    first = (_tables(db), len((fold_journal(db))))
    for _ in range(2):
        s = sync.SyncStats()
        sync._upsert_series(db, payload, s, paths=paths)
        db.flush()
        assert (_tables(db), len(fold_journal(db))) == first and s.folded == 0


def fold_journal(db):
    from app.services import app_settings
    return (app_settings.get(db, fold.JOURNAL_KEY) or {}).get("entries", [])


def test_the_episode_upsert_never_writes_media_files(db_session):
    db = db_session
    s = Series(title="Fargo", sonarr_id=5)
    db.add(s)
    db.flush()
    payload = {"seasonNumber": 1, "episodeNumber": 1, "title": "T", "hasFile": True, "episodeFileId": 9}
    files = {9: {"id": 9, "path": f"{LIB}\\Fargo\\S01E01.mkv", "size": 10}}
    db.add(Season(series_id=s.id, season_number=1))
    sync._upsert_episode(db, s, payload, files, sync.SyncStats())
    db.flush()
    assert db.scalar(select(func.count()).select_from(MediaFile)) == 0
    assert db.scalar(select(func.count()).select_from(Episode)) == 1


def test_a_failed_series_fold_rolls_back_and_counts(db_session, monkeypatch):
    db = db_session
    arr = Series(title="Fargo", sonarr_id=5)
    db.add(arr)
    scan, files = _scan_series(db, "Fargo", [(1, 1)])
    e, f = files[(1, 1)]
    db.flush()

    def boom(*a, **k):
        raise RuntimeError("injected after the files moved")
    monkeypatch.setattr(fold, "journal", boom)  # fold_series calls it last, after moving files and episodes
    stats = sync.SyncStats()
    out = sync._upsert_series(db, _payload(5, "Fargo"), stats, paths=_paths("Fargo", [(1, 1)]))
    db.flush()
    assert out is None and stats.fold_failed == 1
    assert db.scalar(select(func.count()).select_from(Series)) == 2
    db.expire_all()
    assert db.get(MediaFile, f.id).ref_id == e.id
    assert db.get(Episode, e.id).series_id == scan.id


def test_fold_series_moves_seasons_art_locks_and_collections(db_session):
    from app.models.art import ArtOverride
    from app.models.collection import Collection, CollectionItem
    from app.models.metadata_lock import MetadataLock
    from app.services.art import SYSTEM_USER_ID

    db = db_session
    db.add(User(id=SYSTEM_USER_ID, username="system", display_name="S", password_hash="!", role="admin", is_active=False))
    s = Series(title="Survivor", sonarr_id=5)
    l = Series(title="Loser", overview="Admin text", tmdb_id=77)
    db.add_all([s, l])
    db.flush()
    s_season = Season(series_id=s.id, season_number=1)
    l_s1, l_s2 = Season(series_id=l.id, season_number=1), Season(series_id=l.id, season_number=2)
    db.add_all([s_season, l_s1, l_s2])
    db.flush()
    db.add(ArtOverride(entity_kind="season", entity_id=s_season.id, role="poster", local_path="s.jpg",
                       source_kind="sonarr", set_by=SYSTEM_USER_ID))
    db.add(ArtOverride(entity_kind="season", entity_id=l_s1.id, role="poster", local_path="l.jpg",
                       source_kind="local", set_by=SYSTEM_USER_ID))
    db.add(MetadataLock(id=uuid.uuid4(), entity_kind="series", entity_id=l.id, field_name="overview"))
    col = Collection(name="c")
    db.add(col)
    db.flush()
    db.add(CollectionItem(collection_id=col.id, entity_kind="series", entity_id=l.id))
    db.flush()

    summary = fold.fold_series(db, s, l)
    db.flush()

    assert db.get(Series, l.id) is None
    s = db.get(Series, s.id)
    assert (s.sonarr_id, s.tmdb_id, s.overview) == (5, 77, "Admin text")
    assert {x.season_number for x in db.scalars(select(Season).where(Season.series_id == s.id)).all()} == {1, 2}
    art = db.scalar(select(ArtOverride).where(ArtOverride.entity_id == s_season.id))
    assert (art.source_kind, art.local_path) == ("local", "l.jpg")  # the folder image beat the *arr one
    assert db.scalar(select(MetadataLock).where(MetadataLock.entity_id == s.id)).field_name == "overview"
    assert db.scalar(select(CollectionItem.entity_id).where(CollectionItem.collection_id == col.id)) == s.id
    assert summary["seasons_moved"] == 1 and summary["seasons_merged"] == 1 and summary["collections_moved"] == 1
