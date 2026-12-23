"""Shared helpers for *arr HTTP clients."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

import httpx


class ArrClientError(RuntimeError):
    """Raised when an *arr API call fails in a way the caller should notice."""

    def __init__(self, message: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ArrAuthError(ArrClientError):
    """The app answered 401: the API key is wrong."""


class ArrUnreachableError(ArrClientError):
    """The app did not answer at all (bad address, refused, timed out)."""


class _ArrClient:
    """Base *arr client. Holds the httpx.Client and the API key."""

    api_version: str = "v3"
    service_name: str = "arr"

    def __init__(
        self, base_url: str, api_key: str, timeout: float = 20.0,
        total_timeout: Optional[float] = None,
    ) -> None:
        """`timeout` is httpx's per-operation limit: a peer that sends a byte every few
        seconds never trips it. `total_timeout` (seconds) is a budget for this client's whole
        life, shared by every call made through it; once spent, a call in flight is given up
        on and the next one fails at once, both as ArrUnreachableError."""
        self._log = logging.getLogger(f"f7five0.arr.{self.service_name}")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._deadline = None if total_timeout is None else time.monotonic() + total_timeout
        self._timeout = timeout
        self._client = httpx.Client(
            base_url=f"{self.base_url}/api/{self.api_version}",
            headers={"X-Api-Key": api_key, "Accept": "application/json"},
            timeout=timeout,
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "_ArrClient":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    # -- HTTP plumbing ------------------------------------------------------
    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """One request, inside the total budget when there is one. The call runs on a helper
        thread the caller waits on for at most what is left; on expiry the client is closed
        (which ends the helper's socket) and the call is reported as unreachable."""
        if self._deadline is None:
            return self._client.request(method, path, **kwargs)
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise ArrUnreachableError(f"{self.service_name} {method} {path}: time limit reached")
        box: dict[str, Any] = {}
        # Each httpx limit (connect included) is capped at what is left, so a connect that
        # is still pending at the deadline fails by itself and cannot send the request later.
        kwargs["timeout"] = min(self._timeout, remaining)

        def run() -> None:
            try:
                box["resp"] = self._client.request(method, path, **kwargs)
            except BaseException as exc:  # noqa: BLE001  handed to the caller below
                box["exc"] = exc

        worker = threading.Thread(target=run, name=f"{self.service_name}-call", daemon=True)
        worker.start()
        worker.join(remaining)
        if worker.is_alive():
            self._deadline = time.monotonic()      # nothing more goes out on this client
            try:
                self._client.close()
            except Exception:  # noqa: BLE001  best effort; the worker is a daemon
                pass
            raise ArrUnreachableError(f"{self.service_name} {method} {path}: time limit reached")
        if "exc" in box:
            raise box["exc"]
        return box["resp"]

    def _get(self, path: str, params: Optional[dict] = None) -> Any:
        if not self.configured:
            raise ArrClientError(f"{self.service_name} not configured (missing api key)")
        try:
            resp = self._send("GET", path, params=params)
        except httpx.HTTPError as exc:
            raise ArrUnreachableError(f"{self.service_name} GET {path} failed: {exc}") from exc
        if resp.status_code == 401:
            raise ArrAuthError(f"{self.service_name} rejected API key (401)", status_code=401)
        if resp.status_code >= 400:
            raise ArrClientError(
                f"{self.service_name} GET {path} returned {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise ArrClientError(
                f"{self.service_name} GET {path} did not return JSON", status_code=resp.status_code,
            ) from exc

    def _post(self, path: str, json: Optional[dict] = None) -> Any:
        if not self.configured:
            raise ArrClientError(f"{self.service_name} not configured (missing api key)")
        try:
            resp = self._send("POST", path, json=json or {})
        except httpx.HTTPError as exc:
            raise ArrUnreachableError(f"{self.service_name} POST {path} failed: {exc}") from exc
        if resp.status_code == 401:
            raise ArrAuthError(f"{self.service_name} rejected API key (401)", status_code=401)
        if resp.status_code >= 400:
            raise ArrClientError(
                f"{self.service_name} POST {path} returned {resp.status_code}: {resp.text[:200]}"
            )
        # Command endpoints return 201 with a JSON body. Empty bodies fall through
        # to None so callers can branch on the response.
        if not resp.content:
            return None
        return resp.json()

    def _put(self, path: str, json: Optional[dict] = None) -> Any:
        if not self.configured:
            raise ArrClientError(f"{self.service_name} not configured (missing api key)")
        try:
            resp = self._send("PUT", path, json=json or {})
        except httpx.HTTPError as exc:
            raise ArrUnreachableError(f"{self.service_name} PUT {path} failed: {exc}") from exc
        if resp.status_code == 401:
            raise ArrAuthError(f"{self.service_name} rejected API key (401)", status_code=401)
        if resp.status_code >= 400:
            raise ArrClientError(
                f"{self.service_name} PUT {path} returned {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )
        if not resp.content:
            return None
        return resp.json()

    def system_status(self) -> dict:
        """GET system/status: version and app name. Used by the Admin Test button."""
        data = self._get("system/status")
        return data if isinstance(data, dict) else {}

    def probe(self, timeout: float = 5.0) -> dict:
        """A cheap reachability check for the details stage: system/status with its own short
        timeout (the client's normal timeout is unchanged). Raises ArrUnreachableError when the
        app does not answer or answers 5xx, ArrAuthError on 401, ArrClientError on any other
        status, so a down app costs seconds, not one timeout per item."""
        if not self.configured:
            raise ArrClientError(f"{self.service_name} not configured (missing api key)")
        try:
            resp = self._client.get("system/status", timeout=timeout)
        except httpx.HTTPError as exc:
            raise ArrUnreachableError(f"{self.service_name} probe failed: {exc}") from exc
        if resp.status_code == 401:
            raise ArrAuthError(f"{self.service_name} rejected API key (401)", status_code=401)
        if resp.status_code >= 500:
            raise ArrUnreachableError(
                f"{self.service_name} probe returned {resp.status_code}", status_code=resp.status_code)
        if resp.status_code >= 400:
            raise ArrClientError(
                f"{self.service_name} probe returned {resp.status_code}", status_code=resp.status_code)
        try:
            data = resp.json()
        except ValueError as exc:
            raise ArrClientError(
                f"{self.service_name} probe did not return JSON", status_code=resp.status_code) from exc
        return data if isinstance(data, dict) else {}

    def quality_profiles(self) -> list[dict]:
        """The app's quality profiles (id, name), for the Requests picker."""
        data = self._get("qualityprofile")
        return data if isinstance(data, list) else []

    def root_folders(self) -> list[dict]:
        """The app's root folders (path, freeSpace), for the Requests picker."""
        data = self._get("rootfolder")
        return data if isinstance(data, list) else []

    def ping(self) -> bool:
        """Cheap reachability check. Returns True if the service answers."""
        try:
            self._get("system/status")
            return True
        except ArrClientError:
            return False
