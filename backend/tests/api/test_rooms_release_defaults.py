"""Q4 (Jon, 2026-12-23, spec v2.1 amendments): rooms are ON at release; the admin
switch stays."""
from __future__ import annotations

import pathlib

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_db
from app.main import app
from app.models.app_setting import AppSetting
from app.services import app_settings, room_settings, rooms

from tests.rooms_support import auth_for, mk_library, mk_movie_file, mk_user

APP_DIR = pathlib.Path(__file__).resolve().parents[2] / "app"
MISSING = object()


@pytest.fixture()
def c(db_session):
    """A client over the test database with NO rooms setting row written: the state
    of a fresh install (the fixtures in `rooms_support` write one, so not them)."""
    db = db_session
    room_settings.reset_cache()
    admin = mk_user(db, "admin", role="admin")
    host = mk_user(db, "host")
    hdr_admin, _ = auth_for(db, admin)
    hdr_host, _ = auth_for(db, host)

    def override():
        yield db
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    yield type("C", (), dict(db=db, client=client, admin=hdr_admin, host=hdr_host,
                             host_user=host, admin_user=admin))
    client.close()
    app.dependency_overrides.clear()


# ---- Q4: ON at release ---------------------------------------------------------------
def test_q4_a_fresh_install_has_rooms_on_with_no_settings_row(c):
    assert app_settings.get(c.db, room_settings.KEY_ENABLED) is None
    assert room_settings.get(c.db).enabled is True
    assert room_settings.enabled(c.db) is True
    assert room_settings.RoomSettings().enabled is True


def test_q4_clients_see_rooms_on_and_a_room_can_be_made_without_any_admin_step(c):
    assert c.client.get("/api/client/features").json()["rooms"] == {"enabled": True}
    mf = mk_movie_file(c.db, library=mk_library(c.db))
    r = c.client.post("/api/rooms", headers=c.host, json={"media_file_id": str(mf.id)})
    assert r.status_code in (200, 201), r.text


def test_q4_the_admin_switch_still_turns_rooms_off_and_back_on(c):
    mf = mk_movie_file(c.db, library=mk_library(c.db))
    snap = rooms.create_room(c.db, c.host_user, mf.id)
    off = c.client.put("/api/admin/rooms/settings", headers=c.admin, json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False
    assert c.client.get("/api/client/features").json()["rooms"] == {"enabled": False}
    gone = c.client.get(f"/api/rooms/{snap['room']['id']}", headers=c.host)
    assert (gone.status_code, gone.json()) == (404, {"detail": "feature_disabled"})
    room_settings.reset_cache()
    assert room_settings.get(c.db).enabled is False          # persisted, not just cached
    on = c.client.put("/api/admin/rooms/settings", headers=c.admin, json={"enabled": True})
    assert on.json()["enabled"] is True
    assert c.client.get("/api/client/features").json()["rooms"] == {"enabled": True}


def test_q4_a_stored_value_that_is_not_a_bool_reads_as_off_not_as_the_default(c):
    """Only an ABSENT setting means on. A damaged row is not an invitation."""
    for bad in ({"value": "false"}, {"value": 0}, {"value": None}, {"value": "yes"}):
        app_settings.put(c.db, room_settings.KEY_ENABLED, bad)
        c.db.commit()
        room_settings.reset_cache()
        assert room_settings.get(c.db).enabled is False, bad


def _store_raw(db, value):
    """Write `rooms:enabled` straight into the table, as an admin does with SQL when the
    web Admin is down (bypasses `app_settings.put`, which only writes dicts)."""
    row = db.get(AppSetting, room_settings.KEY_ENABLED)
    if row is None:
        db.add(AppSetting(key=room_settings.KEY_ENABLED, value=value))
    else:
        row.value = value
    db.commit()
    room_settings.reset_cache()


@pytest.mark.parametrize("stored, expected", [
    pytest.param(MISSING, True, id="no-row"),
    pytest.param({"value": True}, True, id="value-true"),
    pytest.param(False, False, id="false"),
    pytest.param("false", False, id="string-false"),
    pytest.param(None, False, id="json-null"),
    pytest.param([], False, id="empty-list"),
    pytest.param({}, False, id="empty-object"),
    pytest.param({"enabled": False}, False, id="wrong-key"),
    pytest.param(0, False, id="zero"),
    pytest.param({"value": False}, False, id="value-false"),
    pytest.param({"value": 1}, False, id="value-one-is-not-true"),
    pytest.param({"value": True, "extra": 1}, False, id="value-true-plus-extra-key"),
    pytest.param(True, False, id="bare-true"),
])
def test_q4_1_only_a_missing_row_or_exactly_value_true_is_on(c, stored, expected):
    """Sentinel Q4-1: an admin off written as raw SQL must never read ON. A missing row is
    ON; any stored row other than exactly {"value": true} is OFF, whatever its JSON type."""
    if stored is not MISSING:
        _store_raw(c.db, stored)
    assert room_settings.get(c.db).enabled is expected
    assert room_settings.enabled(c.db) is expected
    assert c.client.get("/api/client/features").json()["rooms"] == {"enabled": expected}


def test_q4_1_admin_off_then_raw_damage_never_turns_rooms_on(c):
    off = c.client.put("/api/admin/rooms/settings", headers=c.admin, json={"enabled": False})
    assert off.status_code == 200
    for bad in (False, "false", None, [], {}, {"enabled": False}, 0):
        _store_raw(c.db, bad)
        assert room_settings.get(c.db).enabled is False, bad


def test_q4_features_endpoint_reads_off_when_the_database_cannot_answer(monkeypatch):
    """The default is ON, but 'cannot tell' still reads as off for the public
    features endpoint (it must never promise rooms it cannot check)."""
    import app.db as dbmod

    def boom():
        raise RuntimeError("db down")
    room_settings.reset_cache()
    monkeypatch.setattr(dbmod, "db_session", boom)
    assert room_settings.enabled_for_features() is False


def test_q4_no_migration_writes_the_enabled_row():
    """The default is code, not data: a migration that seeded `rooms:enabled` would
    make 'ON at release' a row an admin cannot tell from their own choice."""
    for p in (APP_DIR.parent / "alembic" / "versions").glob("00[3-9][0-9]_*.py"):
        assert "rooms:enabled" not in p.read_text(encoding="utf-8"), p.name
