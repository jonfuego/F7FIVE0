"""Poster art a client may be told to load.

A request row keeps a poster URL the member's app sent. An admin's browser must never load
an arbitrary member-supplied URL (a tracking pixel, a private-network probe), so a URL is
handed back only when it is https on one of the metadata hosts the *arr apps themselves
point at. Anything else becomes None and the client draws its placeholder.
"""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit

# Exact host names (lower case). Radarr's posters come from TMDB, Sonarr's from TheTVDB.
TRUSTED_POSTER_HOSTS = frozenset({
    "image.tmdb.org",
    "artworks.thetvdb.com",
    "thetvdb.com",
    "www.thetvdb.com",
    "assets.fanart.tv",
})


def trusted_poster_url(url: Optional[str]) -> Optional[str]:
    """`url` unchanged if it is a plain https URL on a trusted host, else None."""
    if not url or url != url.strip():
        return None
    if any(ord(ch) < 33 or ord(ch) == 127 or ch == chr(92) for ch in url):
        return None                      # whitespace, control characters, backslash
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or port is not None:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if (parts.hostname or "") not in TRUSTED_POSTER_HOSTS:
        return None
    return url
