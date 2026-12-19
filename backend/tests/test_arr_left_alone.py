"""Admin > Scans: the *arr records left alone are kept and listed (HQ card f7-arr-deferred-admin-panel).

A Radarr, Sonarr or Lidarr record can be left alone three ways: deferred (its library cannot be identified, so the
sync does not match it; the report names the path that did not map), refused (two rows disagree on an id, or the
row that holds the id is in another library), or a merge alias that was not used (its target is in another
library). Until now the lines only went to the log and the first 20 to `conflict_samples`, which nothing showed.
Now each pass keeps every one (as structured items), the status carries the counts per app, and an admin
endpoint lists them. Synthetic rows only; nothing here reads a live library or calls an *arr app.
"""
from __future__ import annotations

import pytest

from app import scheduler
from app.config import settings
from app.models.library import LibraryKind
from app.services import arr_settings, scan_status, sync
from tests.test_library_scan import authed, file_db, libs  # noqa: F401  (fixtures are used by name)
from tests.test_unresolved_arr_library import (  # noqa: F401  (_env is an autouse fixture)
    LOST_M, LOST_T, LOST_U, MA, MB, TA, TB, UA, UB, _env, _libraries, _Lidarr, _lidarr_payload,
    _radarr_payload, _scan_movie, _scan_series, _Sonarr, _sonarr_payload,
)

LIST = "/api/admin/library/arr-sync/left-alone"


# ---------------------------------------------------------------------------
# 1. The sync keeps every record it left alone, as a structured item
# ---------------------------------------------------------------------------
def test_a_deferred_radarr_record_is_kept_with_its_name_and_the_path_that_did_not_map(db_session):
    db = db_session
    _libraries(db, LibraryKind.movies, MA, MB)
    stats = sync.SyncStats()
    assert sync._upsert_movie(db, _radarr_payload(LOST_M), stats) is None
    (item,) = stats.left_alone
    assert (item["app"], item["kind"], item["item"], item["arr_id"], item["name"]) == (
        "radarr", "deferred", "movie", 5, "Heat")
    assert item["paths"] == [f"{LOST_M}\\Heat (1995)", LOST_M], "the reported paths, each once, in order"
    assert "deferred" in item["why"] and LOST_M in item["why"]


def test_a_deferred_sonarr_record_names_the_episode_file_path_too(db_session):
    db = db_session
    _libraries(db, LibraryKind.tv, TA, TB)
    stats = sync.SyncStats()
    file_path = f"{LOST_T}\\Doctor Who\\S01E01.mkv"
    assert sync._upsert_series(db, _sonarr_payload(LOST_T), stats, paths=[file_path]) is None
    (item,) = stats.left_alone
    assert (item["app"], item["kind"], item["item"], item["arr_id"], item["name"]) == (
        "sonarr", "deferred", "series", 7, "Doctor Who")
    assert item["paths"] == [file_path, f"{LOST_T}\\Doctor Who", LOST_T]


def test_a_deferred_lidarr_artist_is_kept(db_session):
    db = db_session
    _libraries(db, LibraryKind.music, UA, UB)
    stats = sync.SyncStats()
    assert sync._sync_one_artist(db, _Lidarr(LOST_U), _lidarr_payload(LOST_U), stats, throttle=False) is None
    (item,) = stats.left_alone
    assert (item["app"], item["kind"], item["item"], item["arr_id"], item["name"]) == (
        "lidarr", "deferred", "artist", 3, "Blur")
    assert LOST_U in item["paths"] and f"{LOST_U}\\Blur" in item["paths"]


def test_a_record_with_no_path_is_kept_with_an_empty_path_list(db_session):
    db = db_session
    _libraries(db, LibraryKind.tv, TA, TB)
    stats = sync.SyncStats()
    assert sync._upsert_series(db, {"id": 7, "title": "Doctor Who"}, stats, paths=[]) is None
    assert stats.left_alone[0]["paths"] == [] and "no path reported" in stats.left_alone[0]["why"]


def test_a_refused_record_is_kept_as_refused_and_a_not_used_alias_as_alias(db_session):
    db = db_session
    lib_a, lib_b = _libraries(db, LibraryKind.movies, MA, MB)
    holder = _scan_movie(db, lib_b, MB)
    holder.radarr_id = 5                                  # the Radarr id sits on a row of library B
    db.flush()
    stats = sync.SyncStats()
    sync._upsert_movie(db, _radarr_payload(MA), stats)    # the record's files are in library A
    refused = [i for i in stats.left_alone if i["kind"] == "refused"]
    assert len(refused) == 1 and refused[0]["app"] == "radarr" and "another library" in refused[0]["why"]
    assert refused[0]["paths"] == [f"{MA}\\Heat (1995)", MA], "refusal retains the incoming file and folder"
    assert stats.conflicts == len(stats.left_alone) == len(stats.conflict_items)

    sync._music_conflict(stats, "artist", {"id": 31, "artistName": "Alias"}, "its merge alias is not used", kind="alias")
    alias = stats.left_alone[-1]
    assert (alias["app"], alias["kind"], alias["item"], alias["name"]) == ("lidarr", "alias", "artist", "Alias")
    assert stats.alias_refused == 1


def test_every_conflict_is_kept_not_just_the_first_twenty(db_session):
    stats = sync.SyncStats()
    for n in range(45):
        sync._movie_conflict(None, stats, {"id": n, "title": f"M{n}"}, "candidates disagree on tmdb_id")
    assert len(stats.conflict_samples) == 20 and len(stats.left_alone) == 45


# ---------------------------------------------------------------------------
# 2. The status keeps them, per app
# ---------------------------------------------------------------------------
def _item(kind="deferred", n=1, app="radarr"):
    return {"app": app, "kind": kind, "item": "movie", "arr_id": n, "name": f"M{n}", "paths": [f"X:\\M{n}"], "why": "w"}


def test_the_counts_ride_in_the_app_entry_and_the_items_are_listed_in_their_own_key(db_session):
    db = db_session
    scan_status.arr_begin(db, ["radarr"], force=True)
    scan_status.arr_set_app(db, "radarr", "done", synced=3)
    scan_status.arr_set_left_alone(db, "radarr", [_item("deferred", 1), _item("deferred", 2), _item("refused", 3), _item("alias", 4)])
    entry = scan_status.arr_read(db)["apps"]["radarr"]
    assert entry["left_alone"] == {"deferred": 2, "refused": 1, "alias": 1, "total": 4}
    page = scan_status.arr_left_alone_read(db, "radarr", limit=3, offset=1)
    assert page["total"] == 4 and page["omitted"] == 0 and [i["arr_id"] for i in page["items"]] == [2, 3, 4]
    assert page["counts"] == {"deferred": 2, "refused": 1, "alias": 1} and page["at"]
    assert scan_status.arr_left_alone_read(db, "sonarr")["items"] == []


def test_the_status_entry_keeps_the_counts_across_a_later_state_write_and_a_new_run(db_session):
    db = db_session
    scan_status.arr_begin(db, ["radarr"], force=True)
    scan_status.arr_set_app(db, "radarr", "done")
    scan_status.arr_set_left_alone(db, "radarr", [_item()])
    scan_status.arr_set_app(db, "radarr", "running")
    assert scan_status.arr_read(db)["apps"]["radarr"]["left_alone"]["total"] == 1
    scan_status.arr_begin(db, ["radarr"], force=True)
    assert scan_status.arr_read(db)["apps"]["radarr"]["left_alone"]["total"] == 1, "the last result stays until a pass replaces it"


def test_the_list_is_capped_but_the_counts_are_the_whole_truth(db_session):
    db = db_session
    scan_status.arr_begin(db, ["radarr"], force=True)
    scan_status.arr_set_app(db, "radarr", "done")
    scan_status.arr_set_left_alone(db, "radarr", [_item("deferred", n) for n in range(scan_status.LEFT_ALONE_CAP + 25)])
    entry = scan_status.arr_read(db)["apps"]["radarr"]["left_alone"]
    assert entry["total"] == scan_status.LEFT_ALONE_CAP + 25 and entry["deferred"] == entry["total"]
    page = scan_status.arr_left_alone_read(db, "radarr", limit=5000)
    assert len(page["items"]) == scan_status.LEFT_ALONE_CAP and page["omitted"] == 25


def test_a_clean_pass_clears_the_list(db_session):
    db = db_session
    scan_status.arr_begin(db, ["radarr"], force=True)
    scan_status.arr_set_app(db, "radarr", "done")
    scan_status.arr_set_left_alone(db, "radarr", [_item()])
    scan_status.arr_set_left_alone(db, "radarr", [])
    assert scan_status.arr_read(db)["apps"]["radarr"]["left_alone"]["total"] == 0
    assert scan_status.arr_left_alone_read(db, "radarr")["items"] == []


# ---------------------------------------------------------------------------
# 3. The job writes them (real status writes on their own sessions)
# ---------------------------------------------------------------------------
def _set_key(monkeypatch, app):
    monkeypatch.setattr(settings, f"{app}_api_key", "abc")
    arr_settings.reset_cache()


def test_a_full_pass_records_what_it_left_alone_and_an_app_that_went_away_keeps_its_last_list(file_db, monkeypatch):
    for key in ("radarr_api_key", "sonarr_api_key", "lidarr_api_key"):
        monkeypatch.setattr(settings, key, "")
    _set_key(monkeypatch, "radarr")
    _set_key(monkeypatch, "sonarr")

    def radarr(db, stats):
        sync._movie_conflict(db, stats, {"id": 5, "title": "Heat"}, "deferred: its library cannot be identified",
                             kind="deferred", paths=[LOST_M])
        sync._movie_conflict(db, stats, {"id": 6, "title": "Ronin"}, "candidates disagree on tmdb_id")

    def sonarr(db, stats):
        sync._series_conflict(stats, {"id": 7, "title": "Doctor Who"}, "deferred: its library cannot be identified",
                              kind="deferred", paths=[LOST_T])

    monkeypatch.setattr(sync, "_run_radarr", radarr)
    monkeypatch.setattr(sync, "_run_sonarr", sonarr)
    scheduler._run_full_sync(["radarr", "sonarr"])
    with file_db() as db:
        apps = scan_status.arr_read(db)["apps"]
        assert apps["radarr"]["left_alone"] == {"deferred": 1, "refused": 1, "alias": 0, "total": 2}
        assert apps["sonarr"]["left_alone"]["deferred"] == 1
        assert [i["name"] for i in scan_status.arr_left_alone_read(db, "radarr")["items"]] == ["Heat", "Ronin"]
        assert scan_status.arr_left_alone_read(db, "sonarr")["items"][0]["paths"] == [LOST_T]

    # Radarr stops answering: its details were skipped, so its last list is not a statement about this pass.
    from app.services.arr._base import ArrUnreachableError

    def down(db, stats):
        raise ArrUnreachableError("no answer")

    monkeypatch.setattr(sync, "_run_radarr", down)
    scheduler._run_full_sync(["radarr", "sonarr"])
    with file_db() as db:
        assert scan_status.arr_read(db)["apps"]["radarr"]["state"] == "unreachable"
        assert scan_status.arr_read(db)["apps"]["radarr"]["left_alone"]["total"] == 2
        assert scan_status.arr_left_alone_read(db, "radarr")["total"] == 2

    # The next good pass finds nothing left alone and the list empties.
    monkeypatch.setattr(sync, "_run_radarr", lambda db, stats: None)
    scheduler._run_full_sync(["radarr"])
    with file_db() as db:
        assert scan_status.arr_read(db)["apps"]["radarr"]["left_alone"]["total"] == 0


def test_a_webhook_refresh_of_named_items_does_not_replace_the_full_list(file_db, monkeypatch):
    for key in ("radarr_api_key", "sonarr_api_key", "lidarr_api_key"):
        monkeypatch.setattr(settings, key, "")
    _set_key(monkeypatch, "radarr")
    with file_db() as db:
        scan_status.arr_begin(db, ["radarr"], force=True)
        scan_status.arr_set_app(db, "radarr", "done")
        scan_status.arr_set_left_alone(db, "radarr", [_item(n=1), _item(n=2)])
        scan_status.arr_finish(db)
        db.commit()
    monkeypatch.setattr(sync, "_run_radarr", lambda db, stats, ids=None: None)

    scheduler._arr_details_body(["radarr"], refresh={"radarr": {9}})
    with file_db() as db:
        assert scan_status.arr_left_alone_read(db, "radarr")["total"] == 2


# ---------------------------------------------------------------------------
# 4. The admin endpoint
# ---------------------------------------------------------------------------
def test_the_arr_sync_status_carries_the_counts_and_the_list_endpoint_pages(authed, db_session):
    client, admin_h, member_h = authed
    db = db_session
    scan_status.arr_begin(db, ["lidarr"], force=True)
    scan_status.arr_set_app(db, "lidarr", "done", synced=2)
    scan_status.arr_set_left_alone(db, "lidarr", [
        {**_item("deferred", n, "lidarr"), "item": "artist"} for n in range(1, 8)
    ])
    db.commit()

    status = client.get("/api/admin/library/arr-sync", headers=admin_h).json()
    assert status["apps"]["lidarr"]["left_alone"] == {"deferred": 7, "refused": 0, "alias": 0, "total": 7}

    r = client.get(f"{LIST}?app=lidarr&limit=3&offset=3", headers=admin_h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["app"] == "lidarr" and body["total"] == 7 and body["limit"] == 3 and body["offset"] == 3
    assert [i["arr_id"] for i in body["items"]] == [4, 5, 6]
    assert body["items"][0]["paths"] == ["X:\\M4"] and body["items"][0]["name"] == "M4"

    assert client.get(f"{LIST}?app=radarr", headers=admin_h).json()["items"] == []


def test_the_list_endpoint_is_admin_only_and_rejects_an_unknown_app_and_a_bad_page(authed, db_session):
    client, admin_h, member_h = authed
    sentinel = r"Z:\SyntheticSecret\member-must-never-see-this.mkv"
    scan_status.arr_begin(db_session, ["radarr"], force=True)
    scan_status.arr_set_left_alone(db_session, "radarr", [
        {"app": "radarr", "kind": "refused", "item": "movie", "arr_id": 91,
         "name": "Synthetic", "paths": [sentinel], "why": "synthetic conflict"},
    ])
    db_session.commit()
    admin = client.get(f"{LIST}?app=radarr", headers=admin_h)
    assert admin.status_code == 200 and admin.json()["items"][0]["paths"] == [sentinel]
    for headers in (member_h, {}):
        response = client.get(f"{LIST}?app=radarr", headers=headers)
        assert response.status_code in (401, 403)
        assert sentinel not in response.text
    r = client.get(f"{LIST}?app=plex", headers=admin_h)
    assert r.status_code == 400 and r.json()["detail"] == "unknown_app"
    assert client.get(f"{LIST}?app=radarr&limit=0", headers=admin_h).status_code == 422
    assert client.get(f"{LIST}?app=radarr&offset=-1", headers=admin_h).status_code == 422
    assert client.get(f"{LIST}", headers=admin_h).status_code == 422


@pytest.mark.parametrize("app", ["radarr", "sonarr", "lidarr"])
def test_every_app_has_a_list(authed, app):
    client, admin_h, _member_h = authed
    assert client.get(f"{LIST}?app={app}", headers=admin_h).json()["total"] == 0


# ---------------------------------------------------------------------------
# 5. The folder scan's warnings say what each one is about
# ---------------------------------------------------------------------------
def test_the_folder_status_lists_each_warning_with_its_kind_and_an_unlabelled_one_is_other(db_session):
    from app.services import scan_library

    db = db_session
    stats = scan_library.FolderScanStats()
    scan_status.add_warnings(stats, ["Found 0 of 4 known files under X:\Movies; not marking the rest missing."], "brake")
    scan_status.add_warnings(stats, ["series 'Some Show' (1) has files in 2 libraries"], "shared")
    scan_status.add_warnings(stats, ["merge alias 'A' -> artist 'B' is not used"], "alias")
    stats.warnings.append("a line from an older producer")
    scan_status.begin(db, force=True)
    scan_status.set_library(db, "movies", "done", stats)
    library = scan_status.read(db)["libraries"]["movies"]
    assert library["warnings"] == stats.warnings, "the flat list stays for older readers"
    assert [(w["kind"], w["text"][:12]) for w in library["warning_items"]] == [
        ("brake", "Found 0 of 4"), ("shared", "series 'Some"), ("alias", "merge alias "), ("other", "a line from "),
    ]
    with pytest.raises(ValueError):
        scan_status.add_warnings(stats, ["x"], "nonsense")
