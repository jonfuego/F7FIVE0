"""One way to compare file paths: the key both the folder scan side and the *arr
details side use (spec v1 6.1 step 2).

The scan stores a path as the OS walk produced it (after `path_map.translate`
turned a user-session drive letter into its UNC form); an *arr app reports the
same file in its own spelling (drive letter, forward slashes, other case). A
path key is the translated path with `/` as `\\`, no trailing separator, case
folded. `owner_rows` finds the `media_files` rows at a set of *arr paths through
that key, in the database, so no row has to be loaded to be compared.
"""
from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.media_file import MediaFile, MediaKind
from app.services.path_map import translate as translate_path


def path_key(path: Optional[str]) -> str:
    return (path or "").replace("/", "\\").rstrip("\\").lower()


def arr_path_key(db: Session, path: Optional[str]) -> str:
    """Key of a path an *arr app reported: translated like a scanned path first."""
    return path_key(translate_path(path, db) or path) if path else ""


def _sql_key(column):
    return func.lower(func.replace(column, "/", "\\"))


def owner_rows(db: Session, kind: MediaKind, paths: Iterable[str]) -> list[MediaFile]:
    """The `media_files` rows of `kind` whose path equals any of `paths` by key."""
    keys = {k for k in (arr_path_key(db, p) for p in paths) if k}
    if not keys:
        return []
    return list(db.scalars(
        select(MediaFile).where(MediaFile.kind == kind, _sql_key(MediaFile.path).in_(keys))
    ).all())


def owner_rows_under(db: Session, kind: MediaKind, folder: Optional[str]) -> list[MediaFile]:
    r"""The `media_files` rows of `kind` whose path lies inside `folder` (by key, at a separator boundary:
    `TV\Fargo` holds `TV\Fargo\S01E01.mkv`, not `TV\Fargo 2\S01E01.mkv`)."""
    key = arr_path_key(db, folder)
    if not key:
        return []
    return list(db.scalars(
        select(MediaFile).where(
            MediaFile.kind == kind,
            _sql_key(MediaFile.path).startswith(key + "\\", autoescape=True),
        )
    ).all())
