"""Small privacy-safe HTTP client for the CohortShield FastAPI service."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


PRIVACY_BLOCK_MESSAGE = "The result was not released under the privacy controls. No count is shown."
INVALID_REQUEST_MESSAGE = "The request was rejected because it did not match supported filters."
API_UNAVAILABLE_MESSAGE = "The research API is unavailable. No research result was generated."


class APIClientError(Exception):
    """Safe dashboard-facing API error without server payloads or internals."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class APIClient:
    base_url: str = "http://127.0.0.1:8000"
    timeout_seconds: float = 5.0

    @classmethod
    def from_environment(cls) -> "APIClient":
        base_url = os.environ.get("COHORTSHIELD_API_URL", "http://127.0.0.1:8000").rstrip("/")
        return cls(base_url=base_url, timeout_seconds=5.0)

    def _request(self, method: str, path: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request = Request(
            self.base_url + path,
            data=body,
            headers={"Accept": "application/json", **({"Content-Type": "application/json"} if body is not None else {})},
            method=method,
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                parsed = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code == 403:
                raise APIClientError("blocked", PRIVACY_BLOCK_MESSAGE) from None
            if 400 <= exc.code < 500:
                raise APIClientError("invalid", INVALID_REQUEST_MESSAGE) from None
            raise APIClientError("unavailable", API_UNAVAILABLE_MESSAGE) from None
        except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            raise APIClientError("unavailable", API_UNAVAILABLE_MESSAGE) from None
        if not isinstance(parsed, dict):
            raise APIClientError("unavailable", API_UNAVAILABLE_MESSAGE)
        return parsed

    def get(self, path: str) -> dict[str, object]:
        return self._request("GET", path)

    def post(self, path: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        return self._request("POST", path, payload)
