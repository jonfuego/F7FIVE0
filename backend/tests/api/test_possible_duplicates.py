"""Library Health reports weak matches without changing the catalog."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.api.deps import current_user, require_admin
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, ArtistMerge, Track
from app.models.tv import Episode, Series
from app.models.user import User
from app.services import artist_merge, fold, movie_versions, sync


URL = "/api/admin/library/health/possible-duplicates"


def _file(db, kind, ref_id):
    row = MediaFile(kind=kind, ref_id=ref_id, path=f"/synthetic/{kind.value}/{ref_id}",
                    scan_state=ScanState.ready)
    db.add(row)
    return row


def _page(client, **params):
    response = client.get(URL, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(("left_ids", "right_ids", "fileless"), [
    ({"tmdb_id": 100}, {"tmdb_id": 200}, False),
    ({"radarr_id": 100}, {"radarr_id": 200}, False),
    ({"radarr_id": 100}, {}, True),
])
def test_distinct_same_title_movies_are_listed_not_folded(client, db_session, left_ids, right_ids, fileless):
    db = db_session
    left = Movie(title="The Heat", year=1995, **left_ids)
    right = Movie(title="  HEAT  ", year=1995, **right_ids)
    other_year = Movie(title="Heat", year=2013)
    db.add_all([left, right, other_year])
    db.flush()
    for movie in [right, other_year] if fileless else [left, right, other_year]:
        _file(db, MediaKind.movie, movie.id)
    db.commit()
    assert movie_versions.merge_twins(db) == 0
    result = sync._upsert_movie(db, {
        "title": "The Heat", "year": 1995, "id": left.radarr_id or 100,
        "tmdbId": left.tmdb_id,
    }, sync.SyncStats())
    db.commit()
    assert result.id == left.id
    before = db.execute(select(Movie.id, Movie.title, Movie.radarr_id, Movie.tmdb_id).order_by(Movie.id)).all()
    owners = db.execute(select(MediaFile.id, MediaFile.ref_id).order_by(MediaFile.id)).all()
    first, second = _page(client, limit=1), _page(client, limit=1, offset=1)
    assert first["total"] == second["total"] == 2
    items = first["items"] + second["items"]
    assert {row["id"] for row in items} == {str(left.id), str(right.id)}
    assert {(row["kind"], row["reason"], row["year"]) for row in items} == {("movie", "title_only", 1995)}
    assert _page(client, offset=2) == {"total": 2, "items": []}
    assert client.get(URL, params={"limit": 101}).status_code == 422
    assert client.get(URL, params={"offset": -1}).status_code == 422
    assert client.get("/api/admin/library/health").json()["possible_duplicates"] == 2
    assert db.execute(select(Movie.id, Movie.title, Movie.radarr_id, Movie.tmdb_id).order_by(Movie.id)).all() == before
    assert db.execute(select(MediaFile.id, MediaFile.ref_id).order_by(MediaFile.id)).all() == owners


def test_title_candidates_use_series_and_music_file_ownership(client, db_session):
    db = db_session
    shows = [Series(title=" The Show", tvdb_id=1), Series(title="Show", tvdb_id=2), Series(title="Show", tvdb_id=3)]
    artists = [Artist(name="A Band", mbid="band-a"), Artist(name="Band", mbid="band-b")]
    db.add_all(shows + artists)
    db.flush()
    albums = [Album(artist_id=artist.id, title="Debut") for artist in artists]
    albums += [Album(artist_id=artists[0].id, title="The Debut", mbid="another-debut")]
    episodes = [Episode(series_id=show.id, season_number=1, episode_number=1) for show in shows[:2]]
    db.add_all(albums + episodes)
    db.flush()
    tracks = [Track(album_id=album.id, title="Intro", track_number=1) for album in albums]
    db.add_all(tracks)
    db.flush()
    for episode in episodes:
        _file(db, MediaKind.episode, episode.id)
    for track in tracks:
        _file(db, MediaKind.track, track.id)
    db.commit()

    page = _page(client)
    assert page["total"] == 6
    assert {row["id"] for row in page["items"]} == {str(row.id) for row in shows[:2] + artists + [albums[0], albums[2]]}
    assert all(row["reason"] == "title_only" for row in page["items"])


def test_album_collisions_are_reported_while_manual_merge_can_be_undone(client, db_session):
    db = db_session
    target, interim, source = Artist(name="Target"), Artist(name="Interim"), Artist(name="Source")
    db.add_all([target, interim, source])
    db.flush()
    kept = Album(artist_id=target.id, title="Live")
    moved = Album(artist_id=source.id, title=" LIVE ")
    unrelated = Album(artist_id=source.id, title="Studio")
    db.add_all([kept, moved, unrelated])
    db.flush()
    track = Track(album_id=moved.id, title="Intro", track_number=1)
    db.add(track)
    db.flush()
    record = artist_merge.merge(db, source, interim)
    db.commit()
    result = fold.fold_artist(db, target, interim)
    db.commit()
    assert result["album_fold_blocked"] == 1
    assert db.get(Album, moved.id).artist_id == target.id

    page = _page(client)
    assert page["total"] == 2
    assert {row["id"] for row in page["items"]} == {str(kept.id), str(moved.id)}
    assert {(row["kind"], row["reason"], row["artist"]) for row in page["items"]} == {("album", "active_undo", "Target")}
    db.refresh(record)
    assert record.undone_at is None
    assert record.target_artist_id == target.id
    assert set(record.moved_album_ids) == {str(moved.id), str(unrelated.id)}

    # Details reconciliation must leave the blocked pair alone too.
    stats = sync.SyncStats()
    kept_track = Track(album_id=kept.id, title="Intro", track_number=1)
    db.add(kept_track)
    db.flush()
    files = [_file(db, MediaKind.track, row.id) for row in [kept_track, track]]
    db.commit()
    assert sync._upsert_album(db, target, {"title": "Live"}, stats, paths=[row.path for row in files]) is None
    assert stats.album_fold_blocked == 1
    assert stats.fold_failed == 0

    # A historical record naming the same albums does not qualify.
    db.add(ArtistMerge(target_artist_id=target.id, source_name="Historical",
                       moved_album_ids=[str(kept.id)], undone_at=datetime.now(timezone.utc)))
    restored = artist_merge.undo(db, record)
    db.commit()
    assert db.get(Album, moved.id).artist_id == restored.id
    assert db.get(Album, unrelated.id).artist_id == restored.id
    assert db.get(Track, track.id).album_id == moved.id
    assert _page(client) == {"total": 0, "items": []}


def test_album_title_matches_do_not_fold_when_details_identify_only_one_album(client, db_session):
    db = db_session
    artist = Artist(name="Band")
    db.add(artist)
    db.flush()
    identified = Album(artist_id=artist.id, title="Live", mbid="release-1")
    other = Album(artist_id=artist.id, title="The Live")
    db.add_all([identified, other])
    db.flush()
    tracks = [Track(album_id=album.id, title="Intro", track_number=1) for album in [identified, other]]
    db.add_all(tracks)
    db.flush()
    files = [_file(db, MediaKind.track, track.id) for track in tracks]
    db.commit()

    stats = sync.SyncStats()
    result = sync._upsert_album(db, artist, {"title": "Live", "foreignAlbumId": "release-1"}, stats)
    db.commit()
    assert result is not None and result.id == identified.id
    assert stats.folded == 0
    assert {row["id"] for row in _page(client)["items"]} == {str(identified.id), str(other.id)}
    assert [db.get(MediaFile, file.id).ref_id for file in files] == [track.id for track in tracks]


def test_blocked_path_match_is_listed_even_when_albums_have_different_titles(client, db_session):
    db = db_session
    target, source, other = Artist(name="Target"), Artist(name="Source"), Artist(name="Other")
    db.add_all([target, source, other])
    db.flush()
    moved = Album(artist_id=source.id, title="Live")
    separate = Album(artist_id=other.id, title="Concert")
    db.add_all([moved, separate])
    db.flush()
    tracks = [Track(album_id=a.id, title="Intro", track_number=1) for a in [moved, separate]]
    db.add_all(tracks)
    db.flush()
    files = [_file(db, MediaKind.track, track.id) for track in tracks]
    record = artist_merge.merge(db, source, target)
    db.commit()

    stats = sync.SyncStats()
    assert sync._upsert_album(db, target, {"title": "Live"}, stats, paths=[f.path for f in files]) is None
    assert stats.album_fold_blocked == 1
    db.commit()
    assert {(row["id"], row["reason"]) for row in _page(client)["items"]} == {
        (str(moved.id), "active_undo"), (str(separate.id), "active_undo"),
    }
    artist_merge.undo(db, record)
    db.commit()
    assert _page(client) == {"total": 0, "items": []}


def test_list_is_admin_only(client):
    del client.app.dependency_overrides[require_admin]
    client.app.dependency_overrides[current_user] = lambda: User(role="member")
    assert client.get(URL).status_code == 403


def test_default_page_is_bounded_with_stable_disjoint_pages(client, db_session):
    db = db_session
    movies = [Movie(title="Example", year=2000) for _ in range(102)]
    db.add_all(movies)
    db.flush()
    for movie in movies:
        _file(db, MediaKind.movie, movie.id)
    db.commit()

    first = _page(client)
    assert first["total"] == 102 and len(first["items"]) == 50
    assert first == _page(client)
    max_page, last = _page(client, limit=100), _page(client, limit=100, offset=100)
    assert max_page["total"] == last["total"] == 102
    assert len(max_page["items"]) == 100 and len(last["items"]) == 2
    assert len({row["id"] for row in max_page["items"] + last["items"]}) == 102


def test_report_normalizes_punctuation_year_annotations_and_edition_tags(client, db_session):
    db = db_session
    annotated = Movie(title="The Heat! (1995) [Deluxe Edition]", year=1995, tmdb_id=1)
    plain = Movie(title="Heat", year=1995, tmdb_id=2)
    db.add_all([annotated, plain])
    db.flush()
    for movie in (annotated, plain):
        _file(db, MediaKind.movie, movie.id)
    db.commit()

    assert {row["id"] for row in _page(client)["items"]} == {str(annotated.id), str(plain.id)}


def test_historical_undo_record_does_not_block_a_fold(client, db_session):
    db = db_session
    artist = Artist(name="Target")
    db.add(artist)
    db.flush()
    kept, other = [Album(artist_id=artist.id, title="Live") for _ in range(2)]
    db.add_all([kept, other])
    db.flush()
    record = ArtistMerge(target_artist_id=artist.id, source_name="History",
                         moved_album_ids=[str(kept.id)], undone_at=datetime.now(timezone.utc))
    db.add(record)
    db.commit()

    assert _page(client) == {"total": 0, "items": []}
    fold.fold_album(db, kept, other)
    db.commit()
    assert db.get(Album, other.id) is None
    assert db.get(ArtistMerge, record.id).moved_album_ids == [str(kept.id)]


def test_legacy_movie_guard_negative_control(db_session, monkeypatch):
    db = db_session
    movies = [Movie(title="Heat", year=1995, tmdb_id=i) for i in (1, 2)]
    db.add_all(movies)
    db.flush()
    for movie in movies:
        _file(db, MediaKind.movie, movie.id)
    db.commit()

    assert movie_versions.merge_twins(db) == 0
    monkeypatch.setattr(movie_versions, "_is_twin", lambda _a, _b: True)
    assert movie_versions.merge_twins(db) == 1