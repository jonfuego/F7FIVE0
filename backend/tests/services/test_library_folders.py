"""Library source folders: parsing, validation, and the env / DB switch."""
from __future__ import annotations

import pytest

from app.config import settings
from app.services import library_folders as lf


def test_parse_splits_and_dedupes():
    assert lf.parse(r' D:\Movies ; \\nas\media\Movies;;d:\movies\ ') == [r"D:\Movies", r"\\nas\media\Movies"]
    assert lf.parse("") == [] and lf.parse(None) == []
    assert lf.parse('"E:\\Films"') == ["E:\\Films"]


def test_env_folders(monkeypatch):
    monkeypatch.setattr(settings, "library_root_movies", r"D:\Movies;E:\Movies")
    assert lf.folders(None, "movies") == [r"D:\Movies", r"E:\Movies"]


@pytest.mark.parametrize("folders,needle", [
    ({"movies": ["Movies"]}, "not a full path"),
    ({"movies": [r"D:\Media"], "tv": [r"D:\Media\TV"]}, "inside"),
    ({"movies": [r"D:\Movies", r"D:\Movies\4K"]}, "inside"),
    ({"movies": [r"D:\Movies"], "music": [r"d:\movies"]}, "inside"),
    ({"movies": "D:\\Movies"}, "expected a list"),
])
def test_validate_rejects(folders, needle):
    with pytest.raises(lf.FolderError) as exc:
        lf.validate(folders)
    assert needle in str(exc.value)


def test_validate_rejects_own_data_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "art_root", tmp_path / "data" / "art")
    with pytest.raises(lf.FolderError):
        lf.validate({"movies": [str(tmp_path / "data")]})


def test_validate_accepts_unc_and_drive():
    clean = lf.validate({"movies": [r"D:\Movies", r"\\nas\media\Movies"], "tv": [r"E:\TV"]})
    assert clean["movies"] == [r"D:\Movies", r"\\nas\media\Movies"]
    assert clean["music"] == [] and clean["music_videos"] == []


def test_save_switches_source_and_keeps_order(db_session, monkeypatch):
    monkeypatch.setattr(settings, "library_root_tv", r"T:\TV")
    assert lf.source(db_session) == "env"
    lf.save(db_session, {"movies": [r"Z:\B", r"Y:\A"], "music": [r"M:\Music"]})
    assert lf.source(db_session) == "admin"
    assert lf.folders(db_session, "movies") == [r"Z:\B", r"Y:\A"]
    # Saved set is authoritative: TV is now unconfigured.
    assert lf.folders(db_session, "tv") == []
    lf.save(db_session, {"movies": [r"Y:\A"]})
    assert lf.folders(db_session, "movies") == [r"Y:\A"] and lf.folders(db_session, "music") == []


def test_removing_a_folder_hides_its_files(db_session, monkeypatch):
    import uuid
    from app.models.media_file import MediaFile, MediaKind, ScanState
    monkeypatch.setattr(settings, "path_rewrite_rules", "")
    lf.save(db_session, {"movies": [r"D:\Movies", r"E:\Movies"]})
    a = MediaFile(kind=MediaKind.movie, ref_id=uuid.uuid4(), path=r"D:\Movies\Heat.mkv", scan_state=ScanState.ready)
    b = MediaFile(kind=MediaKind.movie, ref_id=uuid.uuid4(), path=r"E:\Movies\Alien.mkv", scan_state=ScanState.ready)
    db_session.add_all([a, b])
    db_session.flush()
    lf.save(db_session, {"movies": [r"D:\Movies"]})
    assert a.scan_state == ScanState.ready and b.scan_state == ScanState.missing


def test_save_keeps_root_identity_across_libraries(db_session):
    from sqlalchemy import select
    from app.models.library import Library, LibraryFolder, LibraryKind

    lf.save(db_session, {"movies": [r"D:\Movies"]})
    first = lf._library_for_kind(db_session, "movies")
    second = Library(name="Second movies", kind=LibraryKind.movies, sort_order=1)
    db_session.add(second)
    db_session.flush()
    other = LibraryFolder(library_id=second.id, path=r"E:\Movies")
    db_session.add(other)
    db_session.flush()
    ids = {p.path: p.id for p in db_session.scalars(select(LibraryFolder)).all()}

    lf.save(db_session, {"movies": [r"D:\Movies", r"e:\movies\\"]})
    rows = db_session.scalars(select(LibraryFolder)).all()
    assert len(rows) == 2
    assert {lf._key(p.path): p.id for p in rows} == {lf._key(p): id for p, id in ids.items()}
    assert other.library_id == second.id
    assert lf.folders(db_session, "movies") == [r"D:\Movies", r"e:\movies\\"]

    lf.save(db_session, {"movies": [r"D:\Movies", r"e:\movies\\", r"F:\New"]})
    new = db_session.scalar(select(LibraryFolder).where(LibraryFolder.path == r"F:\New"))
    assert new.library_id == first.id
    lf.save(db_session, {"movies": [r"D:\Movies", r"F:\New"]})
    assert db_session.get(LibraryFolder, other.id) is None
    assert db_session.get(LibraryFolder, ids[r"D:\Movies"]).id == ids[r"D:\Movies"]


def test_save_duplicate_root_never_widens_access_or_orphans_file(db_session):
    import uuid
    from sqlalchemy import select
    from app.models.library import Library, LibraryFolder, LibraryKind, UserLibraryAccess
    from app.models.media_file import MediaFile, MediaKind, ScanState
    from app.models.user import User

    lf.save(db_session, {"movies": [r"D:\Movies"]})
    first = lf._library_for_kind(db_session, "movies")
    second = Library(name="Other movies", kind=LibraryKind.movies, sort_order=1)
    user = User(username="folder-test", display_name="Folder test", password_hash="!", role="member", is_active=False)
    db_session.add_all([second, user])
    db_session.flush()
    duplicate = LibraryFolder(library_id=second.id, path=r"d:\movies\\")
    media = MediaFile(kind=MediaKind.movie, ref_id=uuid.uuid4(), path=r"D:\Movies\A.mkv",
                      library_id=second.id, scan_state=ScanState.ready)
    db_session.add_all([duplicate, media, UserLibraryAccess(library_id=first.id, user_id=user.id)])
    db_session.flush()

    with pytest.raises(lf.FolderError, match="different user access"):
        lf.save(db_session, {"movies": [r"D:\Movies"]})
    assert db_session.get(LibraryFolder, duplicate.id) is not None
    assert media.library_id == second.id

    db_session.add(UserLibraryAccess(library_id=second.id, user_id=user.id))
    db_session.flush()
    lf.save(db_session, {"movies": [r"D:\Movies"]})
    assert db_session.get(LibraryFolder, duplicate.id) is None
    assert media.library_id == first.id
    assert len(db_session.scalars(select(LibraryFolder)).all()) == 1


def test_duplicate_root_refuses_orphan_and_keeps_other_library_stamp(db_session):
    import uuid
    from app.models.library import Library, LibraryFolder, LibraryKind
    from app.models.media_file import MediaFile, MediaKind, ScanState

    lf.save(db_session, {"movies": [r"D:\Movies"]})
    first = lf._library_for_kind(db_session, "movies")
    second = Library(name="Second", kind=LibraryKind.movies, sort_order=1)
    third = Library(name="Third", kind=LibraryKind.movies, sort_order=2)
    db_session.add_all([second, third])
    db_session.flush()
    duplicate = LibraryFolder(library_id=second.id, path=r"d:\movies\\")
    orphan = MediaFile(kind=MediaKind.movie, ref_id=uuid.uuid4(), path=r"E:\Gone\A.mkv",
                       library_id=second.id, scan_state=ScanState.ready)
    other = MediaFile(kind=MediaKind.movie, ref_id=uuid.uuid4(), path=r"D:\Movies\B.mkv",
                      library_id=third.id, scan_state=ScanState.ready)
    db_session.add_all([duplicate, orphan, other])
    db_session.flush()
    with pytest.raises(lf.FolderError, match="files would lose their library"):
        lf.save(db_session, {"movies": [r"D:\Movies"]})
    assert db_session.get(LibraryFolder, duplicate.id) is not None
    assert orphan.library_id == second.id and orphan.scan_state == ScanState.ready
    db_session.delete(orphan)
    db_session.flush()
    lf.save(db_session, {"movies": [r"D:\Movies"]})
    assert db_session.get(LibraryFolder, duplicate.id) is None
    assert other.library_id == third.id
    assert lf._library_for_kind(db_session, "movies").id == first.id


def test_removing_a_folder_hides_files_even_with_an_arr_key(db_session, monkeypatch):
    # The folder scan owns existence, so a saved key no longer protects files
    # under a removed folder (this test used to pin the opposite).
    import uuid
    from app.models.media_file import MediaFile, MediaKind, ScanState
    monkeypatch.setattr(settings, "radarr_api_key", "x")
    lf.save(db_session, {"movies": [r"E:\Movies"]})
    b = MediaFile(kind=MediaKind.movie, ref_id=uuid.uuid4(), path=r"E:\Movies\Alien.mkv", scan_state=ScanState.ready)
    db_session.add(b)
    db_session.flush()
    lf.save(db_session, {"movies": []})
    assert b.scan_state == ScanState.missing
