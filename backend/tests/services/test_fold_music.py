"""Track, album and artist folds (spec v2 3.2, 4.3) and the foreign-key guard."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.db import Base
from app.models.art import ArtOverride
from app.models.audio_analysis import ANALYSIS_VERSION, TrackAudioAnalysis, TrackSimilarity
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.metadata_lock import MetadataLock
from app.models.music import (
    Album, Artist, ArtistAlias, ArtistMerge, MusicVideoRelease, Track,
)
from app.models.playback import PlaybackQueue, WatchHistory
from app.models.track_play import TrackPlay
from app.models.user import User
from app.services import app_settings, fold
from app.services.art import SYSTEM_USER_ID


def _user(db, name="u"):
    u = User(username=f"{name}{uuid.uuid4().hex[:5]}", display_name=name, password_hash="x", role="member", is_active=True)
    db.add(u)
    db.flush()
    return u


def _album(db, artist_name="A", title="Alb", **kw):
    ar = Artist(name=artist_name)
    db.add(ar)
    db.flush()
    al = Album(artist_id=ar.id, title=title, **kw)
    db.add(al)
    db.flush()
    return ar, al


def _track(db, album, n, title="T", disc=1, mbid=None, file=True):
    t = Track(album_id=album.id, title=title, track_number=n, disc_number=disc, mbid=mbid)
    db.add(t)
    db.flush()
    f = None
    if file:
        f = MediaFile(kind=MediaKind.track, ref_id=t.id, path=f"\\\\nas\\m\\{uuid.uuid4().hex}.flac", scan_state=ScanState.ready)
        db.add(f)
        db.flush()
    return t, f


def _play(db, user, track, ms=1000, done=True):
    db.add(TrackPlay(user_id=user.id, track_id=track.id, played_at=datetime.now(timezone.utc), ms_played=ms, completed=done))
    db.flush()


def _plays(db, user):
    rows = db.scalars(select(TrackPlay).where(TrackPlay.user_id == user.id)).all()
    return len(rows), sum(1 for r in rows if r.completed), sum(r.ms_played for r in rows)


def test_track_fold_keeps_plays_analysis_similarity_queue_and_files(db_session):
    db = db_session
    u1, u2 = _user(db, "a"), _user(db, "b")
    _, alb = _album(db)
    S, sf = _track(db, alb, 1, "S")
    L, lf = _track(db, alb, 2, "L")
    other1, _ = _track(db, alb, 3, "O1", file=False)
    other2, _ = _track(db, alb, 4, "O2", file=False)
    for u, ms in ((u1, 100), (u2, 200)):
        _play(db, u, S, ms)
        _play(db, u, L, ms * 3, done=False)
    before = {u.id: _plays(db, u) for u in (u1, u2)}
    now = datetime.now(timezone.utc)
    db.add(TrackAudioAnalysis(track_id=S.id, media_file_id=sf.id, integrated_lufs=-10.0,
                              analyzed_at=now, analysis_version=ANALYSIS_VERSION))
    db.add(TrackAudioAnalysis(track_id=L.id, media_file_id=lf.id, integrated_lufs=-20.0,
                              analyzed_at=now, analysis_version=ANALYSIS_VERSION))
    # edges: S->L would become a self edge; L->O1 and S->O1 would duplicate; O2->L moves; L->O2 moves too
    for a, b in ((S, L), (L, other1), (S, other1), (other2, L), (L, other2)):
        db.add(TrackSimilarity(track_id=a.id, similar_track_id=b.id, score=0.5))
    db.add(PlaybackQueue(user_id=u1.id, items=[{"media_file_id": str(lf.id), "title": "L", "track_id": str(L.id)}]))
    h = WatchHistory(user_id=u1.id, media_file_id=lf.id, started_at=now, ref_kind="track", ref_id=L.id)
    db.add(h)
    db.flush()
    lfid, sid, hid, lid = lf.id, S.id, h.id, L.id

    out = fold.fold_track(db, S, L)

    assert db.get(Track, lid) is None
    # per user: play count, completed count and ms sum on the survivor equal the sum before (nothing NULLed)
    for u in (u1, u2):
        rows = db.scalars(select(TrackPlay).where(TrackPlay.user_id == u.id)).all()
        assert all(r.track_id == sid for r in rows)
        assert (len(rows), sum(r.ms_played for r in rows)) == (2, before[u.id][2])
    assert db.scalar(select(func.count()).select_from(TrackPlay).where(TrackPlay.track_id.is_(None))) == 0
    an = db.scalars(select(TrackAudioAnalysis)).all()
    assert len(an) == 1 and an[0].track_id == sid and an[0].integrated_lufs == -10.0
    edges = {(e.track_id, e.similar_track_id) for e in db.scalars(select(TrackSimilarity)).all()}
    assert edges == {(sid, other1.id), (other2.id, sid), (sid, other2.id)}
    assert (out["edges_moved"], out["edges_dropped"]) == (2, 2)
    assert db.get(MediaFile, lfid).ref_id == sid
    assert db.get(WatchHistory, hid).ref_id == sid
    q = db.get(PlaybackQueue, u1.id)
    assert q.items[0]["track_id"] == str(sid) and out["queues_rewritten"] == 1
    j = app_settings.get(db, fold.JOURNAL_KEY)["entries"][-1]
    assert j["kind"] == "track" and j["analysis"]["kept_row_id"] == str(an[0].id) and j["plays_moved"] == 2


@pytest.mark.parametrize("s_case,l_case,pick,requeued", [
    ("missing", "valid", "l", False),
    ("valid", "missing", "s", False),
    ("valid", "newer", "l", False),
    ("newer", "valid", "s", False),
    ("valid", "valid", "s", False),
    ("old_version", "valid", "l", False),
    ("valid", "new_version", "s", False),
    ("unstamped", "valid", "l", False),
    ("foreign", "valid", "l", False),
    ("wrong_kind", "valid", "l", False),
    ("null_file", "valid", "l", False),
    ("old_version", "unstamped", "s", True),
    ("missing", "missing", "s", True),
    (None, "valid", "l", False),
    (None, "foreign", "l", True),
    ("missing", None, "s", True),
    (None, None, None, False),
])
def test_track_fold_analysis_validity(db_session, s_case, l_case, pick, requeued):
    db = db_session
    _, album = _album(db)
    survivor, sf = _track(db, album, 1)
    loser, lf = _track(db, album, 2)
    _, stranger_file = _track(db, album, 3)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = {}
    for key, track, own_file, case, lufs in (
        ("s", survivor, sf, s_case, -10), ("l", loser, lf, l_case, -20),
    ):
        if case is None:
            continue
        if case == "missing":
            own_file.scan_state = ScanState.missing
        if case == "wrong_kind":
            own_file.kind = MediaKind.movie
        file_id = stranger_file.id if case == "foreign" else own_file.id
        version_shift = {"old_version": -1, "new_version": 1}.get(case, 0)
        stamp = None if case == "unstamped" else now + timedelta(days=case == "newer")
        row = TrackAudioAnalysis(
            track_id=track.id, media_file_id=None if case == "null_file" else file_id,
            analysis_version=ANALYSIS_VERSION + version_shift, analyzed_at=stamp, integrated_lufs=lufs,
        )
        db.add(row)
        db.flush()
        rows[key] = (row.id, row.media_file_id, row.integrated_lufs)
    ready_ids = [f.id for f in (sf, lf) if f.kind == MediaKind.track and f.scan_state == ScanState.ready]
    sid = survivor.id

    fold.fold_track(db, survivor, loser)

    remaining = db.scalars(select(TrackAudioAnalysis)).all()
    if pick is None:
        assert remaining == []
        return
    row, = remaining
    expected_id, expected_file, expected_lufs = rows[pick]
    assert row.track_id == sid and row.id == expected_id and row.integrated_lufs == expected_lufs
    assert (row.analyzed_at is None) == requeued
    assert row.media_file_id == (min(ready_ids, default=None) if requeued else expected_file)
    entry = app_settings.get(db, fold.JOURNAL_KEY)["entries"][-1]["analysis"]
    assert entry["kept_row_id"] == str(expected_id)
    assert entry["invalidated"] == requeued and entry["reason"]


def test_a_failed_track_fold_rolls_back_the_plays(db_session, monkeypatch):
    db = db_session
    u = _user(db)
    _, alb = _album(db)
    S, _ = _track(db, alb, 1)
    L, _ = _track(db, alb, 2)
    _play(db, u, L)
    db.commit()

    def boom(*a, **k):
        raise RuntimeError("injected")
    monkeypatch.setattr(fold, "journal", boom)
    with pytest.raises(RuntimeError):
        with db.begin_nested():
            fold.fold_track(db, S, L)
    db.expire_all()
    assert db.get(Track, L.id) is not None
    assert db.scalar(select(TrackPlay.track_id)) == L.id


def test_album_fold_merges_colliding_tracks_and_moves_the_rest_with_art_and_locks(db_session):
    db = db_session
    db.add(User(id=SYSTEM_USER_ID, username="system", display_name="S", password_hash="!", role="admin", is_active=False))
    ar, S = _album(db, title="Rio")
    L = Album(artist_id=ar.id, title="Rio", mbid="mb-1", label="EMI")
    db.add(L)
    db.flush()
    st1, _ = _track(db, S, 1, "One")
    lt1, lf1 = _track(db, L, 1, "One", mbid="t-1")
    lt2, lf2 = _track(db, L, 2, "Two")
    db.add(ArtOverride(entity_kind="album", entity_id=S.id, role="cover", local_path="s.jpg", source_kind="lidarr", set_by=SYSTEM_USER_ID))
    db.add(ArtOverride(entity_kind="album", entity_id=L.id, role="cover", local_path="l.jpg", source_kind="local", set_by=SYSTEM_USER_ID))
    L.title = "Rio (Remaster)"
    db.add(MetadataLock(id=uuid.uuid4(), entity_kind="album", entity_id=L.id, field_name="title"))
    db.flush()

    out = fold.fold_album(db, S, L)

    assert db.get(Album, L.id) is None
    s = db.get(Album, S.id)
    assert s.mbid == "mb-1" and s.label == "EMI" and s.title == "Rio (Remaster)"   # the lock carried its value
    tracks = db.scalars(select(Track).where(Track.album_id == S.id).order_by(Track.track_number)).all()
    assert [t.title for t in tracks] == ["One", "Two"] and tracks[0].mbid == "t-1"
    assert db.get(MediaFile, lf1.id).ref_id == tracks[0].id and db.get(MediaFile, lf2.id).ref_id == tracks[1].id
    assert (out["tracks_moved"], out["tracks_merged"]) == (1, 1)
    assert db.scalar(select(ArtOverride.local_path).where(ArtOverride.entity_id == S.id)) == "l.jpg"


def test_two_same_name_artists_fold_with_no_alias_and_no_unique_key_failure(db_session):
    db = db_session
    S = Artist(name="Duran Duran", lidarr_id=3)
    L = Artist(name="duran  duran", mbid="mb-dd")
    db.add_all([S, L])
    db.flush()
    sal = Album(artist_id=S.id, title="Rio")
    lal_same = Album(artist_id=L.id, title="RIO")
    lal_new = Album(artist_id=L.id, title="Seven")
    db.add_all([sal, lal_same, lal_new])
    db.flush()
    _track(db, sal, 1)
    _track(db, lal_same, 1)
    _track(db, lal_new, 1)

    out = fold.fold_artist(db, S, L)

    assert db.get(Artist, L.id) is None
    s = db.get(Artist, S.id)
    assert (s.lidarr_id, s.mbid) == (3, "mb-dd")
    assert sorted(a.title for a in db.scalars(select(Album).where(Album.artist_id == S.id)).all()) == ["Rio", "Seven"]
    assert db.scalar(select(func.count()).select_from(Track)) == 2
    assert out["alias_made"] is False and db.scalar(select(func.count()).select_from(ArtistAlias)) == 0
    assert (out["albums_moved"], out["albums_merged"]) == (1, 1)


def test_a_differently_named_artist_leaves_an_alias_and_repoints_the_old_ones(db_session):
    db = db_session
    S = Artist(name="2Pac")
    L = Artist(name="2Pac Featuring KC And Jojo", mbid="mb-x")
    third = Artist(name="Third")
    db.add_all([S, L, third])
    db.flush()
    db.add(ArtistAlias(target_artist_id=L.id, name_key="makaveli", source_name="Makaveli"))
    db.add(ArtistMerge(target_artist_id=L.id, source_name="Tupac", source_snapshot={}, moved_album_ids=[]))
    db.add(Album(artist_id=L.id, title="All Eyez"))
    db.flush()

    out = fold.fold_artist(db, S, L)

    aliases = {a.name_key: a.target_artist_id for a in db.scalars(select(ArtistAlias)).all()}
    assert aliases == {"makaveli": S.id, "2pac featuring kc and jojo": S.id}
    assert db.scalar(select(ArtistMerge.target_artist_id)) == S.id
    assert out["alias_made"] is True and (out["aliases_repointed"], out["merge_records_repointed"]) == (1, 1)
    # the album the loser had keeps who was on it
    assert db.scalar(select(Album.credited_as)) == "2Pac Featuring KC And Jojo"
    # the loser's MBID went to the survivor, so the alias needs no mbid of its own
    assert db.get(Artist, S.id).mbid == "mb-x"


def test_a_music_video_folder_clash_refuses_the_artist_fold(db_session):
    db = db_session
    S, L = Artist(name="A"), Artist(name="B")
    db.add_all([S, L])
    db.flush()
    db.add(MusicVideoRelease(artist_id=S.id, title="x", source_subpath="Videos\\Live"))
    db.add(MusicVideoRelease(artist_id=L.id, title="y", source_subpath="Videos\\Live"))
    db.commit()
    with pytest.raises(fold.FoldError):
        with db.begin_nested():
            fold.fold_artist(db, S, L)
    db.expire_all()
    assert db.get(Artist, L.id) is not None
    assert {r.artist_id for r in db.scalars(select(MusicVideoRelease)).all()} == {S.id, L.id}


def test_every_foreign_key_to_a_folded_table_is_handled_by_a_fold():
    """A new foreign key to tracks, albums, artists, series, seasons, episodes or movies must be added to
    FOLD_HANDLED_FKS (and handled) or this test names it."""
    found: dict[str, set[str]] = {k: set() for k in fold.FOLD_HANDLED_FKS}
    for table in Base.metadata.tables.values():
        for col in table.columns:
            for fk in col.foreign_keys:
                target = f"{fk.column.table.name}.{fk.column.name}"
                if target in found:
                    found[target].add(f"{table.name}.{col.name}")
    assert found == fold.FOLD_HANDLED_FKS
