"""Manual, opt-in downloads with a small file cache. Nothing here runs on a schedule."""
import hashlib
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .series import DataError

AGENT = "NodeLab (local simulation tool)"


@dataclass
class Raw:
    body: bytes
    url: str
    retrieved: datetime
    stale: bool = False
    path: Path | None = None

    def forget(self):
        """Drop a cached response that turned out to be unusable."""
        if self.path:
            self.path.unlink(missing_ok=True)

    @property
    def sha256(self):
        return hashlib.sha256(self.body).hexdigest()

    def json(self):
        try:
            return json.loads(self.body)
        except ValueError as e:
            raise DataError("Svaret är inte giltig JSON.") from e


class Client:
    def __init__(self, cache=None, transport=None, timeout=15, now=time.time):
        self.cache = Path(cache or os.environ.get("NODELAB_CACHE") or Path.home() / ".cache/nodelab")
        self.http = httpx.Client(transport=transport, timeout=timeout, headers={"User-Agent": AGENT})
        self.now = now

    def get(self, url, max_age_s):
        """Fresh cache, else network, else old cache marked stale, else DataError."""
        path = self.cache / (hashlib.sha256(url.encode()).hexdigest() + ".json")
        old = self._read(path, url)
        if old and self.now() - old.retrieved.timestamp() < max_age_s:
            return old
        try:
            r = self.http.get(url)
            r.raise_for_status()
            r.json()
        except (httpx.HTTPError, ValueError) as e:
            if old:
                old.stale = True
                return old
            raise DataError(_explain(e)) from e
        raw = Raw(r.content, url, datetime.fromtimestamp(self.now(), timezone.utc), path=path)
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            old_files = sorted(self.cache.glob("*.json"), key=lambda p: p.stat().st_mtime)
            for p in old_files[:-400]:      # keep the folder small on a shared server
                p.unlink(missing_ok=True)
            path.write_bytes(json.dumps(dict(url=url, t=self.now())).encode() + b"\n" + raw.body)
        except OSError:
            pass        # a read-only disk must not stop a run
        return raw

    @staticmethod
    def _read(path, url):
        try:
            head, body = path.read_bytes().split(b"\n", 1)
            h = json.loads(head)
            json.loads(body)
            if h["url"] == url:
                return Raw(body, url, datetime.fromtimestamp(h["t"], timezone.utc), path=path)
        except (OSError, ValueError, KeyError):
            pass
        return None


def _explain(e):
    if isinstance(e, httpx.TimeoutException):
        return "Källan svarade inte i tid."
    if isinstance(e, httpx.HTTPStatusError):
        c = e.response.status_code
        return "Källan har inga data för valet ännu." if c == 404 else f"Källan svarade med fel {c}."
    if isinstance(e, httpx.HTTPError):
        return "Det gick inte att nå källan."
    return "Svaret är inte giltig JSON."
