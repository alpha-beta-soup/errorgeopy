"""An on-disk cache of geocoding responses, so that re-running a batch, or
geocoding the same address twice, costs nothing and sends no requests.

The cache is a single SQLite file (or ``":memory:"``), needs nothing beyond
the standard library, and is safe to share between threads. Entries are keyed
by a hash of the provider, its configuration, the method, the keyword
arguments and the query, so a changed ``country_codes`` or a different server
never returns a stale answer; API keys contribute to the hash but are not
stored. Each entry holds enough to rebuild the ``geopy.location.Location``
objects exactly: address, coordinates and the raw response. Empty answers are
cached, because "no match" is an answer; failures are not.

Pass a path or a :class:`Cache` to :class:`~errorgeopy.GeocoderPool` to use
one.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import warnings
from collections.abc import Iterable, Mapping
from typing import Any

from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    key TEXT PRIMARY KEY,
    created REAL NOT NULL,
    value TEXT NOT NULL
)
"""


def canonical(value: Any) -> Any:
    """A JSON-serialisable stand-in for a query or argument value, so that
    equal queries hash equally: ``geopy.point.Point`` becomes
    ``[latitude, longitude, altitude]``, tuples become lists, mappings have
    their keys sorted, and anything else unknown becomes its ``str``."""
    if isinstance(value, GeopyPoint):
        return [value.latitude, value.longitude, value.altitude]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Mapping):
        return {str(k): canonical(v) for k, v in sorted(value.items(), key=str)}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [canonical(v) for v in value]
        return sorted(items, key=repr) if isinstance(value, (set, frozenset)) else items
    return str(value)


def _dump(location: GeopyLocation) -> dict[str, Any]:
    point = location.point
    return {
        "address": location.address,
        "point": [point.latitude, point.longitude, point.altitude],
        "raw": location.raw,
    }


def _load(entry: Mapping[str, Any]) -> GeopyLocation:
    return GeopyLocation(entry["address"], GeopyPoint(*entry["point"]), entry["raw"])


class Cache:
    """A cache of geocoding responses in a SQLite database.

    Args:
        path: the database file, created if missing; ``":memory:"`` (the
            default) for a cache that lives only as long as this object.
        max_age: entries older than this many seconds are treated as
            missing and removed. None (the default) keeps entries forever;
            geocoders' answers do change over time, so consider a limit for
            a long-lived cache.
    """

    def __init__(
        self, path: str | os.PathLike[str] = ":memory:", max_age: float | None = None
    ) -> None:
        if max_age is not None and max_age < 0:
            raise ValueError("max_age must be non-negative")
        self._path = str(path)
        self._max_age = max_age
        self._lock = threading.Lock()
        self._connection = sqlite3.connect(self._path, check_same_thread=False)
        with self._lock, self._connection:
            self._connection.execute(_SCHEMA)

    def __repr__(self) -> str:
        return f"Cache({self._path!r}, max_age={self._max_age!r})"

    def __len__(self) -> int:
        with self._lock:
            row = self._connection.execute("SELECT COUNT(*) FROM entries").fetchone()
        count: int = row[0]
        return count

    def __enter__(self) -> Cache:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def path(self) -> str:
        """The database file, or ``":memory:"``."""
        return self._path

    @property
    def max_age(self) -> float | None:
        """The age in seconds beyond which entries are ignored, or None."""
        return self._max_age

    @staticmethod
    def key(
        service: str,
        config: Mapping[str, Any],
        method: str,
        kwargs: Mapping[str, Any],
        query: Any,
    ) -> str:
        """The cache key for a request: a SHA-256 hash of the geopy service
        name, the geocoder's constructor configuration (so secrets and
        server addresses contribute without being stored), the method, its
        keyword arguments and the query."""
        payload = json.dumps(
            [service, canonical(config), method, canonical(kwargs), canonical(query)],
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> list[GeopyLocation] | None:
        """The cached locations for ``key``, or None if there are none or
        the entry is older than :attr:`max_age`. An empty list is a cached
        "no match"."""
        with self._lock:
            row = self._connection.execute(
                "SELECT created, value FROM entries WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                return None
            created, value = row
            if self._max_age is not None and time.time() - created > self._max_age:
                with self._connection:
                    self._connection.execute(
                        "DELETE FROM entries WHERE key = ?", (key,)
                    )
                return None
        return [_load(entry) for entry in json.loads(value)]

    def put(self, key: str, locations: Iterable[GeopyLocation]) -> bool:
        """Caches ``locations`` under ``key``, replacing any existing entry.
        Returns False, with a warning, if a raw response cannot be
        serialised as JSON, in which case nothing is stored."""
        try:
            value = json.dumps([_dump(loc) for loc in locations])
        except (TypeError, ValueError) as exc:
            warnings.warn(
                f"response not cached, not JSON-serialisable: {exc}", stacklevel=2
            )
            return False
        with self._lock, self._connection:
            self._connection.execute(
                "INSERT OR REPLACE INTO entries (key, created, value) VALUES (?, ?, ?)",
                (key, time.time(), value),
            )
        return True

    def clear(self) -> None:
        """Removes every entry."""
        with self._lock, self._connection:
            self._connection.execute("DELETE FROM entries")

    def close(self) -> None:
        """Closes the database. The cache cannot be used afterwards."""
        with self._lock:
            self._connection.close()
