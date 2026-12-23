"""F7FIVE0_PG_TEST_URL (test_pg_concurrency.py, test_migration_pg_upgrade.py) is held to the
same gate as the suite's DATABASE_URL: explicit opt-in, 127.0.0.1:55433, a test-only database
name, no query string, a PostgreSQL URL. Before this, only the exact name "f7five0" was refused.
"""
import os
import subprocess
import sys

import pytest

OPT_IN = "I_ACCEPT_DESTRUCTIVE_TEST_DB"
GOOD = "postgresql+psycopg://postgres@127.0.0.1:55433/f7five0_test_sectest"


@pytest.fixture()
def opted_in(monkeypatch):
    monkeypatch.setenv("F7FIVE0_TEST_DB_WRITE", OPT_IN)


def test_a_scratch_url_on_the_throwaway_cluster_passes(opted_in):
    from tests.conftest import require_pg_scratch_url

    require_pg_scratch_url(GOOD)


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://postgres@127.0.0.1:55433/some_other_db",                     # not a test name
    "postgresql+psycopg://postgres@127.0.0.1:55433/f7five0",                           # the live name
    "postgresql+psycopg://postgres@127.0.0.1:55433/f7five0_sectest",                   # the old doc example
    "postgresql+psycopg://postgres@localhost:55433/f7five0_test_sectest",              # not 127.0.0.1
    "postgresql+psycopg://postgres@10.0.0.5:55433/f7five0_test_sectest",               # not loopback
    "postgresql+psycopg://postgres@127.0.0.1:55432/f7five0_test_sectest",              # not the throwaway port
    "postgresql+psycopg://postgres@127.0.0.1:5432/f7five0_test_sectest",               # the dev cluster port
    "postgresql+psycopg://postgres@127.0.0.1:55433/f7five0_test_sectest?dbname=f7five0",
    "postgresql+psycopg://postgres@127.0.0.1:55433/f7five0_test_sectest?host=db.example.com",
    "postgresql+psycopg://postgres@127.0.0.1:55433/f7five0_test_sectest?port=5432",
    "sqlite:///:memory:",                                                              # not PostgreSQL
    "sqlite:////tmp/scratch.db",
])
def test_a_url_outside_the_gate_is_refused_even_with_the_opt_in(opted_in, url):
    from tests.conftest import require_pg_scratch_url

    with pytest.raises(RuntimeError, match="unsafe test DATABASE_URL"):
        require_pg_scratch_url(url)


def test_the_opt_in_is_required(monkeypatch):
    from tests.conftest import require_pg_scratch_url

    monkeypatch.delenv("F7FIVE0_TEST_DB_WRITE", raising=False)
    with pytest.raises(RuntimeError, match="unsafe test DATABASE_URL"):
        require_pg_scratch_url(GOOD)
    monkeypatch.setenv("F7FIVE0_TEST_DB_WRITE", "yes")
    with pytest.raises(RuntimeError, match="unsafe test DATABASE_URL"):
        require_pg_scratch_url(GOOD)


# Port 1 has nothing listening: on the old code these runs failed with a connection error
# (the URL passed the name check), on the new code they stop at the gate and say why.
@pytest.mark.parametrize("module", ["tests/test_pg_concurrency.py", "tests/test_migration_pg_upgrade.py"])
def test_each_pg_test_file_stops_at_the_gate_before_connecting(module):
    env = {**os.environ,
           "F7FIVE0_PG_TEST_URL": "postgresql+psycopg://postgres@127.0.0.1:1/scratch_db",
           "F7FIVE0_TEST_DB_WRITE": OPT_IN}
    env.pop("DATABASE_URL", None)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", module],
        env=env, capture_output=True, text=True, timeout=15,
    )
    out = result.stdout + result.stderr
    assert result.returncode != 0
    assert "unsafe test DATABASE_URL" in out, out[-1500:]
    assert "OperationalError" not in out and "Connection refused" not in out
