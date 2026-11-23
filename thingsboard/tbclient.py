"""Minimalny klient REST ThingsBoard (biblioteka standardowa).

Adres i klucz API ze zmiennych środowiskowych THINGSBOARD_URL i THINGSBOARD_API_KEY.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

RATE_LIMIT_RETRIES = 6  # przerwy 2, 4, 8, 16, 32, 64 s


class TbError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class ThingsBoard:
    def __init__(self, base_url: str | None = None, api_key: str | None = None) -> None:
        base_url = base_url or os.environ.get("THINGSBOARD_URL")
        api_key = api_key or os.environ.get("THINGSBOARD_API_KEY")
        if not base_url or not api_key:
            raise SystemExit("Ustaw zmienne środowiskowe THINGSBOARD_URL i THINGSBOARD_API_KEY")
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key

    def request(
        self, method: str, path: str, body: Any = None, query: dict[str, Any] | None = None
    ) -> Any:
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "X-Authorization": f"ApiKey {self._api_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        # Plan ThingsBoard ogranicza liczbę zapytań REST (HTTP 429); wtedy ponawiamy z rosnącą przerwą
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    raw = resp.read()
                return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < RATE_LIMIT_RETRIES:
                    retry_after = e.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after else 2.0 * 2**attempt)
                    continue
                raw_error = e.read().decode("utf-8", "replace")
                try:
                    message = json.loads(raw_error).get("message", raw_error)
                except ValueError:
                    message = raw_error
                raise TbError(e.code, message[:500]) from None
        raise AssertionError("unreachable")

    def get(self, path: str, **query: Any) -> Any:
        return self.request("GET", path, query=query or None)

    def post(self, path: str, body: Any, **query: Any) -> Any:
        return self.request("POST", path, body=body, query=query or None)

    def delete(self, path: str, **query: Any) -> Any:
        return self.request("DELETE", path, query=query or None)

    def run_script(self, expression: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Wykonuje TBEL na serwerze (/api/calculatedField/testScript); niczego nie zapisuje."""
        result = self.post("/api/calculatedField/testScript", {"expression": expression, "arguments": arguments})
        if result.get("error"):
            raise RuntimeError(f"błąd skryptu TBEL: {result['error']}")
        return json.loads(result["output"])
