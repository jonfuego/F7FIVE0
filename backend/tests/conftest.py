"""Shared pytest fixtures.

The repo's tests run against an in-memory SQLite database. The Postgres
JSONB / UUID type columns degrade cleanly enough on SQLite (UUID falls
back to CHAR via SQLAlchemy's generic Uuid; JSONB falls back to JSON)
that the schema can be created by `Base.metadata.create_all` without a
running Postgres.
"""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Required env vars for app.config.Settings. Set BEFORE importing the app.
# The app is production unless told otherwise; the suite runs with weak secrets
# and the API docs, so it opts into development explicitly.
os.environ.setdefault("ENVIRONMENT", "development")
# No inherited URL may reach app.db (which constructs an engine on import) until
# the target has passed the destructive-test gate below.
from sqlalchemy.engine import make_url


def _validate_test_database_url(raw: str, opt_in: str | None) -> None:
    """Refuse any target except in-memory SQLite or an explicitly opted-in local scratch DB."""
    import re

    try:
        url = make_url(raw)
    except Exception as exc:
        raise RuntimeError("unsafe test DATABASE_URL: invalid URL") from exc
    # libpq reads dbname, host, hostaddr, port and service from the query string and
    # they win over the URL's own parts, so a gate that checks only the parsed fields
    # can be pointed at another database. No query string is accepted at all.
    if url.query or "?" in raw:
        raise RuntimeError("unsafe test DATABASE_URL: a query string is not allowed "
                           "(it can retarget dbname, host or port)")
    if url.drivername == "sqlite" and url.database == ":memory:":
        return
    if (url.drivername not in ("postgresql", "postgresql+psycopg")
            or opt_in != "I_ACCEPT_DESTRUCTIVE_TEST_DB"
            or url.host != "127.0.0.1" or url.port != 55433
            or not re.fullmatch(r"f7five0_test_[a-z0-9_]+", url.database or "")):
        raise RuntimeError("unsafe test DATABASE_URL: requires explicit F7FIVE0_TEST_DB_WRITE opt-in, "
                           "127.0.0.1:55433 and f7five0_test_* database")


def require_pg_scratch_url(raw: str) -> None:
    """The gate for the opt-in PostgreSQL test files (F7FIVE0_PG_TEST_URL).

    Same rules as the suite's DATABASE_URL: the F7FIVE0_TEST_DB_WRITE opt-in, a PostgreSQL
    URL on 127.0.0.1:55433, a test-only database name (f7five0_test_*) and no query string.
    Raises RuntimeError before any connection is made.
    """
    try:
        url = make_url(raw)
    except Exception as exc:
        raise RuntimeError("unsafe test DATABASE_URL: invalid URL") from exc
    if not url.drivername.startswith("postgresql"):
        raise RuntimeError("unsafe test DATABASE_URL: F7FIVE0_PG_TEST_URL must be a PostgreSQL URL")
    _validate_test_database_url(raw, os.environ.get("F7FIVE0_TEST_DB_WRITE"))


_validate_test_database_url(os.environ.get("DATABASE_URL", "sqlite:///:memory:"),
                            os.environ.get("F7FIVE0_TEST_DB_WRITE"))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")
os.environ.setdefault("STREAM_HMAC_SECRET", "test-stream-secret")

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import pytest  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402


# Map Postgres-only types to SQLite-compatible compilations so create_all
# can build the schema in-memory. Tests don't exercise JSONB-aware
# operators; storage/retrieval as JSON text is sufficient.
@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(UUID, "sqlite")
def _compile_uuid_sqlite(_type, _compiler, **_kw):
    return "CHAR(36)"


@compiles(INET, "sqlite")
def _compile_inet_sqlite(_type, _compiler, **_kw):
    return "VARCHAR(45)"


@pytest.fixture(scope="session")
def engine():
    """Reuse the singleton engine that app.db built. SQLite in-memory."""
    import app.models  # noqa: F401  registers all models on Base.metadata
    from sqlalchemy.schema import DefaultClause
    from app.db import Base, engine as _engine

    import re

    if _engine.dialect.name != "sqlite":
        return _postgres_engine(_engine, Base)

    @event.listens_for(_engine, "connect")
    def _enable_fk(dbapi_connection, _record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

        # Register a `regexp_replace` UDF so the `_sort_expr` helper works
        # on SQLite. Postgres ships it natively; SQLite doesn't.
        def _regexp_replace(value, pattern, replacement, flags=""):
            if value is None:
                return None
            re_flags = re.IGNORECASE if "i" in (flags or "") else 0
            return re.sub(pattern, replacement, value, flags=re_flags)

        dbapi_connection.create_function(
            "regexp_replace", 4, _regexp_replace,
        )

    _strip_pg_server_defaults(Base)
    Base.metadata.create_all(_engine)
    return _engine


def _strip_pg_server_defaults(Base) -> None:
    """Strip Postgres-specific server defaults (`'[]'::jsonb`, `gen_random_uuid()`)
    so SQLite create_all doesn't choke. Tests don't depend on server-side
    defaults; ORM-side defaults still fire. Module metadata is shared, so the
    PostgreSQL run strips them too (after its own schema is built): the tests that
    build a private SQLite file database with create_all need the same metadata."""
    for table in Base.metadata.tables.values():
        for col in table.columns:
            sd = col.server_default
            if sd is None:
                continue
            text = getattr(getattr(sd, "arg", None), "text", "") or ""
            if "::" in text or "gen_random_uuid" in text:
                col.server_default = None


def wipe_all_tables(bind) -> None:
    """Delete every row of every table, children first."""
    from app.db import Base

    with bind.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())


def private_pg_engine(engine, **kwargs):
    """A second engine on the same PostgreSQL database as the suite's, with its own
    pool: separate connections, so a reader sees only what a writer committed. The
    tests that need that on SQLite build a private file database; on PostgreSQL
    they use this instead, so the same cross-session assertions run on the real
    isolation, locks and commit visibility. Call `wipe_all_tables` on it at teardown."""
    from sqlalchemy import create_engine

    assert engine.dialect.name == "postgresql"
    return create_engine(engine.url, future=True, **kwargs)


def _postgres_engine(_engine, Base):
    """The suite on PostgreSQL (opt-in: DATABASE_URL names a throwaway database).

    The schema comes from `alembic upgrade head`, the same chain an install runs,
    so a model/migration difference fails here. Server defaults stay. The
    migrations seed a few rows (the system user, settings); the SQLite run starts
    empty, so they are wiped once and every test starts from the same state.
    Only an explicitly opted-in loopback scratch database is accepted.
    """
    from alembic import command
    from alembic.config import Config

    # Defense in depth: check again immediately before Alembic and row deletion.
    _validate_test_database_url(_engine.url.render_as_string(hide_password=False),
                                os.environ.get("F7FIVE0_TEST_DB_WRITE"))
    cfg = Config()
    cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", _engine.url.render_as_string(hide_password=False).replace("%", "%%"))
    command.upgrade(cfg, "head")
    _check_migration_schema(_engine, Base)
    wipe_all_tables(_engine)
    # This only changes shared ORM metadata for later SQLite create_all fixtures;
    # it does not test PostgreSQL server-generated defaults or their ORM behavior.
    _strip_pg_server_defaults(Base)
    return _engine


def _check_migration_schema(bind, Base) -> None:
    """Do not let ORM create_all conceal a table omitted by Alembic."""
    from sqlalchemy import inspect

    inspector = inspect(bind)
    actual = set(inspector.get_table_names())
    missing = set(Base.metadata.tables) - actual
    if missing:
        raise RuntimeError(f"Alembic schema missing model tables: {sorted(missing)}")
    missing_columns = {
        table.name: sorted(set(table.columns.keys()) -
                           {column["name"] for column in inspector.get_columns(table.name)})
        for table in Base.metadata.tables.values()
    }
    missing_columns = {name: columns for name, columns in missing_columns.items() if columns}
    if missing_columns:
        raise RuntimeError(f"Alembic schema missing model columns: {missing_columns}")


@pytest.fixture()
def db_session(engine) -> Session:
    """One session per test, with truncate-based cleanup at teardown.

    StaticPool sharing means we can't use the savepoint-rollback pattern
    cleanly, so we just wipe all rows after each test. SQLite DELETEs are
    fast enough for this scale.
    """
    SessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        future=True,
    )
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        # Wipe data, preserving schema. Iterate in reverse FK dependency
        # order so DELETEs don't tickle the FK constraint.
        from app.db import Base

        with engine.begin() as conn:
            for table in reversed(Base.metadata.sorted_tables):
                conn.execute(table.delete())


def make_active_session(db, user=None, *, client_type="browser",
                        revoked=False, rotated=False, expired=False):
    """Create a user (if not given) and a sessions row, returning (user, session).

    SEC-P1-2: signed URLs carry the issuing session id and the serve side checks
    the session is live, so tests that mint and then fetch a signed URL need a
    real session. `rotated` stamps revoked_at AND rotated_at (a token refresh,
    still authorizes its URLs); `revoked` stamps revoked_at only (a real
    logout/revoke, dead); `expired` sets expires_at in the past.
    """
    from app.models.user import Session as UserSession, User

    if user is None:
        user = User(
            username=f"u-{uuid.uuid4().hex[:8]}", display_name="U",
            password_hash="x", role="member", is_active=True,
        )
        db.add(user)
        db.flush()
    now = datetime.now(timezone.utc)
    sess = UserSession(
        user_id=user.id,
        refresh_token_hash=uuid.uuid4().hex,
        client_type=client_type,
        last_seen_at=now,
        expires_at=(now - timedelta(hours=1)) if expired else (now + timedelta(days=30)),
    )
    if rotated:
        sess.revoked_at = now
        sess.rotated_at = now
    elif revoked:
        sess.revoked_at = now
    db.add(sess)
    db.commit()
    return user, sess


@pytest.fixture()
def active_session(db_session: Session):
    """Factory: active_session(**flags) -> (user, session). See make_active_session."""
    def _make(**kw):
        return make_active_session(db_session, **kw)
    return _make


@pytest.fixture()
def client(db_session: Session):
    """FastAPI TestClient with a synthetic admin and the test session."""
    from fastapi.testclient import TestClient

    from app.api.deps import current_session_id, current_user, get_db, require_admin
    from app.main import app
    from app.models.user import User

    fake_admin = User(
        id=uuid.uuid4(),
        username="test-admin",
        display_name="Test Admin",
        password_hash="x",
        role="admin",
        is_active=True,
    )
    # Persist the admin + an active session so mint endpoints have a real
    # session id (SEC-P1-2) and a signed URL minted here survives the serve-side
    # session check.
    db_session.add(fake_admin)
    db_session.flush()
    _admin_session = make_active_session(db_session, user=fake_admin)[1]

    def _override_db():
        try:
            yield db_session
        finally:
            pass

    def _override_user():
        return fake_admin

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[current_user] = _override_user
    app.dependency_overrides[require_admin] = _override_user
    app.dependency_overrides[current_session_id] = lambda: _admin_session.id
    # Skip the lifespan startup/shutdown: it would dispose the engine on
    # exit and kill the StaticPool connection the db_session fixture is
    # still bound to.
    try:
        c = TestClient(app)
        yield c
        c.close()
    finally:
        app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _client_address_is_an_address(engine, monkeypatch):
    """Starlette's TestClient reports the peer as the host name "testclient". The auth
    audit stores the peer in an INET column: SQLite takes any text, PostgreSQL refuses it
    (the write is swallowed, the event is missing). On a PostgreSQL run the client gets a
    documentation-range address (RFC 5737), not loopback, so the trusted-proxy rules
    still see an outside peer."""
    if engine.dialect.name == "sqlite":
        yield
        return
    from starlette.testclient import TestClient

    real_init = TestClient.__init__

    def init(self, *args, **kwargs):
        kwargs.setdefault("client", ("203.0.113.9", 50000))
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(TestClient, "__init__", init)
    yield


@pytest.fixture(autouse=True)
def _reset_room_state():
    """Rooms keep settings, per-room memory and rate windows in process memory;
    never let one test's rooms or limits leak into the next."""
    from app.services import live_hub, room_limits, room_settings, rooms

    def _clean():
        room_settings.reset_cache()
        room_limits.windows.reset()
        rooms.reset_runtime()
        rooms.USE_INPROCESS_LOCK = True
        rooms.USE_ROW_LOCK = True
        rooms._race_hook = None
        live_hub.hub = live_hub.LiveHub()
        from tests.rooms_support import ImmediateLoop
        live_hub.hub.bind_loop(ImmediateLoop())

    _clean()
    yield
    _clean()


@pytest.fixture(autouse=True)
def _reset_tmdb_key_cache():
    """The saved TMDB key is cached per process; start each test clean."""
    from app.services import arr_settings, tmdb_key
    tmdb_key.reset_cache()
    arr_settings.reset_cache()
    yield
    tmdb_key.reset_cache()
    arr_settings.reset_cache()


@pytest.fixture(autouse=True)
def _keyless_art_sources_off(monkeypatch):
    """No test reaches a real art service. Deezer and TheAudioDB are off unless
    a test turns them on (and then mocks the HTTP itself)."""
    from app.config import settings
    monkeypatch.setattr(settings, "deezer_enabled", False)
    monkeypatch.setattr(settings, "audiodb_api_key", "")
    yield


@pytest.fixture(autouse=True)
def _tmp_media_roots(monkeypatch, tmp_path_factory):
    """Media paths must sit under a library root (services/media_paths.py), and
    most tests write their fake media into `tmp_path`. Make pytest's base temp
    dir the one allowed root so those tests read their own files. A test that
    checks containment sets its own `stream_allowed_roots` (or clears it)."""
    from app.config import settings
    monkeypatch.setattr(settings, "stream_allowed_roots", str(tmp_path_factory.getbasetemp()))
    yield


@pytest.fixture(autouse=True)
def _forget_saved_path_mappings():
    """The saved path mappings are cached for a few seconds (services/path_map.py);
    never let one test's mappings leak into the next."""
    from app.services import path_map

    path_map.invalidate()
    yield
    path_map.invalidate()


@pytest.fixture(autouse=True)
def _nvenc_probe_passes(monkeypatch):
    """No test runs the real NVENC test encode. With `nvenc_enabled` on, the
    probe answers "works", so tests that switch NVENC on keep meaning "a
    working NVENC host". `tests/services/test_nvenc_check.py` replaces it to
    test the failure path."""
    from app.services import nvenc_check

    nvenc_check.reset_cache()
    monkeypatch.setattr(nvenc_check, "_probe", lambda: (True, ""))
    yield
    nvenc_check.reset_cache()
