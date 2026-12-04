"""A polite HTTP client.

Rules it enforces:
- waits between requests to the same host
- if a site refuses us (403/429 or a firewall "blocked" page) it stops and raises
  Blocked instead of retrying. We never try to get around bot protection: a source
  that blocks scripts becomes a manual (inbox) source instead.
"""
from __future__ import annotations

import time
from urllib.parse import urlparse

import requests

from .config import load_settings

BLOCK_MARKERS = ("Unauthorized Request Blocked", "Unauthorized Activity Has Been Detected",
                 "Access Denied", "Request unsuccessful. Incapsula")


class Blocked(RuntimeError):
    """The site refused automated access. Do not retry."""


class PoliteClient:
    def __init__(self) -> None:
        cfg = load_settings()["http"]
        self.delay = float(cfg["delay_seconds"])
        self.timeout = float(cfg["timeout_seconds"])
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": cfg["user_agent"],
                                     "Accept-Language": "en-IN,en;q=0.9"})
        self._last: dict[str, float] = {}

    def _wait(self, url: str) -> None:
        host = urlparse(url).netloc
        last = self._last.get(host)
        if last is not None:
            gap = time.monotonic() - last
            if gap < self.delay:
                time.sleep(self.delay - gap)
        self._last[host] = time.monotonic()

    def get(self, url: str, **kwargs) -> requests.Response:
        self._wait(url)
        r = self.session.get(url, timeout=self.timeout, **kwargs)
        if r.status_code in (401, 403, 429):
            raise Blocked(f"{urlparse(url).netloc} refused the request (HTTP {r.status_code})")
        ctype = r.headers.get("Content-Type", "")
        if "html" in ctype and any(m in r.text[:5000] for m in BLOCK_MARKERS):
            raise Blocked(f"{urlparse(url).netloc} served a firewall block page")
        r.raise_for_status()
        return r
