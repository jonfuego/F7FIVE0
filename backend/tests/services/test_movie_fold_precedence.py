"""The movie fold keeps the higher-ranked art and a locked value (spec v2 4.1, 4.2; tests (a), (c), (h), (i)).

On 2ef3554 `movie_versions._fold` deleted the loser's art whenever the survivor had that role (a folder
image lost to a TMDB or *arr one) and moved a lock without its value.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.art import ArtOverride
from app.models.metadata_lock import MetadataLock
from app.models.movie import Movie
from app.models.user import User
from app.services import movie_versions as mv
from app.services.art import SYSTEM_USER_ID


def _users(db):
    db.add(User(id=SYSTEM_USER_ID, username="system", display_name="System",
                password_hash="!", role="admin", is_active=False))
    admin = User(username="adm", display_name="Adm", password_hash="x", role="admin", is_active=True)
    db.add(admin)
    db.flush()
    return admin


def _art(db, movie, role, kind, path, *, by):
    db.add(ArtOverride(entity_kind="movie", entity_id=movie.id, role=role, local_path=path,
                       source_kind=kind, set_by=by))
    db.flush()


def _rows(db, movie):
    return {a.role: (a.source_kind, a.local_path) for a in db.scalars(
        select(ArtOverride).where(ArtOverride.entity_kind == "movie", ArtOverride.entity_id == movie.id)).all()}


def _two(db, **kw):
    a = Movie(title="Survivor", year=1995, **kw.get("a", {}))
    b = Movie(title="Loser", year=1995, **kw.get("b", {}))
    db.add_all([a, b])
    db.flush()
    return a, b


def test_a_folder_image_on_the_loser_beats_arr_art_on_the_survivor(db_session):
    db = db_session
    adm = _users(db)
    s, l = _two(db)
    _art(db, s, "poster", "radarr", "movie/s/poster.jpg", by=SYSTEM_USER_ID)
    _art(db, l, "poster", "local", "movie/l/poster.jpg", by=SYSTEM_USER_ID)
    mv._fold(db, s, l)
    assert _rows(db, s) == {"poster": ("local", "movie/l/poster.jpg")}


def test_arr_art_on_the_loser_does_not_replace_a_folder_image_on_the_survivor(db_session):
    db = db_session
    _users(db)
    s, l = _two(db)
    _art(db, s, "poster", "local", "movie/s/poster.jpg", by=SYSTEM_USER_ID)
    _art(db, l, "poster", "radarr", "movie/l/poster.jpg", by=SYSTEM_USER_ID)
    mv._fold(db, s, l)
    assert _rows(db, s) == {"poster": ("local", "movie/s/poster.jpg")}


def test_an_admin_pick_on_the_loser_beats_a_folder_image_on_the_survivor(db_session):
    db = db_session
    adm = _users(db)
    s, l = _two(db)
    _art(db, s, "poster", "local", "movie/s/poster.jpg", by=SYSTEM_USER_ID)
    _art(db, l, "poster", "upload", "movie/l/poster.jpg", by=adm.id)
    mv._fold(db, s, l)
    row = db.scalar(select(ArtOverride).where(ArtOverride.entity_id == s.id))
    assert (row.source_kind, row.local_path, row.set_by) == ("upload", "movie/l/poster.jpg", adm.id)


def test_a_role_only_the_loser_has_moves_over(db_session):
    db = db_session
    _users(db)
    s, l = _two(db)
    _art(db, s, "poster", "local", "movie/s/poster.jpg", by=SYSTEM_USER_ID)
    _art(db, l, "backdrop", "radarr", "movie/l/backdrop.jpg", by=SYSTEM_USER_ID)
    mv._fold(db, s, l)
    assert _rows(db, s) == {"poster": ("local", "movie/s/poster.jpg"), "backdrop": ("radarr", "movie/l/backdrop.jpg")}


def test_a_tie_keeps_the_survivors_row(db_session):
    db = db_session
    _users(db)
    s, l = _two(db)
    _art(db, s, "poster", "radarr", "movie/s/poster.jpg", by=SYSTEM_USER_ID)
    _art(db, l, "poster", "radarr", "movie/l/poster.jpg", by=SYSTEM_USER_ID)
    mv._fold(db, s, l)
    assert _rows(db, s) == {"poster": ("radarr", "movie/s/poster.jpg")}


def test_a_field_locked_on_the_loser_only_keeps_its_value_on_the_survivor(db_session):
    db = db_session
    _users(db)
    s, l = _two(db)
    l.overview = "The admin's text"
    db.add(MetadataLock(id=uuid.uuid4(), entity_kind="movie", entity_id=l.id, field_name="overview"))
    db.flush()
    mv._fold(db, s, l)
    db.refresh(s)
    assert s.overview == "The admin's text"
    assert {x.field_name for x in db.scalars(select(MetadataLock).where(MetadataLock.entity_id == s.id)).all()} == {"overview"}


def test_a_field_locked_on_both_keeps_the_survivors_value(db_session):
    db = db_session
    _users(db)
    s, l = _two(db)
    s.overview = "Survivor text"
    l.overview = "Loser text"
    for m in (s, l):
        db.add(MetadataLock(id=uuid.uuid4(), entity_kind="movie", entity_id=m.id, field_name="overview"))
    db.flush()
    mv._fold(db, s, l)
    db.refresh(s)
    assert s.overview == "Survivor text"
