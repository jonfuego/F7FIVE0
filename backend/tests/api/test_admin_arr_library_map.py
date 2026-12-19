"""Admin > Arr: choose which library each *arr root folder belongs to (HQ f7-arr-root-library-screen).

A tester with two movie libraries and a Radarr whose root folder sits in neither library folder has records the
scan defers ("its library cannot be identified"). This is the screen that clears them: GET lists the app's root
folders next to the libraries of its kind, PUT saves one choice (or clears it) and asks for a details pass. All
HTTP is mocked, the data is synthetic, and nothing here reaches a live server.
"""
from __future__ import annotations

import time
import uuid

import pytest

from app.models.library import Library, LibraryKind
from app.services import arr_library_map, library_scope, path_map
from tests.api.test_admin_arr_api import SECRET_KEY, arr  # noqa: F401  (the fixture and the key)


def _lib(db, name, kind=LibraryKind.movies, order=0):
    lib = Library(name=name, kind=kind, sort_order=order)
    db.add(lib)
    db.flush()
    return lib


@pytest.fixture()
def two_movie_libs(db_session):
    a = _lib(db_session, "Movies", order=0)
    b = _lib(db_session, "Movies 4K", order=1)
    tv = _lib(db_session, "Shows", LibraryKind.tv, order=2)
    return a, b, tv


def _configure(client, arr_fixture, app="radarr", folders=None):
    if folders is not None:
        arr_fixture.folders = folders
    client.put(f"/api/admin/arr/{app}", json={"api_key": SECRET_KEY})
    arr_fixture.synced.clear()


def test_get_lists_each_root_with_the_libraries_of_its_kind(client, arr, two_movie_libs):
    a, b, tv = two_movie_libs
    _configure(client, arr, folders=[{"id": 1, "path": "/movies"}, {"id": 2, "path": "/movies4k"}])
    r = client.get("/api/admin/arr/radarr/library-map")
    assert r.status_code == 200
    body = r.json()
    assert body["app"] == "radarr" and body["kind"] == "movies" and body["error"] is None
    assert [x["name"] for x in body["libraries"]] == ["Movies", "Movies 4K"]  # no TV library offered to Radarr
    assert [(x["path"], x["library_id"], x["from_app"]) for x in body["roots"]] == [
        ("/movies", None, True), ("/movies4k", None, True)]


def test_choosing_a_library_clears_the_deferred_record_and_asks_for_a_details_pass(client, arr, db_session, two_movie_libs):
    a, b, tv = two_movie_libs
    _configure(client, arr, folders=[{"id": 1, "path": "/movies"}, {"id": 2, "path": "/movies4k"}])
    heat = ["/movies4k/Heat (1995)/Heat.mkv"]
    library, why = library_scope.resolve_record_library(db_session, "radarr", heat)
    assert library is None and why and "deferred" in why  # two movie libraries, no folder, no choice

    r = client.put("/api/admin/arr/radarr/library-map", json={"root": "/movies4k", "library_id": str(b.id)})
    assert r.status_code == 200, r.text
    assert library_scope.resolve_record_library(db_session, "radarr", heat) == (b.id, None)
    # the other root still has no choice, so its records stay deferred
    other = library_scope.resolve_record_library(db_session, "radarr", ["/movies/Alien (1979)/Alien.mkv"])
    assert other[0] is None and other[1]
    assert arr.synced == [(["movies"], "details")]

    got = client.get("/api/admin/arr/radarr/library-map").json()
    assert {x["path"]: x["library_id"] for x in got["roots"]} == {"/movies": None, "/movies4k": str(b.id)}


def test_clearing_a_choice_defers_again(client, arr, db_session, two_movie_libs):
    a, b, tv = two_movie_libs
    _configure(client, arr, folders=[{"id": 1, "path": "/movies"}])
    client.put("/api/admin/arr/radarr/library-map", json={"root": "/movies", "library_id": str(a.id)})
    r = client.put("/api/admin/arr/radarr/library-map", json={"root": "/movies", "library_id": None})
    assert r.status_code == 200
    assert arr_library_map.get_map(db_session, "radarr") == {}
    assert library_scope.resolve_record_library(db_session, "radarr", ["/movies/Heat/Heat.mkv"])[0] is None


def test_a_library_of_another_kind_or_a_missing_one_is_refused(client, arr, db_session, two_movie_libs):
    a, b, tv = two_movie_libs
    _configure(client, arr, folders=[{"id": 1, "path": "/movies"}])
    wrong = client.put("/api/admin/arr/radarr/library-map", json={"root": "/movies", "library_id": str(tv.id)})
    assert wrong.status_code == 422 and "movies" in wrong.json()["detail"]
    gone = client.put("/api/admin/arr/radarr/library-map", json={"root": "/movies", "library_id": str(uuid.uuid4())})
    assert gone.status_code == 404
    blank = client.put("/api/admin/arr/radarr/library-map", json={"root": "   ", "library_id": str(a.id)})
    assert blank.status_code == 422
    assert client.put("/api/admin/arr/plex/library-map", json={"root": "/x", "library_id": None}).status_code == 422
    assert arr_library_map.get_map(db_session, "radarr") == {}
    assert arr.synced == []


def test_the_saved_choices_are_capped(client, arr, db_session, two_movie_libs):
    a, b, tv = two_movie_libs
    _configure(client, arr)
    for i in range(arr_library_map.MAX_ROOTS):
        assert client.put("/api/admin/arr/radarr/library-map",
                          json={"root": f"/r{i}", "library_id": str(a.id)}).status_code == 200
    over = client.put("/api/admin/arr/radarr/library-map", json={"root": "/one-more", "library_id": str(a.id)})
    assert over.status_code == 422
    # changing an existing one is still allowed at the cap
    assert client.put("/api/admin/arr/radarr/library-map", json={"root": "/r0", "library_id": str(b.id)}).status_code == 200


def test_an_unreachable_or_unconfigured_app_still_lists_what_is_saved(client, arr, db_session, two_movie_libs):
    a, b, tv = two_movie_libs
    no_key = client.get("/api/admin/arr/radarr/library-map").json()
    assert no_key["roots"] == [] and "No Radarr API key" in no_key["error"] and len(no_key["libraries"]) == 2
    _configure(client, arr, folders=[{"id": 1, "path": "/movies"}])
    client.put("/api/admin/arr/radarr/library-map", json={"root": "/movies", "library_id": str(a.id)})
    arr.unreachable = True
    down = client.get("/api/admin/arr/radarr/library-map").json()
    assert down["error"] and [(x["path"], x["library_id"], x["from_app"]) for x in down["roots"]] == [
        ("\\movies", str(a.id), False)]


def test_lidarr_lists_its_roots_too(client, arr, db_session):
    _lib(db_session, "Music", LibraryKind.music)
    m2 = _lib(db_session, "Music 2", LibraryKind.music, order=1)
    arr.system = {"appName": "Lidarr", "version": "2.1"}
    _configure(client, arr, app="lidarr", folders=[{"id": 1, "path": "/music2"}])
    body = client.get("/api/admin/arr/lidarr/library-map").json()
    assert body["kind"] == "music" and [x["path"] for x in body["roots"]] == ["/music2"]
    assert client.put("/api/admin/arr/lidarr/library-map",
                      json={"root": "/music2", "library_id": str(m2.id)}).status_code == 200
    assert arr.synced == [(["music"], "details")]


def test_the_choice_is_saved_in_the_form_the_scan_looks_up(client, arr, db_session, two_movie_libs, monkeypatch):
    """A path mapping rewrites a reported path before the library lookup, so the saved root is the rewritten one."""
    a, b, tv = two_movie_libs
    monkeypatch.setattr(path_map, "_RULES_CACHE", [("/movies4k", "\\\\nas\\media\\Movies4K")])
    monkeypatch.setattr(path_map, "_db_cache", (time.monotonic() + 3600, []))
    _configure(client, arr, folders=[{"id": 1, "path": "/movies4k"}])
    assert client.put("/api/admin/arr/radarr/library-map",
                      json={"root": "/movies4k", "library_id": str(b.id)}).status_code == 200
    assert library_scope.resolve_record_library(db_session, "radarr", ["/movies4k/Heat (1995)/Heat.mkv"]) == (b.id, None)
    got = client.get("/api/admin/arr/radarr/library-map").json()
    assert [(x["path"], x["library_id"]) for x in got["roots"]] == [("/movies4k", str(b.id))]


def test_members_get_403(client, arr, db_session, two_movie_libs):
    from app.api.deps import current_user, require_admin
    from app.main import app
    from app.models.user import User

    a, b, tv = two_movie_libs
    member = User(id=uuid.uuid4(), username="member2", display_name="M", password_hash="x", role="member", is_active=True)
    db_session.add(member)
    db_session.flush()
    app.dependency_overrides.pop(require_admin, None)
    app.dependency_overrides[current_user] = lambda: member
    assert client.get("/api/admin/arr/radarr/library-map").status_code == 403
    r = client.put("/api/admin/arr/radarr/library-map", json={"root": "/movies", "library_id": str(a.id)})
    assert r.status_code == 403
    assert arr_library_map.get_map(db_session, "radarr") == {} and arr.synced == []
