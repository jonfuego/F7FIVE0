"""Migration 0036 (requests.approved_at) on a scratch SQLite database."""
from __future__ import annotations

import uuid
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


def test_0036_follows_0035_in_one_chain():
    script = ScriptDirectory.from_config(_config("sqlite://"))
    assert len(list(script.get_heads())) == 1
    assert script.get_revision("0036").down_revision == "0035"


def test_0036_adds_approved_at_stamps_approved_rows_with_the_upgrade_time_and_round_trips(
        tmp_path, monkeypatch):
    from app.config import settings as app_settings

    url = f"sqlite:///{tmp_path / 'scratch.db'}"
    monkeypatch.setattr(app_settings, "database_url", url)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE requests (id CHAR(36) PRIMARY KEY, status VARCHAR(16),"
            " created_at TIMESTAMP DEFAULT '2020-01-01 00:00:00')"
        ))
        for status in ("pending", "approved", "available", "denied"):
            conn.execute(text("INSERT INTO requests (id, status) VALUES (:i, :s)"),
                         {"i": str(uuid.uuid4()), "s": status})

    cfg = _config(url)
    command.stamp(cfg, "0035")
    command.upgrade(cfg, "0036")

    cols = {c["name"]: c for c in inspect(engine).get_columns("requests")}
    assert cols["approved_at"]["nullable"] is True
    with engine.begin() as conn:
        got = dict(conn.execute(text("SELECT status, approved_at FROM requests")).all())
    # An old approved row was approved some time ago we cannot know: it starts its
    # three days at the upgrade, never flagged stuck on day one.
    assert got["approved"] is not None and str(got["approved"]) > "2026"
    assert got["pending"] is None and got["denied"] is None and got["available"] is None

    command.downgrade(cfg, "0035")
    assert "approved_at" not in {c["name"] for c in inspect(create_engine(url)).get_columns("requests")}
