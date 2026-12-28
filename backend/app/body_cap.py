"""Request body cap, counted on the bytes actually read.

Room routes accept small JSON bodies only (4 KB). A cap that trusts
`Content-Length` is no cap: a chunked body has none, and a client can misstate it.
This is a plain ASGI middleware, so it sees the raw body messages before any
framework code: it counts bytes as they arrive, answers 413 `body_too_large` at
the first byte past the limit, and never calls the application in that case (the
handler does not run). A body within the limit is replayed to the application
unchanged.
"""
from __future__ import annotations

import json
from typing import Awaitable, Callable

Scope = dict
Message = dict
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

DEFAULT_LIMIT = 4096


class BodyCapMiddleware:
    def __init__(self, app, prefix: str = "/api/rooms", limit: int = DEFAULT_LIMIT) -> None:
        self.app = app
        self.prefix = prefix.rstrip("/")
        self.limit = limit

    def _covers(self, path: str) -> bool:
        return path == self.prefix or path.startswith(self.prefix + "/")

    async def _too_large(self, send: Send) -> None:
        body = json.dumps({"detail": "body_too_large"}).encode()
        await send({
            "type": "http.response.start", "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        })
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._covers(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        # A declared length over the limit is refused at once; a declared length
        # under it proves nothing, so the bytes are counted regardless.
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    if int(value) > self.limit:
                        await self._too_large(send)
                        return
                except ValueError:
                    pass
                break
        buffered: list[Message] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            total += len(message.get("body", b""))
            if total > self.limit:
                await self._too_large(send)
                return
            buffered.append(message)
            if not message.get("more_body", False):
                break
        replay = iter(buffered)

        async def replay_receive() -> Message:
            nxt = next(replay, None)
            if nxt is not None:
                return nxt
            return await receive()

        await self.app(scope, replay_receive, send)
