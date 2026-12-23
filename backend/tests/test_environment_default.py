"""F7FIVE0 is production unless ENVIRONMENT says development (HQ
f7-env-default-production, Checker + GPT 12-13 finding 1).

An install whose .env lacks ENVIRONMENT used to run in development mode:
/api/docs and /api/openapi.json open, dev CORS on. Now the default is
production, development is an explicit opt-in, and anything that is not
exactly development (any case, any spaces) keeps the docs closed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import Settings

BACKEND = Path(__file__).resolve().parent.parent
GOOD_A = "A" * 10 + "bcdefghij" * 4
GOOD_B = "Z" * 10 + "qrstuvwxy" * 4


def _settings(**kw) -> Settings:
    return Settings(_env_file=None, database_url="sqlite:///:memory:",
                    jwt_secret=GOOD_A, stream_hmac_secret=GOOD_B, **kw)


def test_the_default_environment_is_production(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    s = _settings()
    assert s.environment == "production"
    assert s.is_development is False


@pytest.mark.parametrize("value, dev", [
    ("development", True), (" Development ", True), ("DEVELOPMENT", True),
    ("production", False), ("", False), ("staging", False), ("dev", False), ("test", False),
])
def test_only_an_explicit_development_is_development(value, dev):
    assert _settings(environment=value).is_development is dev


def test_an_unset_environment_refuses_weak_signing_secrets(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    with pytest.raises(ValueError, match="Refusing to start outside development"):
        Settings(_env_file=None, database_url="sqlite:///:memory:",
                 jwt_secret="short", stream_hmac_secret="short")


@pytest.mark.parametrize("value", ["staging", "prod", " Production ", ""])
def test_any_non_development_environment_refuses_weak_signing_secrets(value):
    with pytest.raises(ValueError, match="Refusing to start outside development"):
        Settings(_env_file=None, environment=value, database_url="sqlite:///:memory:",
                 jwt_secret="short", stream_hmac_secret="short")


@pytest.mark.parametrize("value", ["development", " Development ", "DEVELOPMENT"])
def test_explicit_development_can_start_with_weak_secrets(value):
    with pytest.warns(UserWarning, match="Weak signing secrets"):
        s = Settings(_env_file=None, environment=value, database_url="sqlite:///:memory:",
                     jwt_secret="short", stream_hmac_secret="short")
    assert s.is_development


def _app_surface(environment: str | None) -> dict:
    """Import the real app in a clean process and report what it exposes."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("ENVIRONMENT", "DATABASE_URL", "JWT_SECRET", "STREAM_HMAC_SECRET")}
    env.update(DATABASE_URL="sqlite:///:memory:", JWT_SECRET=GOOD_A, STREAM_HMAC_SECRET=GOOD_B,
               PYTHONPATH=str(BACKEND))
    if environment is not None:
        env["ENVIRONMENT"] = environment
    code = (
        "import json\n"
        "from app.main import app\n"
        "print(json.dumps({'docs': app.docs_url, 'openapi': app.openapi_url,"
        " 'cors': any(m.cls.__name__ == 'CORSMiddleware' for m in app.user_middleware)}))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=str(BACKEND), env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_docs_and_cors_are_closed_when_environment_is_unset():
    assert _app_surface(None) == {"docs": None, "openapi": None, "cors": False}


@pytest.mark.parametrize("value", ["production", "staging", "Dev"])
def test_docs_stay_closed_for_anything_but_development(value):
    assert _app_surface(value) == {"docs": None, "openapi": None, "cors": False}


def test_development_opens_docs_and_cors():
    assert _app_surface("development") == {"docs": "/api/docs", "openapi": "/api/openapi.json", "cors": True}
