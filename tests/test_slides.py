"""The slide deck's server (docs/slides.py), with fake providers: what each
slide is sent, the batch report and its sentences, and the HTTP routes."""

from __future__ import annotations

import ast
import importlib.util
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from errorgeopy import Geocoder, GeocoderPool

from .test_demo import NO_RETRY, Limited, Listing

SLIDES_PATH = Path(__file__).resolve().parents[1] / "docs" / "slides.py"


@pytest.fixture(scope="module")
def slides() -> ModuleType:
    spec = importlib.util.spec_from_file_location("errorgeopy_slides", SLIDES_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Picky(Listing):
    """A Listing that finds nothing for queries mentioning "nowhere"."""

    def geocode(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        if "nowhere" in str(query):
            self.calls.append(("geocode", query, {"exactly_one": exactly_one}))
            return [] if not exactly_one else None
        return super().geocode(query, exactly_one=exactly_one, **kwargs)


@pytest.fixture
def fakes() -> dict[str, Listing]:
    # A, B and C within a kilometre or two of each other; D some 90 km east.
    return {
        "A": Limited(4, 174.90),
        "B": Listing(2, 174.91),
        "C": Picky(1, 174.92),
        "D": Listing(1, 176.0),
    }


@pytest.fixture
def demo(slides: ModuleType, fakes: dict[str, Listing]) -> Any:
    pool = GeocoderPool(
        geocoders=[
            Geocoder("A", {"geocode": {"exactly_one": False, "limit": 3}}, fakes["A"]),
            Geocoder("B", {"geocode": {"exactly_one": False}}, fakes["B"]),
            Geocoder("C", NO_RETRY, fakes["C"]),
            Geocoder("D", NO_RETRY, fakes["D"]),
        ]
    )
    return slides.Demo(pool)


def test_geocode_slide(slides: ModuleType, demo: Any) -> None:
    payload = slides.geocode_slide(demo, "q", "all", distance=2000)
    features = payload["candidates"]["features"]
    # each provider's configured count: A asks for 3, B for many, C and D one
    assert [f["properties"]["provider"] for f in features] == [
        "A",
        "A",
        "A",
        "B",
        "B",
        "C",
        "D",
    ]
    assert [f["properties"]["index"] for f in features] == list(range(7))
    medoid = features[payload["medoid"]]["properties"]
    assert medoid["medoid_distance"] == 0 and medoid["within"]
    assert features[-1]["properties"]["within"] is False, "D is far away"
    assert payload["agreement"] == pytest.approx(6 / 7)
    assert payload["mbc"]["type"] == "Polygon"
    assert len(payload["centroid"]) == 2
    assert [v["key"] for v in payload["views"]] == list(slides.VIEWS)
    first = payload["first"]
    assert first["odd_one_out"] == "D"
    assert first["dissent"][0]["provider"] == "D"
    assert first["dissent"][0]["mbc_shrink"] > 10_000
    assert [features[i]["properties"]["rank"] for i in first["indices"]] == [0] * 4
    assert payload["asked"] == payload["answered"] == ["A", "B", "C", "D"]
    assert payload["providers"] == ["A", "B", "C", "D"]
    assert payload["response_rate"] == 1.0
    assert set(features[0]["properties"]["components"]) == set(
        payload["compared_components"]
    )
    # D is on its own at a 1 km neighbourhood; each cluster has a medoid
    labels = {f["properties"]["cluster"] for f in features}
    assert len(payload["clusters"]) == len(labels) >= 2
    for cluster in payload["clusters"]:
        assert features[cluster["medoid"]]["properties"]["cluster"] == cluster["label"]


def test_views_and_view_errors(slides: ModuleType, demo: Any) -> None:
    payload = slides.geocode_slide(demo, "q", "first")
    assert payload["expr"] == payload["first_expr"] == "result.first_choices()"
    assert len(payload["candidates"]["features"]) == 4
    rows = {v["key"]: v for v in payload["views"]}
    assert rows["all"]["candidates"] == 7 and rows["first"]["candidates"] == 4
    # the fakes report no precision or confidence
    assert rows["street"]["candidates"] == rows["confident"]["candidates"] == 0
    assert rows["street"]["mbc_radius"] is None and rows["street"]["medoid"] is None
    with pytest.raises(ValueError, match="unknown view"):
        slides.geocode_slide(demo, "q", "nonsense")
    with pytest.raises(ValueError):
        slides.geocode_slide(demo, "q", epsilon=0)


def test_slides_ask_each_provider_once(
    slides: ModuleType, demo: Any, fakes: dict[str, Listing]
) -> None:
    for view in slides.VIEWS:
        slides.geocode_slide(demo, "q", view, distance=50, epsilon=5000)
    slides.batch_slide(demo, ["q", "r"], [])
    assert [len(f.calls) for f in fakes.values()] == [2, 2, 2, 2]


def test_no_match_is_reported(slides: ModuleType, demo: Any) -> None:
    payload = slides.geocode_slide(demo, "nowhere at all")
    assert payload["no_match"] == ["C"]
    assert payload["response_rate"] == 0.75


def test_reverse_slide(slides: ModuleType, demo: Any) -> None:
    payload = slides.reverse_slide(demo, -41.2, 174.9, expect="answer 0")
    features = payload["candidates"]["features"]
    assert [f["properties"]["provider"] for f in features] == ["A", "B", "C", "D"]
    assert features[0]["properties"]["displacement"] == pytest.approx(0, abs=1)
    assert features[3]["properties"]["displacement"] > 50_000
    assert payload["similarity"] == 1.0, "every fake answers 'answer 0'"
    assert payload["distinct"] == 1
    assert payload["consensus"] == 0 and features[0]["properties"]["consensus"]
    assert {e["provider"] for e in payload["extract"]} == {"A", "B", "C", "D"}
    assert all(e["score"] == 100 for e in payload["extract"])
    assert payload["common_tokens"] == ["answer", "0"]
    assert slides.reverse_slide(demo, -41.2, 174.9)["extract"] == []
    with pytest.raises(ValueError):
        slides.reverse_slide(demo, 91, 0)


def test_parse_queries_and_flags(slides: ModuleType) -> None:
    assert slides.parse_queries(" a \n\nb|a\n") == ["a", "b"]
    with pytest.raises(ValueError, match="no queries"):
        slides.parse_queries("\n \n")
    with pytest.raises(ValueError, match="at most"):
        slides.parse_queries("\n".join(str(i) for i in range(slides.MAX_BATCH + 1)))
    flags = slides.parse_flags("contradiction>0.3, agreement<0.6,,providers<2")
    assert [str(f) for f in flags] == [
        "contradiction>0.3",
        "agreement<0.6",
        "providers<2",
    ]
    with pytest.raises(ValueError, match="not a metric"):
        slides.parse_flags("wobble>1")


def test_batch_slide(slides: ModuleType, demo: Any) -> None:
    flags = slides.parse_flags("agreement<0.9,providers<4")
    payload = slides.batch_slide(demo, ["one", "nowhere", "two"], flags)
    rows = {row["query"]: row for row in payload["rows"]}
    assert rows["one"]["providers"] == ["A", "B", "C", "D"]
    assert rows["one"]["odd_one_out"] == "D"
    assert rows["one"]["agreement"] == 0.75
    assert rows["one"]["flags"] == ["agreement<0.9"]
    assert rows["nowhere"]["no_match"] == ["C"]
    assert rows["nowhere"]["flags"] == ["agreement<0.9", "providers<4"]
    providers = {p["provider"]: p for p in payload["providers"]}
    assert providers["D"]["odd_one_out"] == 3 and providers["D"]["compared"] == 3
    assert providers["C"]["no_match"] == 1 and providers["C"]["answer_rate"] == 2 / 3
    assert providers["A"]["precisions"]["unknown"] == 3
    pairs = payload["pairs"]
    assert pairs["names"] == ["A", "B", "C", "D"]
    assert [pairs["median"][i][i] for i in range(4)] == [0, 0, 0, 0]
    assert pairs["median"][0][3] == pairs["median"][3][0] > 50_000
    assert pairs["shared"][0][2] == 2 and pairs["shared"][0][0] is None
    text = " ".join(payload["conclusions"])
    assert "D was the odd one out most often: 3 times in 3 comparable queries" in text
    assert "C found nothing for 1 of 3 queries." in text
    assert "3 of 3 queries would go to a person" in text
    assert "3 queries is a small sample" in payload["caveat"]


def test_conclusions_hold_back(slides: ModuleType, demo: Any) -> None:
    """With two providers nothing is compared, so no one is closest to the
    consensus or the odd one out, and nothing is flagged."""
    payload = slides.batch_slide(demo, ["one"], [], providers=["A", "B"])
    said = payload["conclusions"]
    assert said[0].startswith("Too few queries")
    assert not any("odd one out" in s for s in said)
    assert said[-1] == "None of the 1 queries met a flag condition."


def test_metres(slides: ModuleType) -> None:
    assert [slides.metres(m) for m in (None, 12.4, 3400, 1_234_000)] == [
        "n/a",
        "12 m",
        "3.4 km",
        "1,234 km",
    ]


def test_pool_code_is_python(slides: ModuleType) -> None:
    code = slides.pool_code(None)
    tree = ast.parse(code)
    config = ast.literal_eval(tree.body[-1].value.args[0])
    assert list(config) == list(slides.DEMO_CONFIG)
    for name, settings in config.items():
        assert settings["geocode"] == slides.DEMO_CONFIG[name]["geocode"]
    assert 'GeocoderPool.fromfile("mine.yml")' in slides.pool_code(Path("a/mine.yml"))


@pytest.fixture
def server(slides: ModuleType, demo: Any) -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), slides.make_handler(demo))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _get(url: str) -> tuple[int, str, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.headers["Content-Type"], response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers["Content-Type"], exc.read()


def test_http_routes(server: str, slides: ModuleType) -> None:
    for path, kind in (
        ("/", "text/html"),
        ("/slides.js", "text/javascript"),
        ("/slides.css", "text/css"),
    ):
        status, content_type, body = _get(server + path)
        assert status == 200 and content_type.startswith(kind) and body
    status, _, body = _get(server + "/api/slides/config")
    config = json.loads(body)
    assert status == 200
    assert [p["name"] for p in config["providers"]] == ["A", "B", "C", "D"]
    assert config["defaults"]["batch"] == slides.DEFAULTS["batch"]
    assert set(config["views"]) == set(slides.VIEWS)
    query = urllib.parse.urlencode({"q": "q", "view": "first", "distance": 100})
    status, _, body = _get(server + "/api/slides/geocode?" + query)
    assert status == 200 and len(json.loads(body)["candidates"]["features"]) == 4
    status, _, body = _get(server + "/api/slides/reverse?lat=-41.2&lon=174.9")
    assert status == 200 and json.loads(body)["consensus"] == 0
    query = urllib.parse.urlencode({"queries": "a\nb", "flags": "providers<2"})
    status, _, body = _get(server + "/api/slides/batch?" + query)
    assert status == 200 and len(json.loads(body)["rows"]) == 2
    # the demo's own API is still there
    status, _, body = _get(server + "/api/providers")
    assert status == 200 and len(json.loads(body)["providers"]) == 4


def test_http_errors(server: str) -> None:
    status, _, body = _get(server + "/api/slides/batch?flags=x&queries=a")
    assert status == 400 and "not METRIC" in json.loads(body)["error"]
    status, _, _ = _get(server + "/api/slides/geocode")
    assert status == 400
    status, _, _ = _get(server + "/api/slides/geocode?q=q&distance=nan")
    assert status == 400
    status, _, _ = _get(server + "/api/slides/reverse?lat=x&lon=1")
    assert status == 400
    status, _, _ = _get(server + "/api/slides/nothing")
    assert status == 404
    status, _, _ = _get(server + "/nothing.js")
    assert status == 404


def test_conclusions_name_ties_and_shared_data(slides: ModuleType) -> None:
    """Two providers that always give the same point tie for closest to the
    consensus, and the sentences say their agreement is not independent."""
    pool = GeocoderPool(
        geocoders=[
            Geocoder("E", NO_RETRY, Listing(1, 174.90)),
            Geocoder("F", NO_RETRY, Listing(1, 174.90)),
            Geocoder("G", NO_RETRY, Listing(1, 174.95)),
        ]
    )
    payload = slides.batch_slide(slides.Demo(pool), ["one", "two"], [])
    text = " ".join(payload["conclusions"])
    assert "E's and F's first choices sat closest to the consensus" in text
    assert "G's sat furthest" in text
    assert "E and F usually gave the same point" in text
    assert "G was the odd one out most often: 2 times in 2 comparable" in text
