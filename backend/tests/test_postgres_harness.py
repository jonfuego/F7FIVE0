"""The suite can run on PostgreSQL, and a PostgreSQL run really is one.

`DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:55433/<throwaway>` runs the whole suite on a
throwaway cluster (see `_postgres_engine` in conftest.py). These tests are on in both runs: on SQLite
they check the fixtures keep their old shape, on PostgreSQL they check that the tests above really
talk to PostgreSQL and that a second pool sees only what was committed.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.config import settings
from app.models.user import User


def test_the_suite_engine_is_the_database_the_url_names(engine):
    assert engine.dialect.name == ("postgresql" if settings.database_url.startswith("postgresql") else "sqlite")


def test_the_suite_never_runs_on_a_database_named_f7five0(engine):
    assert (engine.url.database or "").lower() != "f7five0"


@pytest.mark.skipif(not settings.database_url.startswith("postgresql"), reason="PostgreSQL run only")
def test_a_private_pool_sees_only_committed_rows_and_the_wipe_clears_them(engine, db_session):
    from tests.conftest import private_pg_engine, wipe_all_tables

    other = private_pg_engine(engine)
    try:
        user = User(username=f"u-{uuid.uuid4().hex[:8]}", display_name="U", password_hash="x", role="member", is_active=True)
        db_session.add(user)
        db_session.flush()

        def seen() -> int:
            with other.connect() as conn:
                return conn.scalar(select(func.count()).select_from(User.__table__).where(User.__table__.c.id == user.id))

        assert seen() == 0, "an uncommitted row is invisible to a second connection"
        db_session.commit()
        assert seen() == 1
        wipe_all_tables(other)
        assert seen() == 0
    finally:
        other.dispose()


@pytest.mark.skipif(not settings.database_url.startswith("postgresql"), reason="PostgreSQL run only")
def test_the_postgres_run_starts_with_no_migration_seed_rows(engine, db_session):
    assert db_session.scalar(select(func.count()).select_from(User.__table__)) == 0
