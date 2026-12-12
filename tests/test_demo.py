"""The interactive demo's server (docs/demo.py): providers switched on and
off and their candidate counts, without asking the providers again."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import geopy.exc
import pytest
from geopy.geocoders.base import Geocoder as GeopyGeocoder
from geopy.location import Location as GeopyLocation

from errorgeopy import Geocoder, GeocoderPool

from .conftest import make_location

DEMO_PATH = Path(__file__).resolve().parents[1] / "docs" / "demo.py"


@pytest.fixture(scope="module")
def demo_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("errorgeopy_demo", DEMO_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Listing(GeopyGeocoder):  # type: ignore[misc]
    """Returns ``n`` locations in a row, recording every call; geopy-shaped
    without a ``limit`` parameter."""

    def __init__(self, n: int, lon: float = 174.9, fail: bool = False) -> None:
        super().__init__()
        self.n = n
        self.lon = lon
        self.fail = fail
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []

    def _locations(self) -> list[GeopyLocation]:
        return [
            make_location(f"answer {i}", -41.2 + i * 0.001, self.lon)
            for i in range(self.n)
        ]

    def geocode(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        self.calls.append(("geocode", query, {"exactly_one": exactly_one, **kwargs}))
        if self.fail:
            raise geopy.exc.GeocoderUnavailable("down")
        found = self._locations()
        if exactly_one:
            return found[0] if found else None
        return found

    def reverse(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        self.calls.append(("reverse", query, {"exactly_one": exactly_one, **kwargs}))
        if self.fail:
            raise geopy.exc.GeocoderUnavailable("down")
        found = self._locations()
        if exactly_one:
            return found[0] if found else None
        return found


class Limited(Listing):
    """A Listing whose ``geocode`` takes a ``limit``, as Nominatim's does."""

    def geocode(
        self,
        query: Any,
        *,
        exactly_one: bool = True,
        limit: int | None = None,
        **kwargs: Any,
    ) -> Any:
        found = super().geocode(query, exactly_one=exactly_one, **kwargs)
        self.calls[-1][2]["limit"] = limit
        return found if exactly_one or limit is None else found[:limit]


NO_RETRY = {"limits": {"max_retries": 0}}


@pytest.fixture
def fakes() -> dict[str, Listing]:
    return {
        "A": Limited(10, 174.90),
        "B": Listing(5, 174.91),
        "C": Listing(3, 174.92),
    }


@pytest.fixture
def demo(demo_module: ModuleType, fakes: dict[str, Listing]) -> Any:
    pool = GeocoderPool(
        geocoders=[
            Geocoder("A", {"geocode": {"exactly_one": False, "limit": 3}}, fakes["A"]),
            Geocoder("B", {"geocode": {"exactly_one": False}}, fakes["B"]),
            Geocoder("C", NO_RETRY, fakes["C"]),
        ]
    )
    return demo_module.Demo(pool)


def test_provider_info(demo: Any, demo_module: ModuleType) -> None:
    assert demo.provider_info() == [
        {"name": "A", "service": "Limited", "limit": True, "results": 3},
        {
            "name": "B",
            "service": "Listing",
            "limit": False,
            "results": demo_module.MAX_RESULTS,
        },
        {"name": "C", "service": "Listing", "limit": False, "results": 1},
    ]


def test_each_provider_asked_once_for_the_most(
    demo: Any, demo_module: ModuleType, fakes: dict[str, Listing]
) -> None:
    result, errors = demo.geocode("q")
    assert errors == []
    assert result.query == "q"
    assert [c.provider for c in result].count("A") == 10
    assert [c.provider for c in result].count("B") == 5
    assert [c.provider for c in result].count("C") == 3
    # A takes a limit, so it is asked for the most; the others cannot be
    assert fakes["A"].calls == [
        ("geocode", "q", {"exactly_one": False, "limit": demo_module.MAX_RESULTS})
    ]
    assert fakes["B"].calls == [("geocode", "q", {"exactly_one": False})]


def test_counts_keep_top_ranked_and_toggles_ask_nobody(
    demo: Any, fakes: dict[str, Listing]
) -> None:
    demo.geocode("q")
    result, _ = demo.geocode("q", counts={"A": 2, "B": 1})
    assert [(c.provider, c.rank) for c in result] == [
        ("A", 0),
        ("A", 1),
        ("B", 0),
        ("C", 0),
        ("C", 1),
        ("C", 2),
    ]
    result, _ = demo.geocode("q", providers=["C"], counts={"C": 2})
    assert result.providers == ["C"]
    assert len(result) == 2
    assert demo.geocode("q", providers=[])[0].candidates == []
    assert all(len(f.calls) == 1 for f in fakes.values()), "nobody asked again"


def test_switched_off_providers_are_not_asked(
    demo: Any, fakes: dict[str, Listing]
) -> None:
    demo.geocode("new", providers=["A"])
    assert len(fakes["A"].calls) == 1
    assert not fakes["B"].calls and not fakes["C"].calls
    demo.geocode("new", providers=["A", "B"])
    assert len(fakes["A"].calls) == 1 and len(fakes["B"].calls) == 1
    assert demo.returned("geocode", "new") == {"A": 10, "B": 5}


def test_failures_are_reported_and_remembered(
    demo: Any, fakes: dict[str, Listing]
) -> None:
    fakes["C"].fail = True
    result, errors = demo.geocode("q")
    assert result.providers == ["A", "B"]
    assert len(errors) == 1 and errors[0].startswith("C: GeocoderUnavailable")
    assert (result.asked, result.no_match, result.failed) == (
        ["A", "B", "C"],
        [],
        ["C"],
    )
    _, again = demo.geocode("q", counts={"A": 1})
    assert again == errors
    assert len(fakes["C"].calls) == 1, "a failure is not retried on every change"
    fakes["B"].n = 0
    result, _ = demo.reverse(-41.2, 174.9)
    assert result.no_match == ["B"] and result.failed == ["C"]
    assert result.response_rate == 1 / 3


def test_reverse_with_providers(demo: Any, fakes: dict[str, Listing]) -> None:
    result, errors = demo.reverse(-41.2, 174.9, providers=["B", "C"])
    assert errors == []
    assert result.query == (-41.2, 174.9)
    assert result.providers == ["B", "C"]
    assert len(result) == 2, "reverse keeps each provider's configured answer"
    assert not fakes["A"].calls


def test_geocode_payload_carries_counts(demo: Any, demo_module: ModuleType) -> None:
    payload = demo_module.geocode_payload(
        demo, "q", 1000, 1000, False, None, providers=["A", "B"], counts={"A": 2}
    )
    assert payload["providers"] == ["A", "B"]
    assert len(payload["candidates"]["features"]) == 2 + 5
    assert payload["returned"] == {"A": 10, "B": 5}
    assert payload["asked"] == payload["answered"] == ["A", "B"]
    assert payload["no_match"] == payload["failed"] == []
    # the complete-linkage tree over the same candidates, for the dendrogram
    tree = payload["linkage"]
    assert len(tree) == len(payload["candidates"]["features"]) - 1
    assert [row[2] for row in tree] == sorted(row[2] for row in tree)
    assert [round(row[2]) for row in tree] == payload["merge_distances"]
    one = demo_module.geocode_payload(
        demo, "q", 1000, 1000, False, None, providers=["A"], counts={"A": 1}
    )
    assert one["linkage"] == []


def test_counts_parameter(demo_module: ModuleType) -> None:
    assert demo_module._counts(None) is None
    assert demo_module._counts('{"A": 2}') == {"A": 2}
    for bad in ('{"A": 0}', '{"A": 1.5}', '{"A": true}', "[1]"):
        with pytest.raises(ValueError):
            demo_module._counts(bad)


@pytest.fixture
def server(demo: Any, demo_module: ModuleType) -> Iterator[str]:
    from http.server import ThreadingHTTPServer

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), demo_module.make_handler(demo))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _get(url: str) -> tuple[int, Any]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def test_http_api(server: str) -> None:
    status, info = _get(server + "/api/providers")
    assert status == 200
    assert [p["name"] for p in info["providers"]] == ["A", "B", "C"]
    query = urllib.parse.urlencode(
        {"q": "q", "providers": "A,C", "counts": json.dumps({"A": 1, "C": 2})}
    )
    status, payload = _get(server + "/api/geocode?" + query)
    assert status == 200
    assert payload["providers"] == ["A", "C"]
    assert len(payload["candidates"]["features"]) == 3
    status, payload = _get(server + "/api/reverse?lat=-41.2&lon=174.9&providers=B")
    assert status == 200 and payload["providers"] == ["B"]
    status, payload = _get(server + "/api/geocode?q=q&counts=" + "%7B%22A%22%3A0%7D")
    assert status == 400 and "counts" in payload["error"]


def test_geocode_payload_shapes(demo: Any, demo_module: ModuleType) -> None:
    payload = demo_module.geocode_payload(
        demo, "q", 1000, 1000, False, None, providers=["A", "B", "C"]
    )
    # The fakes lie on three meridians, a degree of latitude apart at most.
    assert payload["ellipse"]["type"] == "Polygon"
    assert set(payload["ellipse_axes"]) == {"semi_major", "semi_minor", "bearing"}
    assert payload["medoid_circle"]["type"] == "Polygon"
    assert payload["medoid_radius"] > 0
    assert payload["mbc"]["type"] == "Polygon"
    # The fakes send no boxes.
    assert all(
        f["properties"]["bbox"] is None for f in payload["candidates"]["features"]
    )


def test_shapes_too_large_to_draw(demo_module: ModuleType) -> None:
    assert demo_module.shape(None, 3_000_000.0) == {"too_large": 3_000_000.0}
    assert demo_module.shape(None, 10.0) is None
