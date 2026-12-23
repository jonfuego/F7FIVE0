"""Migration 0035 (track_audio_analysis failure_count / failed_at) on a scratch SQLite database."""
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


def test_0035_follows_0034_in_one_chain():
    script = ScriptDirectory.from_config(_config("sqlite://"))
    assert len(list(script.get_heads())) == 1
    assert script.get_revision("0035").down_revision == "0034"


def test_0035_adds_the_failure_columns_old_rows_start_clean_and_it_round_trips(tmp_path, monkeypatch):
    from app.config import settings as app_settings

    url = f"sqlite:///{tmp_path / 'scratch.db'}"
    monkeypatch.setattr(app_settings, "database_url", url)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE track_audio_analysis (id CHAR(36) PRIMARY KEY, track_id CHAR(36),"
            " analyzed_at TIMESTAMP)"
        ))
        conn.execute(text("INSERT INTO track_audio_analysis VALUES (:i, :t, NULL)"),
                     {"i": str(uuid.uuid4()), "t": str(uuid.uuid4())})

    cfg = _config(url)
    command.stamp(cfg, "0034")
    command.upgrade(cfg, "0035")

    cols = {c["name"]: c for c in inspect(engine).get_columns("track_audio_analysis")}
    assert cols["failure_count"]["nullable"] is False
    assert cols["failed_at"]["nullable"] is True
    with engine.begin() as conn:
        row = conn.execute(text("SELECT failure_count, failed_at FROM track_audio_analysis")).one()
    assert row[0] == 0 and row[1] is None, "nothing is failed until it fails again"

    command.downgrade(cfg, "-1")
    names = {c["name"] for c in inspect(engine).get_columns("track_audio_analysis")}
    assert "failure_count" not in names and "failed_at" not in names
    engine.dispose()
