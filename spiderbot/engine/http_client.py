"""HTTP com limite por host, retentativas e teto de resposta. Sem sessão pesada."""

from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse


class HttpStatus(RuntimeError):
    def __init__(self, status, detail=""):
        super().__init__(f"http {status}")
        self.status = status
        self.detail = detail


class HttpClient:
    def __init__(self, settings, opener=None, sleep=None, monotonic=None, rng=None):
        self.settings = settings
        self.opener = opener or _urlopen
        self.sleep = sleep or time.sleep
        self.monotonic = monotonic or time.monotonic
        self.rng = rng or random.random
        self._next = {}
        self.ok = 0
        self.err = 0

    def get_json(self, url: str):
        host = urlparse(url).netloc or url
        wait = 0.4
        last = "sem resposta"
        for attempt in range(self.settings.http_retries):
            self._wait(host)
            try:
                status, headers, body = self.opener(url, self.settings.request_timeout_sec)
            except Exception as exc:
                self.err += 1
                last = type(exc).__name__
                self.sleep(wait)
                wait = min(8.0, wait * 2)
                continue
            if status == 200:
                if body is None or len(body) > 1_000_000:
                    self.err += 1
                    raise HttpStatus(200, "resposta grande demais")
                try:
                    data = json.loads(body.decode("utf-8"))
                except (UnicodeError, json.JSONDecodeError) as exc:
                    self.err += 1
                    raise HttpStatus(200, "json inválido") from exc
                self.ok += 1
                return data
            self.err += 1
            if status == 429 or status >= 500:
                pause = wait
                retry = _header(headers, "Retry-After")
                if retry is not None:
                    try:
                        pause = min(20.0, max(0.0, float(retry)))
                    except (TypeError, ValueError):
                        pause = wait
                if pause <= 0:
                    pause = wait
                last = f"http {status}"
                self.sleep(pause + self.rng() * 0.15)
                wait = min(8.0, wait * 2)
                continue
            raise HttpStatus(status, last)
        raise HttpStatus(0, last)

    def _wait(self, host: str) -> None:
        delay = self._next.get(host, 0.0) - self.monotonic()
        if delay > 0:
            self.sleep(delay)
        self._next[host] = self.monotonic() + self.settings.min_request_interval_sec


def _header(headers, name):
    if not headers:
        return None
    for key, value in headers.items():
        if str(key).lower() == name.lower():
            return value
    return None


def _urlopen(url, timeout):
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "spiderbot-paper/2.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read(1_000_001)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(64_000)
        except Exception:
            body = b""
        return exc.code, dict(getattr(exc, "headers", {}) or {}), body
