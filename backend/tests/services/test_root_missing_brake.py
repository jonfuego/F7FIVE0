"""Per-root migration brake: synthetic files only, no dev cluster or media."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.app_setting import AppSetting
from app.models.library import Library, LibraryFolder, LibraryKind
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.user import User
from app.services import library_folders, root_missing_brake, scan_library
from tests.test_library_scan import authed  # noqa: F401


_HEALTH_ROOTS = "/api/admin/library/health/protected-roots"


def _acceptance_entries(db):
    return [row.value for row in db.scalars(select(AppSetting).where(
        AppSetting.key.startswith("folder_base_accept_journal:", autoescape=True)
    ))]


def _root(db, path: Path, *, library=None):
    path.mkdir(parents=True, exist_ok=True)
    if library is None:
        library = Library(name="Movies", kind=LibraryKind.movies, sort_order=0)
        db.add(library)
        db.flush()
    folder = LibraryFolder(library_id=library.id, path=str(path))
    db.add(folder)
    db.flush()
    return folder


def _known(db, root: Path, count: int):
    files = []
    for i in range(count):
        movie = Movie(title=f"Synthetic {root.name} {i}")
        db.add(movie)
        db.flush()
        path = root / f"Synthetic {i}.mkv"
        path.write_bytes(b"fake")
        mf = MediaFile(kind=MediaKind.movie, ref_id=movie.id, path=str(path),
                       scan_state=ScanState.ready, probed_at=datetime.now(timezone.utc))
        db.add(mf)
        files.append(mf)
    db.flush()
    return files


def _scan(db, monkeypatch):
    # Avoid network, real media probes, and enrichment; still run the real walk.
    monkeypatch.setattr(scan_library, "_tmdb_search", lambda *a: None)
    monkeypatch.setattr(scan_library, "_probe", lambda *a: None)
    monkeypatch.setattr(scan_library.scheduler, "schedule_enrich_movie", lambda *a, **kw: None)
    return scan_library.scan_movies(db)


def test_admin_accepts_only_one_root_and_next_scan_marks_its_files_missing(
    authed, db_session, tmp_path, monkeypatch,
):
    client, admin, _ = authed
    db = db_session
    a, b = tmp_path / "a", tmp_path / "b"
    fa = _root(db, a)
    fb = _root(db, b, library=db.get(Library, fa.library_id))
    a_files = _known(db, a, 2)
    b_files = _known(db, b, 2)
    for path in [*a.iterdir(), *b.iterdir()]:
        path.unlink()
    scanned = _scan(db, monkeypatch)
    assert len(scanned.warnings) == 2 and {scanned.warning_kinds[w] for w in scanned.warnings} == {"brake"}
    db.commit()
    before = dict(db.get(AppSetting, f"folder_base_baseline:{fa.id}").value)
    sibling = dict(db.get(AppSetting, f"folder_base_baseline:{fb.id}").value)

    listing = client.get(_HEALTH_ROOTS, headers=admin)
    assert listing.status_code == 200
    assert listing.json() == [
        {"root_id": str(folder.id), "path": folder.path, "library_kind": "movies", "known_ready": 2}
        for folder in (fa, fb)
    ]
    response = client.post(f"{_HEALTH_ROOTS}/{fa.id}/accept", headers=admin)
    assert response.status_code == 204
    db.expire_all()
    assert db.get(AppSetting, f"folder_base_baseline:{fa.id}").value == {**before, "state": "healthy"}
    assert db.get(AppSetting, f"folder_base_baseline:{fb.id}").value == sibling
    assert all(f.scan_state == ScanState.ready for f in a_files + b_files)

    entry, = _acceptance_entries(db)
    assert entry == {
        "at": entry["at"], "root_id": str(fa.id), "path": str(a), "library_kind": "movies",
        "accepted_by": str(db.scalar(select(User.id).where(User.username == "adm"))),
        "from_state": "unproven", "to_state": "healthy", "known_ready": 2,
    }
    assert datetime.fromisoformat(entry["at"]).tzinfo is not None
    assert client.post(f"{_HEALTH_ROOTS}/{fa.id}/accept", headers=admin).status_code == 409
    assert _acceptance_entries(db) == [entry]
    assert [r["root_id"] for r in client.get(_HEALTH_ROOTS, headers=admin).json()] == [str(fb.id)]
    stats = _scan(db, monkeypatch)
    assert len(stats.warnings) == 1 and str(b) in stats.warnings[0]
    assert all(f.scan_state == ScanState.missing for f in a_files)
    assert all(f.scan_state == ScanState.ready for f in b_files)


def test_protected_root_actions_require_admin(authed, db_session, tmp_path):
    client, _, member = authed
    folder = _root(db_session, tmp_path / "pending")
    _known(db_session, tmp_path / "pending", 1)
    library_folders.save(db_session, {"movies": [folder.path]})
    db_session.commit()
    key = f"folder_base_baseline:{folder.id}"
    before = dict(db_session.get(AppSetting, key).value)

    for headers, status in [({}, 401), (member, 403)]:
        assert client.get(_HEALTH_ROOTS, headers=headers).status_code == status
        assert client.post(f"{_HEALTH_ROOTS}/{folder.id}/accept", headers=headers).status_code == status
    db_session.expire_all()
    assert db_session.get(AppSetting, key).value == before
    assert _acceptance_entries(db_session) == []


def test_accept_refuses_healthy_and_removed_roots(authed, db_session, tmp_path):
    client, admin, _ = authed
    db = db_session
    removed_path, healthy_path = tmp_path / "removed", tmp_path / "healthy"
    removed = _root(db, removed_path)
    healthy = _root(db, healthy_path, library=db.get(Library, removed.library_id))
    _known(db, removed_path, 1)
    library_folders.save(db, {"movies": [str(removed_path), str(healthy_path)]})
    removed_id = removed.id
    library_folders.save(db, {"movies": [str(healthy_path)]})
    db.commit()

    listing = client.get(_HEALTH_ROOTS, headers=admin)
    assert listing.status_code == 200 and listing.json() == []
    assert client.post(f"{_HEALTH_ROOTS}/{healthy.id}/accept", headers=admin).status_code == 409
    assert client.post(f"{_HEALTH_ROOTS}/{removed_id}/accept", headers=admin).status_code == 404
    assert db.get(AppSetting, f"folder_base_baseline:{removed_id}").value["state"] == "unproven"
    assert _acceptance_entries(db) == []


def test_accept_rolls_back_when_the_journal_insert_fails(authed, db_session, tmp_path, monkeypatch):
    client, admin, _ = authed
    db = db_session
    root = tmp_path / "pending"
    folder = _root(db, root)
    _known(db, root, 1)
    library_folders.save(db, {"movies": [str(root)]})
    event_id = uuid4()
    prior_entry = {"root_id": str(uuid4())}
    db.add(AppSetting(key=f"folder_base_accept_journal:{event_id}", value=prior_entry))
    db.commit()
    before = dict(db.get(AppSetting, f"folder_base_baseline:{folder.id}").value)
    monkeypatch.setattr(root_missing_brake, "uuid4", lambda: event_id)

    # The pre-existing key causes a real DB constraint failure at commit.
    with pytest.raises(IntegrityError):
        client.post(f"{_HEALTH_ROOTS}/{folder.id}/accept", headers=admin)
    db.rollback()  # restore the test client's shared test session after flush failed
    assert db.get(AppSetting, f"folder_base_baseline:{folder.id}").value == before
    assert _acceptance_entries(db) == [prior_entry]


def test_empty_root_repeats_recovers_then_marks_missing(db_session, tmp_path, monkeypatch):
    db = db_session
    a, b = tmp_path / "a", tmp_path / "b"
    fa = _root(db, a)
    _root(db, b, library=db.get(Library, fa.library_id))
    a_files = _known(db, a, 4)
    b_files = _known(db, b, 4)
    for f in a.iterdir():
        f.unlink()
    for _ in range(2):
        stats = _scan(db, monkeypatch)
        assert all(f.scan_state == ScanState.ready for f in a_files)
        assert all(f.scan_state == ScanState.ready for f in b_files)
        assert len(stats.warnings) == 1
        assert "Found 0 of 4" in stats.warnings[0] and str(a) in stats.warnings[0]
        db.expire_all()  # restart-like read from persistent app_settings
    for f in b.iterdir():
        f.unlink()
    _scan(db, monkeypatch)
    assert all(f.scan_state == ScanState.missing for f in b_files)
    assert all(f.scan_state == ScanState.ready for f in a_files)
    for i in range(4):
        (a / f"Synthetic {i}.mkv").write_bytes(b"fake")
    assert _scan(db, monkeypatch).warnings == []
    for f in list(a.iterdir())[:3]:
        f.unlink()
    _scan(db, monkeypatch)
    assert sum(f.scan_state == ScanState.missing for f in a_files) == 3
    assert db.get(AppSetting, f"folder_base_baseline:{fa.id}").value["state"] == "healthy"


def test_second_library_identity_and_missing_record(db_session, tmp_path, monkeypatch):
    db = db_session
    a, b = tmp_path / "a", tmp_path / "b"
    fa = _root(db, a)
    second = Library(name="Other movies", kind=LibraryKind.movies, sort_order=1)
    db.add(second)
    db.flush()
    fb = _root(db, b, library=second)
    a_files = _known(db, a, 2)
    b_files = _known(db, b, 2)
    proposal = {"movies": [str(a), str(b)]}
    library_folders.save(db, proposal)
    assert db.get(LibraryFolder, fa.id) is not None
    assert db.get(LibraryFolder, fb.id).library_id == second.id
    assert len(db.scalars(select(LibraryFolder).where(LibraryFolder.path == str(b))).all()) == 1
    # A lost setting is rebuilt from ready database files, not assumed healthy.
    for f in a.iterdir():
        f.unlink()
    library_folders.save(db, proposal)
    assert db.get(LibraryFolder, fa.id) is not None
    stats = _scan(db, monkeypatch)
    assert len(stats.warnings) == 1 and str(a) in stats.warnings[0]
    assert all(f.scan_state == ScanState.ready for f in a_files + b_files)
    library_folders.save(db, proposal)
    assert db.get(LibraryFolder, fb.id).library_id == second.id
    assert db.get(AppSetting, f"folder_base_baseline:{fa.id}").value["state"] == "unproven"
    db.delete(db.get(AppSetting, f"folder_base_baseline:{fa.id}"))
    db.flush()
    assert len(_scan(db, monkeypatch).warnings) == 1
    assert all(f.scan_state == ScanState.ready for f in a_files)


def test_negative_control_per_kind_sum_would_release_empty_root(db_session, tmp_path, monkeypatch):
    db = db_session
    a, b = tmp_path / "a", tmp_path / "b"
    fa = _root(db, a)
    _root(db, b, library=db.get(Library, fa.library_id))
    victims = _known(db, a, 2)
    _known(db, b, 8)
    for f in a.iterdir():
        f.unlink()
    stats = _scan(db, monkeypatch)
    assert len(stats.warnings) == 1 and all(f.scan_state == ScanState.ready for f in victims)
    # Rejected per-kind aggregate: B's eight found files would falsely clear
    # A's brake. Force that decision to prove the ready-state assertion catches it.
    monkeypatch.setattr(scan_library.root_missing_brake, "allow_missing",
                        lambda *args: True)
    _scan(db, monkeypatch)
    with pytest.raises(AssertionError):
        assert all(f.scan_state == ScanState.ready for f in victims)


def test_exact_half_and_parser_rejected_exists(db_session, tmp_path, monkeypatch):
    db = db_session
    root = tmp_path / "root"
    folder = _root(db, root)
    files = _known(db, root, 4)
    from app.services import root_missing_brake
    state = root_missing_brake.prepare(db, "movies")
    seen = {files[0].path}
    stats = scan_library.FolderScanStats()
    # The other files are on disk but the parser did not report them.
    assert root_missing_brake.allow_missing(db, str(root), seen, stats, state)
    assert stats.warnings == []
    assert db.get(AppSetting, f"folder_base_baseline:{folder.id}").value["state"] == "healthy"

    # A new root with the same known count at exactly half found is healthy;
    # just under half with all other files gone stays unproven.
    other = tmp_path / "other"
    _root(db, other, library=db.get(Library, folder.library_id))
    more = _known(db, other, 4)
    state = root_missing_brake.prepare(db, "movies")
    for f in more[2:]:
        Path(f.path).unlink()
    stats = scan_library.FolderScanStats()
    assert root_missing_brake.allow_missing(db, str(other), {f.path for f in more[:2]}, stats, state)
    assert stats.warnings == []


def test_new_ready_files_cannot_release_an_unproven_root(db_session, tmp_path, monkeypatch):
    db = db_session
    root = tmp_path / "root"
    folder = _root(db, root)
    original = _known(db, root, 4)
    for mf in original:
        Path(mf.path).unlink()
    key = f"folder_base_baseline:{folder.id}"
    assert len(_scan(db, monkeypatch).warnings) == 1

    # The scan may discover and promote files during a braked pass.
    for i in range(2):
        (root / f"New arrival {i}.mkv").write_bytes(b"fake")
    monkeypatch.setattr(scan_library, "_probe", lambda mf, stats: setattr(mf, "scan_state", ScanState.ready))
    scan_library.scan_movies(db)
    assert len(db.scalars(select(MediaFile).where(MediaFile.scan_state == ScanState.ready)).all()) == 6
    db.expire_all()
    stats = scan_library.scan_movies(db)
    assert len(stats.warnings) == 1 and "Found 0 of 4" in stats.warnings[0]
    assert all(mf.scan_state == ScanState.ready for mf in original)
    assert set(db.get(AppSetting, key).value["known_ready_ids"]) == {str(mf.id) for mf in original}


def test_save_snapshots_new_roots_before_the_first_walk(db_session, tmp_path):
    db = db_session
    populated, empty = tmp_path / "populated", tmp_path / "empty"
    populated.mkdir()
    files = _known(db, populated, 2)
    files[1].scan_state = ScanState.pending
    library_folders.save(db, {"movies": [str(populated), str(empty)]})
    db.commit()
    db.expire_all()
    rows = {row.path: row for row in db.scalars(select(LibraryFolder))}
    populated_key = f"folder_base_baseline:{rows[str(populated)].id}"
    state = db.get(AppSetting, populated_key)
    assert state is not None
    assert state.value["state"] == "unproven"
    assert state.value["known_ready"] == 1
    assert state.value["known_ready_ids"] == [str(files[0].id)]
    state = db.get(AppSetting, f"folder_base_baseline:{rows[str(empty)].id}")
    assert state.value["state"] == "healthy"
    assert state.value["known_ready_ids"] == []


def test_save_keeps_membership_for_retained_and_retired_root_ids(db_session, tmp_path):
    db = db_session
    root = tmp_path / "root"
    folder = _root(db, root)
    files = _known(db, root, 2)
    key = f"folder_base_baseline:{folder.id}"
    library_folders.save(db, {"movies": [str(root)]})
    state = db.get(AppSetting, key)
    assert state is not None
    original = state.value
    spelling = str(root) + "/"
    files[1].scan_state = ScanState.error
    library_folders.save(db, {"movies": [spelling]})
    assert db.get(LibraryFolder, folder.id).path == spelling
    assert db.get(AppSetting, key).value == {**original, "path": spelling}
    library_folders.save(db, {})
    assert db.get(AppSetting, key).value == {**original, "path": spelling}
    library_folders.save(db, {"movies": [str(root)]})
    new = db.scalar(select(LibraryFolder))
    assert new.id != folder.id
    new_state = db.get(AppSetting, f"folder_base_baseline:{new.id}").value
    assert new_state["state"] == "healthy" and new_state["known_ready_ids"] == []
