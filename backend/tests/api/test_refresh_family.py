"""Refresh-token reuse ends the affected sign-in's chain, not every session.

A sign-in is a family: the login row and every rotation or grace successor of
it share `sessions.family_id`. Reuse of a spent token revokes the active
sessions of that family only. A row from before migration 0034 has no family,
so for it the old answer stays (every active session of the user).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.api import deps
from app.db import get_db
from app.main import app
from app.models.user import Session as UserSession, User, UserRole
from app.services.security import hash_password, hash_refresh_token

PASSWORD = "hunter2password"


@pytest.fixture(autouse=True)
def _clean_cache():
    deps._session_cache.clear()
    yield
    deps._session_cache.clear()


@pytest.fixture()
def api(db_session):
    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)
    try:
        yield client, db_session
    finally:
        client.close()
        app.dependency_overrides.clear()


def _user(db, name="family-user"):
    u = User(username=name, display_name=name, password_hash=hash_password(PASSWORD),
             role=UserRole.member, is_active=True)
    db.add(u)
    db.commit()
    return u


def _login(client, device, name="family-user", client_type="native"):
    r = client.post("/api/auth/login", json={
        "username": name, "password": PASSWORD, "client_type": client_type,
        "device_name": device, "platform": "android", "client_version": "1.0.0",
    })
    assert r.status_code == 200, r.text
    return r.json()


def _refresh(client, tokens):
    return client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})


def _me(client, tokens):
    return client.get("/api/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})


def _row(db, tokens):
    db.expire_all()
    return db.scalar(select(UserSession).where(
        UserSession.refresh_token_hash == hash_refresh_token(tokens["refresh_token"])))


def _rows(db, user):
    db.expire_all()
    return list(db.scalars(select(UserSession).where(UserSession.user_id == user.id)))


def _age_rotation(db, tokens, seconds):
    """Pretend the token was spent `seconds` ago (a real replay arrives later)."""
    row = _row(db, tokens)
    db.execute(update(UserSession).where(UserSession.id == row.id)
               .values(rotated_at=datetime.now(timezone.utc) - timedelta(seconds=seconds)))
    db.commit()
    deps._session_cache.clear()


def test_a_login_starts_a_family_of_its_own(api):
    client, db = api
    user = _user(db)
    phone, web = _login(client, "Pixel"), _login(client, "node", client_type="browser")
    a, b = _row(db, phone), _row(db, web)
    assert a.family_id == a.id and b.family_id == b.id
    assert a.family_id != b.family_id
    assert len(_rows(db, user)) == 2


def test_rotation_and_grace_successors_keep_the_family(api):
    client, db = api
    _user(db)
    first = _login(client, "Pixel")
    family = _row(db, first).family_id
    second = _refresh(client, first).json()
    assert _row(db, second).family_id == family
    grace = _refresh(client, first)
    assert grace.status_code == 200, grace.text
    assert _row(db, grace.json()).family_id == family


def test_reuse_ends_the_phone_chain_and_leaves_the_web_session(api):
    client, db = api
    _user(db)
    phone = _login(client, "Pixel")
    web = _login(client, "node", client_type="browser")
    assert _me(client, web).status_code == 200  # cached as active
    phone2 = _refresh(client, phone).json()
    assert _refresh(client, phone).status_code == 200  # the one grace use
    _age_rotation(db, phone, 300)  # a replay long after the rotation

    reuse = _refresh(client, phone)
    assert reuse.status_code == 401 and reuse.json()["detail"] == "refresh_token_revoked"

    # The phone's whole chain is gone, including the successor it was handed.
    assert _me(client, phone2).status_code == 401
    assert _refresh(client, phone2).status_code == 401
    # The web session is a different sign-in and keeps working.
    assert _me(client, web).status_code == 200
    again = _refresh(client, web)
    assert again.status_code == 200, again.text


def test_reuse_revokes_every_active_row_of_the_family_and_nothing_else(api):
    client, db = api
    user = _user(db)
    phone = _login(client, "Pixel")
    other_phone = _login(client, "Tablet")  # same user, same client type, another sign-in
    phone2 = _refresh(client, phone).json()
    grace = _refresh(client, phone).json()  # a second live successor of the same family
    _age_rotation(db, phone, 300)
    assert _refresh(client, phone).status_code == 401

    family = _row(db, phone).family_id
    mine = [r for r in _rows(db, user) if r.family_id == family]
    assert len(mine) == 3 and all(r.revoked_at is not None for r in mine)
    assert _row(db, phone2).revoked_at is not None and _row(db, grace).revoked_at is not None
    assert _row(db, other_phone).revoked_at is None


def test_a_row_without_a_family_keeps_the_old_answer(api):
    client, db = api
    user = _user(db)
    legacy = _login(client, "Pixel")
    other = _login(client, "node", client_type="browser")
    # A session row written before migration 0034 has no family.
    db.execute(update(UserSession).where(UserSession.user_id == user.id).values(family_id=None))
    db.commit()
    _refresh(client, legacy)
    _age_rotation(db, legacy, 300)
    reuse = _refresh(client, legacy)
    assert reuse.status_code == 401
    assert all(r.revoked_at is not None for r in _rows(db, user)), "chain unknown: end every session"
    assert _me(client, other).status_code == 401


def test_a_legacy_row_hands_its_successor_a_family(api):
    client, db = api
    user = _user(db)
    legacy = _login(client, "Pixel")
    db.execute(update(UserSession).where(UserSession.user_id == user.id).values(family_id=None))
    db.commit()
    successor = _refresh(client, legacy).json()
    assert _row(db, successor).family_id == _row(db, legacy).id


# ---------------------------------------------------------------------------
# Races: a duplicate right behind a rotation is not a replay
# ---------------------------------------------------------------------------
def test_duplicates_right_behind_a_rotation_revoke_nothing(api):
    """Two tabs, a retry and a duplicate request: the same token three times in
    a row. The first rotates, the second takes the grace use, the third used to
    end the session; it is now answered 409 and everything stays alive."""
    client, db = api
    user = _user(db)
    web = _login(client, "node", client_type="browser")
    other = _login(client, "Pixel")
    winner = _refresh(client, web)
    assert winner.status_code == 200
    grace = _refresh(client, web)
    assert grace.status_code == 200
    third = _refresh(client, web)
    assert third.status_code == 409 and third.json()["detail"] == "refresh_in_progress"
    assert third.headers["retry-after"] == "1"

    rows = _rows(db, user)
    assert [r.revoked_at is None for r in rows].count(True) == 3, "winner, grace successor, other device"
    assert _me(client, winner.json()).status_code == 200
    assert _me(client, other).status_code == 200
    # The client's retry, with the token the winner handed out, goes through.
    assert _refresh(client, winner.json()).status_code == 200


def test_the_same_duplicates_after_the_window_are_reuse(api):
    client, db = api
    user = _user(db)
    web = _login(client, "node", client_type="browser")
    other = _login(client, "Pixel")
    winner = _refresh(client, web).json()
    _refresh(client, web)  # the one grace use
    _age_rotation(db, web, 11)  # just past REFRESH_RACE_SECONDS
    reuse = _refresh(client, web)
    assert reuse.status_code == 401 and reuse.json()["detail"] == "refresh_token_revoked"
    assert _me(client, winner).status_code == 401
    assert _me(client, other).status_code == 200


def test_the_window_edge_is_ten_seconds(api):
    from app.api.auth import REFRESH_RACE_SECONDS

    assert REFRESH_RACE_SECONDS == 10
