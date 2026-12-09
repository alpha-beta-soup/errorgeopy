import sqlite3
import threading
import time

import pytest
from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint

from errorgeopy import Cache
from errorgeopy.cache import canonical

from .conftest import make_location


def test_canonical():
    assert canonical(GeopyPoint(-41.2, 174.9)) == [-41.2, 174.9, 0.0]
    assert canonical((-41.2, 174.9)) == [-41.2, 174.9]
    assert canonical({"b": 1, "a": (1, 2)}) == {"a": [1, 2], "b": 1}
    assert canonical({1, 2}) == [1, 2]
    assert canonical("q") == "q" and canonical(None) is None
    assert canonical(object()).startswith("<object")


def test_key_is_stable_and_sensitive():
    key = Cache.key("Nominatim", {"user_agent": "x"}, "geocode", {"a": 1}, "q")
    assert key == Cache.key("Nominatim", {"user_agent": "x"}, "geocode", {"a": 1}, "q")
    assert len(key) == 64
    assert key != Cache.key("Photon", {"user_agent": "x"}, "geocode", {"a": 1}, "q")
    assert key != Cache.key("Nominatim", {"user_agent": "y"}, "geocode", {"a": 1}, "q")
    assert key != Cache.key("Nominatim", {"user_agent": "x"}, "reverse", {"a": 1}, "q")
    assert key != Cache.key("Nominatim", {"user_agent": "x"}, "geocode", {"a": 2}, "q")
    assert key != Cache.key("Nominatim", {"user_agent": "x"}, "geocode", {"a": 1}, "r")
    # equal queries in different spellings hash equally
    assert Cache.key("N", {}, "reverse", {}, GeopyPoint(1, 2)) == Cache.key(
        "N", {}, "reverse", {}, (1.0, 2.0, 0.0)
    )
    assert "x" not in key, "configuration is hashed, not stored"


def test_roundtrip():
    cache = Cache()
    assert repr(cache) == "Cache(':memory:', max_age=None)"
    assert cache.get("k") is None
    locations = [
        make_location("a", -41.2, 174.9, {"place_rank": 30, "nested": {"x": [1, 2]}}),
        GeopyLocation("b", GeopyPoint(-41.3, 174.8, 1.5), {}),
    ]
    assert cache.put("k", locations)
    loaded = cache.get("k")
    assert loaded == locations
    assert loaded is not None and loaded[1].point.altitude == 1.5
    assert loaded[0].raw == {"place_rank": 30, "nested": {"x": [1, 2]}}
    assert len(cache) == 1
    cache.put("k", [])
    assert cache.get("k") == [], "no match is a cached answer"
    assert len(cache) == 1
    cache.clear()
    assert len(cache) == 0


def test_persists_on_disk(tmp_path):
    path = tmp_path / "c.sqlite"
    with Cache(path) as cache:
        cache.put("k", [make_location("a", 0, 0)])
    with Cache(path) as cache:
        assert cache.path == str(path)
        loaded = cache.get("k")
        assert loaded is not None and loaded[0].address == "a"


def test_max_age(monkeypatch):
    with pytest.raises(ValueError):
        Cache(max_age=-1)
    cache = Cache(max_age=10)
    assert cache.max_age == 10
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    cache.put("k", [make_location("a", 0, 0)])
    monkeypatch.setattr(time, "time", lambda: now + 9)
    assert cache.get("k") is not None
    monkeypatch.setattr(time, "time", lambda: now + 11)
    assert cache.get("k") is None, "expired"
    assert len(cache) == 0, "and removed"


def test_unserialisable_raw_is_not_cached():
    cache = Cache()
    with pytest.warns(UserWarning, match="not cached"):
        assert not cache.put("k", [make_location("a", 0, 0, {"x": object()})])
    assert cache.get("k") is None


def test_thread_safety():
    cache = Cache()
    errors: list[BaseException] = []

    def work(n: int) -> None:
        try:
            for i in range(50):
                cache.put(f"{n}-{i}", [make_location(str(i), 0, 0)])
                assert cache.get(f"{n}-{i}") is not None
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(cache) == 200


def test_closed_cache_is_unusable():
    cache = Cache()
    cache.close()
    with pytest.raises(sqlite3.ProgrammingError):
        cache.get("k")
