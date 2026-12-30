"""Public snapshots are read-only and pinned to the approved synthetic course."""
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from threading import Lock
from time import monotonic
from typing import Protocol

from .box import Box, Unavailable
from .pack import Pack, SAMPLE, parse


class Provider(Protocol):
    def read(self) -> bytes: ...


class Fixture:
    def read(self):
        return SAMPLE.read_bytes()


class Connector:
    def read(self):
        return Box.configured().read()


def source() -> Provider:
    mode = os.getenv("ROW151_SOURCE", "local")
    if mode not in ("local", "box"):
        raise ValueError("Invalid source")
    return Connector() if mode == "box" else Fixture()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Snapshot:
    pack: Pack
    status: str
    verified_at: str

    def meta(self):
        return {"status": self.status, "verified_at": self.verified_at}


class PublicCache:
    def __init__(self, provider, ttl=120, clock=monotonic):
        self.local = Snapshot(parse(Fixture().read(), public=True), "local", now())
        self.provider = provider
        self.ttl, self.clock = ttl, clock
        self.lock = Lock()
        self.latest = None
        self.failed = False
        self.refresh_at = 0

    def get(self):
        if isinstance(self.provider, Fixture):
            return self.local
        with self.lock:
            if self.clock() >= self.refresh_at:
                try:
                    pack = parse(self.provider.read(), public=True)
                except (Unavailable, OSError, ValueError):
                    self.failed = True
                    self.refresh_at = self.clock() + 20
                else:
                    self.latest = Snapshot(pack, "fresh", now())
                    self.failed = False
                    self.refresh_at = self.clock() + self.ttl
                    return self.latest
            return self._snapshot()

    def _snapshot(self):
        if isinstance(self.provider, Fixture):
            return self.local
        previous = self.latest or self.local
        status = "cached"
        if self.failed:
            status = "stale" if self.latest else "fallback"
        return Snapshot(previous.pack, status, previous.verified_at)

    def peek(self):
        """Read the last verified in-memory snapshot without a provider refresh."""
        with self.lock:
            return self._snapshot()
