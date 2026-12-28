"""Helpers shared by the Watch Together tests (not collected as tests)."""
from __future__ import annotations

import itertools
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.library import Library, LibraryKind, UserLibraryAccess
from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.movie import Movie
from app.models.music import Album, Artist, Track
from app.models.tv import Episode, Series
from app.models.user import Session as UserSession, User
from app.services import live_hub, room_settings
from app.services.security import create_access_token

_n = itertools.count(1)


def mk_user(db: Session, name: Optional[str] = None, *, role: str = "member",
            active: bool = True, display_name: Optional[str] = None) -> User:
    name = name or f"user{next(_n)}"
    u = User(username=f"{name}-{uuid.uuid4().hex[:6]}", display_name=display_name or name.title(),
             password_hash="x", role=role, is_active=active)
    db.add(u)
    db.commit()
    return u


def mk_library(db: Session, kind: LibraryKind = LibraryKind.movies) -> Library:
    lib = Library(name=f"lib{next(_n)}", kind=kind)
    db.add(lib)
    db.commit()
    return lib


def hide_library(db: Session, user: User, library: Library) -> None:
    db.add(UserLibraryAccess(user_id=user.id, library_id=library.id))
    db.commit()


def mk_movie_file(db: Session, *, title: str = "Test Movie", year: Optional[int] = 2020,
                  duration_sec: Optional[int] = 600, library: Optional[Library] = None,
                  ready: bool = True, kind: MediaKind = MediaKind.movie,
                  missing: bool = False) -> MediaFile:
    movie = Movie(title=title, year=year)
    db.add(movie)
    db.flush()
    mf = MediaFile(
        kind=kind, ref_id=movie.id, path=f"/m/{uuid.uuid4().hex}.mkv",
        duration_sec=duration_sec, library_id=library.id if library else None,
        scan_state=ScanState.ready if ready else ScanState.pending,
        missing_since=datetime.now(timezone.utc) if missing else None,
    )
    db.add(mf)
    db.commit()
    return mf


def mk_track_file(db: Session, *, title: str = "Test Song", artist: str = "Test Artist",
                  duration_sec: Optional[int] = 200, library: Optional[Library] = None,
                  ready: bool = True) -> MediaFile:
    """A music track with its artist and album rows (kind `track`, `ref_id` a Track)."""
    ar = Artist(name=artist)
    db.add(ar)
    db.flush()
    al = Album(artist_id=ar.id, title="Test Album")
    db.add(al)
    db.flush()
    tr = Track(album_id=al.id, title=title, track_number=1, disc_number=1,
               duration_sec=duration_sec)
    db.add(tr)
    db.flush()
    mf = MediaFile(
        kind=MediaKind.track, ref_id=tr.id, path=f"/m/{uuid.uuid4().hex}.flac",
        duration_sec=duration_sec, library_id=library.id if library else None,
        scan_state=ScanState.ready if ready else ScanState.pending,
    )
    db.add(mf)
    db.commit()
    return mf


def mk_episode_files(db: Session, count: int = 3, *, library: Optional[Library] = None,
                     duration_sec: int = 1200) -> list[MediaFile]:
    series = Series(title="Test Show")
    db.add(series)
    db.flush()
    files = []
    for i in range(1, count + 1):
        ep = Episode(series_id=series.id, season_number=1, episode_number=i, title=f"Ep {i}")
        db.add(ep)
        db.flush()
        mf = MediaFile(
            kind=MediaKind.episode, ref_id=ep.id, path=f"/tv/{uuid.uuid4().hex}.mkv",
            duration_sec=duration_sec, library_id=library.id if library else None,
            scan_state=ScanState.ready,
        )
        db.add(mf)
        files.append(mf)
    db.commit()
    return files


def enable_rooms(db: Session, *, max_members: Optional[int] = None) -> None:
    room_settings.put(db, enabled=True, max_members=max_members)
    db.commit()
    room_settings.reset_cache()


def disable_rooms(db: Session) -> None:
    room_settings.put(db, enabled=False)
    db.commit()
    room_settings.reset_cache()


def auth_for(db: Session, user: User, *, revoked: bool = False, ttl_minutes: Optional[int] = None):
    """(headers, session) with a real session row behind a real access token."""
    now = datetime.now(timezone.utc)
    sess = UserSession(
        user_id=user.id, refresh_token_hash=uuid.uuid4().hex, client_type="browser",
        last_seen_at=now, expires_at=now + timedelta(days=30),
        revoked_at=now if revoked else None,
    )
    db.add(sess)
    db.commit()
    token = create_access_token(user.id, getattr(user.role, "value", str(user.role)), sess.id,
                                ttl_minutes=ttl_minutes)
    return {"Authorization": f"Bearer {token}"}, sess


def open_stream(user: User, client_id: Optional[str] = None):
    """Register an open stream for `user` on the (test) hub, no HTTP involved."""
    cid = client_id or str(uuid.uuid4())
    return live_hub.hub.subscribe(user_id=user.id, client_id=cid), cid


class ImmediateLoop:
    """Stands in for the hub's event loop in synchronous tests: a publish from any
    thread is delivered on the spot, so a test reads the subscriber queues right
    after the call. (The real hub marshals onto the server's loop.)"""

    def call_soon_threadsafe(self, fn, *args):
        fn(*args)


def drain(sub) -> list:
    """Every event waiting in a subscriber's queue (non-blocking)."""
    out = []
    while True:
        try:
            out.append(sub.queue.get_nowait())
        except Exception:
            return out


def types(events) -> list[str]:
    return [e.type for e in events]


import pytest  # noqa: E402


@pytest.fixture()
def threaded_sessions(engine, tmp_path):
    """A session factory over independent connections, for tests that run the
    service from several threads at once. SQLite: a private file database (the
    shared in-memory one is one connection). PostgreSQL: a second engine on the
    suite's database, wiped afterwards. Foreign keys are on, as in the suite."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import QueuePool

    from app.db import Base

    if engine.dialect.name == "postgresql":
        from tests.conftest import private_pg_engine, wipe_all_tables

        eng = private_pg_engine(engine, pool_size=10, max_overflow=30)
    else:
        eng = create_engine(
            f"sqlite:///{(tmp_path / 'rooms.db').as_posix()}",
            connect_args={"check_same_thread": False, "timeout": 60},
            poolclass=QueuePool, pool_size=25, max_overflow=15, future=True,
        )

        @event.listens_for(eng, "connect")
        def _fk(dbapi, _rec):
            cur = dbapi.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False, future=True)
    yield factory
    if engine.dialect.name == "postgresql":
        wipe_all_tables(eng)
    eng.dispose()
