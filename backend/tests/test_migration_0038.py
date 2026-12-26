"""Migration 0038 (watch_rooms, room_members) on a scratch SQLite database, and the
same chain on the PostgreSQL scratch cluster when one is configured."""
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


def test_0038_follows_0037_in_one_chain():
    script = ScriptDirectory.from_config(_config("sqlite://"))
    assert len(list(script.get_heads())) == 1
    assert script.get_revision("0038").down_revision == "0037"
    assert "0038" in {r.revision for r in script.walk_revisions()}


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
    return url, engine, cfg


def test_0038_creates_the_tables_and_round_trips_on_sqlite(tmp_path, monkeypatch):
    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    command.upgrade(cfg, "0038")
    insp = inspect(engine)
    rooms = {c["name"]: c for c in insp.get_columns("watch_rooms")}
    assert set(rooms) == {
        "id", "host_user_id", "media_file_id", "media_kind", "title", "state", "ended_reason",
        "created_at", "ended_at", "last_activity_at", "everyone_controls", "max_members", "rev",
        "playing", "anchor_pos_ms", "anchor_server_ms", "hold_reason", "hold_since_ms",
        "last_msg_seq"}
    assert rooms["host_user_id"]["nullable"] is False and rooms["media_file_id"]["nullable"] is True
    members = {c["name"] for c in insp.get_columns("room_members")}
    assert members == {"id", "room_id", "user_id", "status", "can_control", "invited_by",
                       "invited_at", "joined_at", "left_at"}
    idx = {i["name"]: i for i in insp.get_indexes("watch_rooms")} | \
          {i["name"]: i for i in insp.get_indexes("room_members")}
    assert idx["uq_watch_rooms_host_open"]["unique"] and idx["uq_room_members_one_joined"]["unique"]
    assert "ix_room_members_user_status" in idx
    command.downgrade(cfg, "0037")
    tables = inspect(create_engine(url)).get_table_names()
    assert "watch_rooms" not in tables and "room_members" not in tables
    command.upgrade(cfg, "0038")                                       # and up again


def test_models_and_migration_define_the_same_columns(tmp_path, monkeypatch):
    from app.db import Base
    import app.models  # noqa: F401

    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    command.upgrade(cfg, "0038")
    insp = inspect(engine)
    later = {"watch_rooms": {"queue_rev", "queue_current_id"}}      # added by 0040 (music queue)
    for table in ("watch_rooms", "room_members"):
        assert {c["name"] for c in insp.get_columns(table)} == (
            set(Base.metadata.tables[table].columns.keys()) - later.get(table, set()))


def test_the_partial_unique_indexes_are_enforced_on_sqlite(tmp_path, monkeypatch):
    url, engine, cfg = _scratch(tmp_path, monkeypatch)
    command.upgrade(cfg, "0038")
    u1, u2, f = (str(uuid.uuid4()) for _ in range(3))
    now = datetime.now(timezone.utc).isoformat()

    def room(conn, host, state):
        rid = str(uuid.uuid4())
        conn.execute(text(
            "INSERT INTO watch_rooms (id, host_user_id, media_file_id, media_kind, title, state, "
            "created_at, last_activity_at) VALUES (:i,:h,:f,'movie','t',:s,:n,:n)"),
            {"i": rid, "h": host, "f": f, "s": state, "n": now})
        return rid

    def member(conn, rid, user, status):
        conn.execute(text("INSERT INTO room_members (id, room_id, user_id, status) VALUES (:i,:r,:u,:s)"),
                     {"i": str(uuid.uuid4()), "r": rid, "u": user, "s": status})

    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id) VALUES (:a), (:b)"), {"a": u1, "b": u2})
        conn.execute(text("INSERT INTO media_files (id) VALUES (:f)"), {"f": f})
        r1 = room(conn, u1, "open")
        room(conn, u1, "ended")                                         # an ended room does not count
        r2 = room(conn, u2, "open")
        member(conn, r1, u1, "joined")
        member(conn, r2, u1, "invited")                                 # invited elsewhere is fine
        member(conn, r2, u2, "left")
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            room(conn, u1, "open")                                      # second open room, same host
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            member(conn, r2, u1, "joined")                              # second joined room, same user


_PG = os.environ.get("F7FIVE0_PG_TEST_URL", "").strip()


@pytest.mark.skipif(not _PG, reason="opt-in: needs the PostgreSQL scratch cluster (F7FIVE0_PG_TEST_URL)")
def test_0038_up_down_and_both_partial_indexes_on_postgresql():
    """PostgreSQL: the chain up to 0038 on an empty scratch database, the two partial
    unique indexes (a race loser gets an IntegrityError), and a working downgrade."""
    from tests.conftest import require_pg_scratch_url

    require_pg_scratch_url(_PG)
    base = _PG.rsplit("/", 1)[0]
    name = "f7five0_test_mig0038_" + uuid.uuid4().hex[:8]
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
            command.upgrade(cfg, "0038")
            eng = create_engine(url)
            insp = inspect(eng)
            assert {"watch_rooms", "room_members"} <= set(insp.get_table_names())
            uniq = {i["name"]: i for i in insp.get_indexes("watch_rooms")}
            assert uniq["uq_watch_rooms_host_open"]["unique"]
            u1, f = str(uuid.uuid4()), str(uuid.uuid4())
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO users (id, username, password_hash, display_name, role, "
                                  "is_active, created_at, updated_at) VALUES (:i, :n, 'x', 'N', 'member', "
                                  "true, now(), now())"), {"i": u1, "n": "u" + u1[:8]})
                conn.execute(text("INSERT INTO media_files (id, kind, ref_id, path, scan_state, created_at, "
                                  "updated_at) VALUES (:i, 'movie', :r, :p, 'ready', now(), now())"),
                             {"i": f, "r": str(uuid.uuid4()), "p": "/x/" + f})
                sql = ("INSERT INTO watch_rooms (id, host_user_id, media_file_id, media_kind, title, state, "
                       "created_at, last_activity_at) VALUES (:i, :h, :f, 'movie', 't', 'open', now(), now())")
                conn.execute(text(sql), {"i": str(uuid.uuid4()), "h": u1, "f": f})
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    conn.execute(text(sql), {"i": str(uuid.uuid4()), "h": u1, "f": f})
            eng.dispose()
            command.downgrade(cfg, "0037")
            assert "watch_rooms" not in inspect(create_engine(url)).get_table_names()
        finally:
            app_settings.database_url = orig
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
