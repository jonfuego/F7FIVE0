"""The episode that follows a given episode file (Plex "Up Next").

One function for both callers: `GET /api/media-files/{id}/next-episode` (the
player's Up Next card) and a room's `next` command, so a room never picks a
different episode than the card shows.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.media_file import MediaFile, MediaKind, ScanState
from app.models.tv import Episode
from app.models.user import User
from app.services import library_access


def next_episode_for_user(db: Session, user: User, mf: MediaFile) -> Optional[dict]:
    """None when `mf` is not an episode, is the last one, or no later episode has
    a ready file in a library `user` can see. Otherwise the dict the route returns."""
    if mf.kind != MediaKind.episode:
        return None
    hidden = library_access.hidden_library_ids(db, user)
    ep = db.get(Episode, mf.ref_id)
    if ep is None:
        return None
    siblings = sorted(
        db.scalars(select(Episode).where(Episode.series_id == ep.series_id)),
        key=lambda e: (e.season_number, e.episode_number),
    )
    # Specials (season 0) only chain into each other, never into season 1.
    if ep.season_number > 0:
        siblings = [e for e in siblings if e.season_number > 0]
    after = [e for e in siblings
             if (e.season_number, e.episode_number) > (ep.season_number, ep.episode_number)]
    for nxt in after:
        nf = db.scalars(
            select(MediaFile).where(
                MediaFile.kind == MediaKind.episode,
                MediaFile.ref_id == nxt.id,
                MediaFile.scan_state == ScanState.ready,
                library_access.visible_media_file_clause(hidden),
            )
        ).first()
        if nf is None:
            continue
        label = f"S{nxt.season_number:02d}E{nxt.episode_number:02d}"
        return {
            "series_id": str(ep.series_id),
            "episode_id": str(nxt.id),
            "media_file_id": str(nf.id),
            "season_number": nxt.season_number,
            "episode_number": nxt.episode_number,
            "title": f"{label} - {nxt.title}" if nxt.title else label,
        }
    return None
