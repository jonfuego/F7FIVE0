"""Migration 0037 (notifications table) on a scratch SQLite database."""
from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

_ALEMBIC_DIR = Path(__file__).resolve().parent.parent / "alembic"


def _config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(_ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_0037_follows_0036_in_one_chain():
    script = ScriptDirectory.from_config(_config("sqlite://"))
    assert len(list(script.get_heads())) == 1
    assert script.get_revision("0037").down_revision == "0036"


def test_0037_creates_notifications_and_round_trips(tmp_path, monkeypatch):
    from app.config import settings as app_settings

    url = f"sqlite:///{tmp_path / 'scratch.db'}"
    monkeypatch.setattr(app_settings, "database_url", url)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (id CHAR(36) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE requests (id CHAR(36) PRIMARY KEY)"))
    cfg = _config(url)
    command.stamp(cfg, "0036")
    command.upgrade(cfg, "0037")
    cols = {c["name"]: c for c in inspect(engine).get_columns("notifications")}
    assert set(cols) == {"id", "user_id", "kind", "title", "body", "request_id",
                         "created_at", "read_at"}
    assert cols["user_id"]["nullable"] is False and cols["read_at"]["nullable"] is True
    assert "ix_notifications_user_read" in {i["name"] for i in inspect(engine).get_indexes("notifications")}
    command.downgrade(cfg, "0036")
    assert "notifications" not in inspect(create_engine(url)).get_table_names()
