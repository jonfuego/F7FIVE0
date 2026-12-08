"""fold.fold_art / fold_locked / journal for every kind (spec v2 4.1, 4.2 a-i)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.art import ArtOverride
from app.models.metadata_lock import MetadataLock
from app.models.tv import Series
from app.models.user import User
from app.services import app_settings, fold
from app.services.art import SYSTEM_USER_ID

KINDS = [("movie", "poster"), ("series", "backdrop"), ("season", "poster"), ("artist", "thumb"), ("album", "cover")]


def _users(db):
    db.add(User(id=SYSTEM_USER_ID, username="system", display_name="System",
                password_hash="!", role="admin", is_active=False))
    admin = User(username="adm", display_name="Adm", password_hash="x", role="admin", is_active=True)
    db.add(admin)
    db.flush()
    return admin


def _art(db, kind, eid, role, source, path, by):
    db.add(ArtOverride(entity_kind=kind, entity_id=eid, role=role, local_path=path, source_kind=source, set_by=by))
    db.flush()


def _get(db, kind, eid, role):
    return db.scalar(select(ArtOverride).where(
        ArtOverride.entity_kind == kind, ArtOverride.entity_id == eid, ArtOverride.role == role))


@pytest.mark.parametrize("kind,role", KINDS)
def test_precedence_for_every_kind(db_session, kind, role):
    db = db_session
    adm = _users(db)
    cases = [  # (survivor art, loser art, winner path)
        (("radarr", SYSTEM_USER_ID), ("local", SYSTEM_USER_ID), "L"),     # (a)
        (("local", SYSTEM_USER_ID), ("sonarr", SYSTEM_USER_ID), "S"),     # (b)
        (("local", SYSTEM_USER_ID), ("upload", adm.id), "L"),             # (c) admin on the loser
        (("upload", adm.id), ("local", SYSTEM_USER_ID), "S"),             # (d) admin on the survivor
        (("upload", adm.id), ("url", adm.id), "S"),                       # (e) both admin: the survivor's
        (("tmdb", SYSTEM_USER_ID), ("lidarr", SYSTEM_USER_ID), "S"),      # tmdb over *arr
        (("artist_auto", SYSTEM_USER_ID), ("radarr", SYSTEM_USER_ID), "L"),  # *arr over automatic
    ]
    for (s_src, s_by), (l_src, l_by), winner in cases:
        s, l = uuid.uuid4(), uuid.uuid4()
        _art(db, kind, s, role, s_src, f"{kind}/{s}/a.jpg", s_by)
        _art(db, kind, l, role, l_src, f"{kind}/{l}/a.jpg", l_by)
        notes = fold.fold_art(db, kind, s, l)
        row = _get(db, kind, s, role)
        assert row.local_path == (f"{kind}/{l}/a.jpg" if winner == "L" else f"{kind}/{s}/a.jpg"), (s_src, l_src)
        assert _get(db, kind, l, role) is None
        assert len(notes) == 1
        if winner == "L":  # source, set_by kept as they were: an admin pick stays an admin pick
            assert (row.source_kind, row.set_by) == (l_src, l_by)


def test_dropped_art_files_stay_on_disk(db_session, tmp_path):
    db = db_session
    _users(db)
    s, l = uuid.uuid4(), uuid.uuid4()
    fs, fl = tmp_path / "s.jpg", tmp_path / "l.jpg"
    fs.write_bytes(b"s"); fl.write_bytes(b"l")
    _art(db, "movie", s, "poster", "radarr", str(fs), SYSTEM_USER_ID)
    _art(db, "movie", l, "poster", "local", str(fl), SYSTEM_USER_ID)
    notes = fold.fold_art(db, "movie", s, l)
    assert fs.exists() and fl.exists()
    assert notes[0]["survivor_path"] == str(fs)    # the journal says where the dropped file is


def test_a_rank_table_change_changes_the_result(db_session, monkeypatch):
    """The rank lives in one constant (decision 1 can flip it)."""
    db = db_session
    _users(db)
    monkeypatch.setitem(fold.ART_FOLD_RANK, "radarr", 4.5)
    s, l = uuid.uuid4(), uuid.uuid4()
    _art(db, "movie", s, "poster", "local", "s.jpg", SYSTEM_USER_ID)
    _art(db, "movie", l, "poster", "radarr", "l.jpg", SYSTEM_USER_ID)
    fold.fold_art(db, "movie", s, l)
    assert _get(db, "movie", s, "poster").local_path == "l.jpg"


def test_fold_locked_copies_the_value_with_the_lock_and_journals_a_double_lock(db_session):
    db = db_session
    _users(db)
    s, l = Series(title="S"), Series(title="L")
    db.add_all([s, l])
    db.flush()
    s.overview = "keep me"; l.overview = "loser overview"; l.title = "Locked Title"
    for field in ("overview", "title"):
        db.add(MetadataLock(id=uuid.uuid4(), entity_kind="series", entity_id=l.id, field_name=field))
    db.add(MetadataLock(id=uuid.uuid4(), entity_kind="series", entity_id=s.id, field_name="overview"))
    db.flush()
    notes = fold.fold_locked(db, "series", s, l)
    assert s.title == "Locked Title" and s.overview == "keep me"
    assert {n["field"]: n["decision"] for n in notes} == {
        "title": "copied_with_lock", "overview": "both_locked_survivor_kept"}
    assert {x.field_name for x in db.scalars(select(MetadataLock).where(MetadataLock.entity_id == s.id)).all()} == {"overview", "title"}
    assert db.scalars(select(MetadataLock).where(MetadataLock.entity_id == l.id)).all() == []


def test_journal_keeps_only_the_newest_500(db_session):
    db = db_session
    for i in range(503):
        fold.journal(db, "movie", f"s{i}", f"l{i}", n=i)
    entries = app_settings.get(db, fold.JOURNAL_KEY)["entries"]
    assert len(entries) == 500 and entries[0]["n"] == 3 and entries[-1]["n"] == 502


def test_the_lockable_field_list_equals_the_metadata_editors():
    """A field added to the editor must be added here, or its lock would travel without its value."""
    from app.api import admin_metadata_editor as ed
    for kind, fields in fold.LOCKABLE_FIELDS.items():
        assert fields == ed._LOCKABLE_FIELDS[kind], kind
