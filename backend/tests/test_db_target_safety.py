"""Destructive fixture must reject inherited URLs before connecting or migrating."""
import os
import subprocess
import sys

import pytest


# The child only asks for the fixture; a refused URL must fail at conftest import,
# before this test body can run. No candidate target needs to exist.
@pytest.mark.parametrize("url,opt_in,allowed", [
    ("sqlite:////tmp/inherited.db", None, False),
    ("postgresql+psycopg://postgres@127.0.0.1:55433/f7five0_test_guard", None, False),
    ("postgresql+psycopg://postgres@127.0.0.1:55433/f7five0", "I_ACCEPT_DESTRUCTIVE_TEST_DB", False),
    ("postgresql+psycopg://postgres@localhost:55433/f7five0_test_guard", "I_ACCEPT_DESTRUCTIVE_TEST_DB", False),
    ("postgresql+psycopg://postgres@127.0.0.1:5432/f7five0_test_guard", "I_ACCEPT_DESTRUCTIVE_TEST_DB", False),
    ("postgresql+psycopg://postgres@127.0.0.1:55433/f7five0_test_guard", "I_ACCEPT_DESTRUCTIVE_TEST_DB", True),
    ("sqlite:///:memory:", None, True),
])
def test_test_target_gate_before_any_fixture_write(url, opt_in, allowed):
    from tests.conftest import _validate_test_database_url
    if allowed:
        _validate_test_database_url(url, opt_in)
    else:
        with pytest.raises(RuntimeError, match="unsafe test DATABASE_URL"):
            _validate_test_database_url(url, opt_in)


def test_inherited_url_is_rejected_before_engine_setup(tmp_path):
    url = f"sqlite:///{tmp_path / 'inherited.db'}"
    env = {**os.environ, "DATABASE_URL": url}
    env.pop("F7FIVE0_TEST_DB_WRITE", None)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "tests/test_db_target_safety.py::test_child_requests_engine"],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode != 0
    assert "unsafe test DATABASE_URL" in result.stdout + result.stderr
    assert not (tmp_path / "inherited.db").exists()


def test_child_requests_engine(engine):
    assert engine is not None
