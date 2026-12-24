"""The Radarr/Sonarr calls the request flow uses to find a title and search again.
HTTP is mocked (httpx.MockTransport under the client)."""
from __future__ import annotations

import json

import httpx
import pytest

from app.services.arr import _base
from app.services.arr.radarr import RadarrClient
from app.services.arr.sonarr import SonarrClient


@pytest.fixture()
def wire(monkeypatch):
    calls: list[httpx.Request] = []
    state = {"body": []}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=state["body"])

    real = httpx.Client
    monkeypatch.setattr(_base.httpx, "Client",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    return calls, state


@pytest.mark.parametrize("cls,path,param,find", [
    (RadarrClient, "/api/v3/movie", "tmdbId", "find_movie"),
    (SonarrClient, "/api/v3/series", "tvdbId", "find_series"),
])
def test_find_returns_the_first_match_or_none(wire, cls, path, param, find):
    calls, state = wire
    with cls("http://arr.test", "k") as c:
        state["body"] = [{"id": 42, param: 999}, {"id": 41, param: 603}]
        assert getattr(c, find)(603) == {"id": 41, param: 603}
        state["body"] = []
        assert getattr(c, find)(603) is None
    assert calls[0].method == "GET" and calls[0].url.path == path
    assert param not in calls[0].url.params  # list and filter locally; both *arrs support list


@pytest.mark.parametrize("cls,search,arg,payload", [
    (RadarrClient, "search_movie", 41, {"name": "MoviesSearch", "movieIds": [41]}),
    (SonarrClient, "search_series", 7, {"name": "SeriesSearch", "seriesId": 7}),
])
def test_search_posts_the_search_command(wire, cls, search, arg, payload):
    calls, state = wire
    state["body"] = {"id": 1}
    with cls("http://arr.test", "k") as c:
        getattr(c, search)(arg)
    assert calls[0].method == "POST" and calls[0].url.path == "/api/v3/command"
    assert json.loads(calls[0].content) == payload
