"""Migration 0039 (room_messages) on a scratch SQLite database, and the same chain
on the PostgreSQL scratch cluster when one is configured."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

_ALEMBIC_DIR = Path(__file__).resolve().parent.parent / "alembic"


def _config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(_ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def test_0039_follows_0038_and_is_the_single_head():
    script = ScriptDirectory.from_config(_config("sqlite://"))
    assert len(list(script.get_heads())) == 1
    assert script.get_revision("0039").down_revision == "0038"
    assert script.get_current_head() == "0040"          # 0040 (music queue) follows it


def _scratch(tmp_path, monkeypatch):
    from app.config import settings as app_settings

    url = f"sqlite:///{tmp_path / 'scratch.db'}"
    monkeypatch.setattr(app_settings, "database_url", url)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id CHAR(36) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE media_files (id CHAR(36) PRIMARY KEY)"))
    cfg = _config(url)
    command.stamp(cfg, "0037")
    command.upgrade(cfg, "0038")
    return url, engine, cfg


def test_0039_creates_room_messages_and_round_trips_on_sqlite(tmp_path, monkeypatch):
    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    command.upgrade(cfg, "0039")
    insp = inspect(engine)
    cols = {c["name"]: c for c in insp.get_columns("room_messages")}
    assert set(cols) == {"id", "room_id", "seq", "user_id", "body", "created_at",
                         "deleted_at", "deleted_by"}
    assert cols["user_id"]["nullable"] is True and cols["seq"]["nullable"] is False
    uniq = {tuple(u["column_names"]) for u in insp.get_unique_constraints("room_messages")}
    assert ("room_id", "seq") in uniq
    fks = {fk["constrained_columns"][0]: fk for fk in insp.get_foreign_keys("room_messages")}
    assert fks["room_id"]["options"].get("ondelete") == "CASCADE"
    assert fks["user_id"]["options"].get("ondelete") == "SET NULL"
    assert fks["deleted_by"]["options"].get("ondelete") == "SET NULL"
    command.downgrade(cfg, "0038")
    assert "room_messages" not in inspect(create_engine(url)).get_table_names()
    assert "watch_rooms" in inspect(create_engine(url)).get_table_names()
    command.upgrade(cfg, "0039")                                       # and up again


def test_models_and_migration_define_the_same_columns(tmp_path, monkeypatch):
    from app.db import Base
    import app.models  # noqa: F401

    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    command.upgrade(cfg, "0039")
    insp = inspect(engine)
    assert {c["name"] for c in insp.get_columns("room_messages")} == \
        set(Base.metadata.tables["room_messages"].columns.keys())


def _room(conn, f, u):
    rid = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(text(
        "INSERT INTO watch_rooms (id, host_user_id, media_file_id, media_kind, title, state, "
        "created_at, last_activity_at) VALUES (:i,:h,:f,'movie','t','open',:n,:n)"),
        {"i": rid, "h": u, "f": f, "n": now})
    return rid


def _msg(conn, rid, seq, body="hi", user=None):
    conn.execute(text("INSERT INTO room_messages (id, room_id, seq, user_id, body, created_at) "
                      "VALUES (:i,:r,:s,:u,:b,:n)"),
                 {"i": str(uuid.uuid4()), "r": rid, "s": seq, "u": user, "b": body,
                  "n": datetime.now(timezone.utc).isoformat()})


def test_unique_seq_and_the_2000_char_check_on_sqlite(tmp_path, monkeypatch):
    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    command.upgrade(cfg, "0039")
    u, f = str(uuid.uuid4()), str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id) VALUES (:u)"), {"u": u})
        conn.execute(text("INSERT INTO media_files (id) VALUES (:f)"), {"f": f})
        rid = _room(conn, f, u)
        _msg(conn, rid, 1)
        _msg(conn, rid, 2, "x" * 2000)
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _msg(conn, rid, 1)                                     # same seq twice
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _msg(conn, rid, 3, "x" * 2001)                         # past the CHECK


_PG = os.environ.get("F7FIVE0_PG_TEST_URL", "").strip()


@pytest.mark.skipif(not _PG, reason="opt-in: needs the PostgreSQL scratch cluster (F7FIVE0_PG_TEST_URL)")
def test_0039_up_down_cascade_and_check_on_postgresql():
    from tests.conftest import require_pg_scratch_url

    require_pg_scratch_url(_PG)
    base = _PG.rsplit("/", 1)[0]
    name = "f7five0_test_mig0039_" + uuid.uuid4().hex[:8]
    admin = create_engine(base + "/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    url = f"{base}/{name}"
    try:
        from app.config import settings as app_settings
        orig = app_settings.database_url
        app_settings.database_url = url
        try:
            cfg = _config(url)
            command.upgrade(cfg, "0039")
            eng = create_engine(url)
            u1, f = str(uuid.uuid4()), str(uuid.uuid4())
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO users (id, username, password_hash, display_name, role, "
                                  "is_active, created_at, updated_at) VALUES (:i, :n, 'x', 'N', 'member', "
                                  "true, now(), now())"), {"i": u1, "n": "u" + u1[:8]})
                conn.execute(text("INSERT INTO media_files (id, kind, ref_id, path, scan_state, created_at, "
                                  "updated_at) VALUES (:i, 'movie', :r, :p, 'ready', now(), now())"),
                             {"i": f, "r": str(uuid.uuid4()), "p": "/x/" + f})
                rid = _room(conn, f, u1)
                _msg(conn, rid, 1, user=u1)
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    _msg(conn, rid, 1)
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    _msg(conn, rid, 2, "x" * 2001)
            with eng.begin() as conn:
                conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": u1})
            with eng.begin() as conn:                              # host cascade took room and chat
                assert conn.execute(text("SELECT count(*) FROM room_messages")).scalar() == 0
            eng.dispose()
            command.downgrade(cfg, "0038")
            assert "room_messages" not in inspect(create_engine(url)).get_table_names()
        finally:
            app_settings.database_url = orig
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
