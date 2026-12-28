"""Migration 0040 (music room queue) on a scratch SQLite database, and the same chain on
the PostgreSQL scratch cluster when one is configured."""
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


def test_0040_follows_0039_and_is_the_single_head():
    script = ScriptDirectory.from_config(_config("sqlite://"))
    assert len(list(script.get_heads())) == 1
    assert script.get_revision("0040").down_revision == "0039"
    assert script.get_current_head() == "0040"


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
    command.upgrade(cfg, "0039")
    return url, engine, cfg


def test_0040_adds_the_queue_and_round_trips_on_sqlite(tmp_path, monkeypatch):
    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    command.upgrade(cfg, "0040")
    insp = inspect(engine)
    cols = {c["name"]: c for c in insp.get_columns("room_queue_items")}
    assert set(cols) == {"id", "room_id", "position", "media_file_id", "added_by", "added_at"}
    assert cols["media_file_id"]["nullable"] is True and cols["position"]["nullable"] is False
    uniq = {tuple(u["column_names"]) for u in insp.get_unique_constraints("room_queue_items")}
    assert ("room_id", "position") in uniq
    fks = {fk["constrained_columns"][0]: fk for fk in insp.get_foreign_keys("room_queue_items")}
    assert fks["room_id"]["options"].get("ondelete") == "CASCADE"
    assert fks["media_file_id"]["options"].get("ondelete") == "SET NULL"
    assert fks["added_by"]["options"].get("ondelete") == "SET NULL"
    room = {c["name"]: c for c in insp.get_columns("watch_rooms")}
    assert room["queue_rev"]["nullable"] is False and room["queue_current_id"]["nullable"] is True
    command.downgrade(cfg, "0039")
    after = inspect(create_engine(url))
    assert "room_queue_items" not in after.get_table_names()
    assert {"queue_rev", "queue_current_id"}.isdisjoint(c["name"] for c in after.get_columns("watch_rooms"))
    assert "room_messages" in after.get_table_names()
    command.upgrade(cfg, "0040")                                       # and up again


def test_models_and_migration_define_the_same_columns(tmp_path, monkeypatch):
    from app.db import Base
    import app.models  # noqa: F401

    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    command.upgrade(cfg, "0040")
    insp = inspect(engine)
    for table in ("watch_rooms", "room_queue_items"):
        assert {c["name"] for c in insp.get_columns(table)} == set(Base.metadata.tables[table].columns.keys())


def test_existing_room_rows_get_queue_defaults_and_the_position_is_unique(tmp_path, monkeypatch):
    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc).isoformat()
    rid, uid = str(uuid.uuid4()), str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id) VALUES (:u)"), {"u": uid})
        conn.execute(text(
            "INSERT INTO watch_rooms (id, host_user_id, media_kind, title, created_at, last_activity_at) "
            "VALUES (:i, :u, 'track', 't', :n, :n)"), {"i": rid, "u": uid, "n": now})
    command.upgrade(cfg, "0040")
    with engine.begin() as conn:
        row = conn.execute(text("SELECT queue_rev, queue_current_id FROM watch_rooms")).one()
        assert tuple(row) == (0, None)
        conn.execute(text("INSERT INTO room_queue_items (id, room_id, position, added_at) "
                          "VALUES (:i, :r, 0, :n)"), {"i": str(uuid.uuid4()), "r": rid, "n": now})
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO room_queue_items (id, room_id, position, added_at) "
                              "VALUES (:i, :r, 0, :n)"), {"i": str(uuid.uuid4()), "r": rid, "n": now})


_PG = os.environ.get("F7FIVE0_PG_TEST_URL", "").strip()


@pytest.mark.skipif(not _PG, reason="opt-in: needs the PostgreSQL scratch cluster (F7FIVE0_PG_TEST_URL)")
def test_0040_up_down_cascade_set_null_and_unique_on_postgresql():
    from tests.conftest import require_pg_scratch_url

    require_pg_scratch_url(_PG)
    base = _PG.rsplit("/", 1)[0]
    name = "f7five0_test_mig0040_" + uuid.uuid4().hex[:8]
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
            command.upgrade(cfg, "0040")
            eng = create_engine(url)
            u1, f, rid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO users (id, username, password_hash, display_name, role, "
                                  "is_active, created_at, updated_at) VALUES (:i, :n, 'x', 'N', 'member', "
                                  "true, now(), now())"), {"i": u1, "n": "u" + u1[:8]})
                conn.execute(text("INSERT INTO media_files (id, kind, ref_id, path, scan_state, created_at, "
                                  "updated_at) VALUES (:i, 'track', :r, :p, 'ready', now(), now())"),
                             {"i": f, "r": str(uuid.uuid4()), "p": "/x/" + f})
                conn.execute(text(
                    "INSERT INTO watch_rooms (id, host_user_id, media_file_id, media_kind, title, state, "
                    "created_at, last_activity_at) VALUES (:i,:h,:f,'track','t','open',:n,:n)"),
                    {"i": rid, "h": u1, "f": f, "n": now})
                assert conn.execute(text("SELECT queue_rev FROM watch_rooms")).scalar() == 0
                for pos in (0, 1):
                    conn.execute(text("INSERT INTO room_queue_items (id, room_id, position, media_file_id, "
                                      "added_by, added_at) VALUES (:i,:r,:p,:f,:u,:n)"),
                                 {"i": str(uuid.uuid4()), "r": rid, "p": pos, "f": f, "u": u1, "n": now})
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    conn.execute(text("INSERT INTO room_queue_items (id, room_id, position, added_at) "
                                      "VALUES (:i,:r,1,:n)"), {"i": str(uuid.uuid4()), "r": rid, "n": now})
            with eng.begin() as conn:                          # file gone: items stay, file ref NULL
                conn.execute(text("UPDATE watch_rooms SET media_file_id = NULL"))
                conn.execute(text("DELETE FROM media_files WHERE id = :f"), {"f": f})
                assert conn.execute(text("SELECT count(*) FROM room_queue_items "
                                         "WHERE media_file_id IS NULL")).scalar() == 2
            with eng.begin() as conn:                          # host cascade took the room and its queue
                conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": u1})
                assert conn.execute(text("SELECT count(*) FROM room_queue_items")).scalar() == 0
            eng.dispose()
            command.downgrade(cfg, "0039")
            after = inspect(create_engine(url))
            assert "room_queue_items" not in after.get_table_names()
            assert "queue_rev" not in {c["name"] for c in after.get_columns("watch_rooms")}
            assert "room_messages" in after.get_table_names()
        finally:
            app_settings.database_url = orig
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
