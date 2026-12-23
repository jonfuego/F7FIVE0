"""Webhook receivers for Sonarr / Radarr / Lidarr.

Each incoming POST must present the shared secret in one of two ways:
  1. `X-Arr-Webhook-Token` header (preferred; used by Radarr + Sonarr Connect).
  2. HTTP Basic Auth password (Lidarr's Connect form exposes Username/Password
     but no custom headers, so we accept the secret there as a fallback).

Relevant events queue a folder scan followed by an item details refresh.
"""
from __future__ import annotations

import base64
import hmac
import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from app import scheduler
from app.services import arr_settings


log = logging.getLogger("f7five0.webhooks")
router = APIRouter()


# Events that should trigger a single-record refresh.
_RADARR_REFRESH_EVENTS = {
    "Download", "Upgrade", "Rename", "MovieFileDelete", "MovieAdded",
}
_SONARR_REFRESH_EVENTS = {
    "Download", "Upgrade", "Rename", "EpisodeFileDelete", "SeriesAdd",
}
_LIDARR_REFRESH_EVENTS = {
    "Download", "Upgrade", "Rename", "TrackFileDelete", "AlbumDownload", "ArtistAdded",
}


def _basic_auth_password(authorization: str | None) -> str | None:
    """Return the password from a `Authorization: Basic ...` header, or None."""
    if not authorization:
        return None
    scheme, _, encoded = authorization.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return None
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    _, sep, pw = decoded.partition(":")
    if not sep:
        return None
    return pw


def verify_shared_secret(
    x_arr_webhook_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    expected = arr_settings.webhook_secret()
    if not expected:
        raise HTTPException(status_code=503, detail="webhook_secret_not_configured")

    # Preferred path: custom header (Radarr, Sonarr).
    if x_arr_webhook_token and hmac.compare_digest(x_arr_webhook_token, expected):
        return

    # Fallback: HTTP Basic Auth password. Lidarr's Connect form has no custom
    # headers field, so it sends the shared secret as the Basic password.
    basic_pw = _basic_auth_password(authorization)
    if basic_pw and hmac.compare_digest(basic_pw, expected):
        return

    raise HTTPException(status_code=401, detail="invalid_webhook_token")


def _extract_id(payload: dict[str, Any], *keys: str) -> int | None:
    """Pull a numeric id out of nested webhook payloads."""
    cur: Any = payload
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
        if cur is None:
            return None
    try:
        return int(cur)
    except (TypeError, ValueError):
        return None


async def _receive(request: Request, app: str, library: str, item: str, events: set[str]) -> dict:
    payload = await request.json()
    event = payload.get("eventType", "Unknown")
    log.info("%s webhook event=%s", app, event)
    if event not in events:
        return {"received": True, "event": event, "refreshed": False}
    arr_id = _extract_id(payload, item, "id")
    if arr_id is None:
        log.warning("%s webhook %s missing %s.id", app, event, item)
        return {"received": True, "event": event, "refreshed": False}
    scheduler.request_pass(only=[library], mode="full", refresh=((app, arr_id),))
    return {"received": True, "refreshed": False, "queued": True}


@router.post("/radarr", dependencies=[Depends(verify_shared_secret)])
async def radarr_webhook(request: Request) -> dict:
    return await _receive(request, "radarr", "movies", "movie", _RADARR_REFRESH_EVENTS)


@router.post("/sonarr", dependencies=[Depends(verify_shared_secret)])
async def sonarr_webhook(request: Request) -> dict:
    return await _receive(request, "sonarr", "tv", "series", _SONARR_REFRESH_EVENTS)


@router.post("/lidarr", dependencies=[Depends(verify_shared_secret)])
async def lidarr_webhook(request: Request) -> dict:
    return await _receive(request, "lidarr", "music", "artist", _LIDARR_REFRESH_EVENTS)
