"""Migration 0034 (sessions.family_id) on a scratch SQLite database."""
from __future__ import annotations

import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

_BACKEND = Path(__file__).resolve().parent.parent
_ALEMBIC_DIR = _BACKEND / "alembic"


def _config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(_ALEMBIC_DIR))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_0034_is_in_a_single_chain():
    script = ScriptDirectory.from_config(_config("sqlite://"))
    heads = list(script.get_heads())
    assert len(heads) == 1
    assert "0034" in {r.revision for r in script.walk_revisions()}


def test_0034_adds_a_nullable_indexed_family_id_and_round_trips(tmp_path, monkeypatch):
    from app.config import settings as app_settings

    url = f"sqlite:///{tmp_path / 'scratch.db'}"
    monkeypatch.setattr(app_settings, "database_url", url)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE sessions (id CHAR(36) PRIMARY KEY, user_id CHAR(36),"
            " refresh_token_hash TEXT)"
        ))
        # A row written before the migration.
        conn.execute(text("INSERT INTO sessions VALUES (:i, :u, 'h')"),
                     {"i": str(uuid.uuid4()), "u": str(uuid.uuid4())})

    cfg = _config(url)
    command.stamp(cfg, "0033")
    command.upgrade(cfg, "0034")

    insp = inspect(engine)
    cols = {c["name"]: c for c in insp.get_columns("sessions")}
    assert "family_id" in cols and cols["family_id"]["nullable"] is True
    assert any(ix["column_names"] == ["family_id"] for ix in insp.get_indexes("sessions"))
    with engine.begin() as conn:
        assert conn.execute(text("SELECT family_id FROM sessions")).scalar() is None, \
            "old rows keep NULL: their chain was never stored"

    command.downgrade(cfg, "-1")
    assert "family_id" not in {c["name"] for c in inspect(engine).get_columns("sessions")}
    engine.dispose()
