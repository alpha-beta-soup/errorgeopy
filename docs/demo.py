"""A small interactive demo: a local web page that geocodes what you type
across a pool of providers and maps the disagreement. Run from the repository
root (the package's dependencies must be installed, the package itself
need not be), then open the address it prints::

    python docs/demo.py                                  # free default providers
    python docs/demo.py --config config.yml --cache demo.sqlite

The page shows every candidate coloured by provider, the medoid, the minimum
bounding circle and the convex hull, with the agreement score and DBSCAN
clusters recomputed as you move the sliders. Clicking the map reverse
geocodes that point. Providers can be switched off, and the number of
candidates taken from each set, without asking the providers again: each is
asked once per query for up to :data:`MAX_RESULTS` candidates, and the page
keeps the top-ranked ones. Responses are cached (in memory unless
``--cache`` names a file).

The server is the standard library's; the page uses Leaflet and OpenStreetMap
tiles from the web. It is a demonstration, not a service: do not expose it
beyond your own machine.
"""

from __future__ import annotations

import argparse
import inspect
import json
import logging
import sys
import threading
import webbrowser
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from shapely.geometry import mapping
from shapely.geometry.base import BaseGeometry

# Run from a checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import geopy.exc  # noqa: E402

from errorgeopy import (  # noqa: E402
    Cache,
    Candidate,
    Geocode,
    Geocoder,
    GeocoderPool,
    ReverseGeocode,
)
from errorgeopy.geocoders import USER_AGENT  # noqa: E402

PAGE = Path(__file__).with_name("demo.html")
DEMO_CONFIG = {
    "Nominatim": {
        "user_agent": USER_AGENT,
        "timeout": 10,
        "geocode": {"exactly_one": False, "limit": 5},
    },
    "ArcGIS": {
        "user_agent": USER_AGENT,
        "timeout": 10,
        "geocode": {"exactly_one": False},
    },
    "Photon": {
        "user_agent": USER_AGENT,
        "timeout": 10,
        "geocode": {"exactly_one": False, "limit": 5},
    },
}
"""The free providers, each asked for several forward candidates so there is
disagreement to look at; reverse geocoding keeps one answer per provider."""

MAX_RESULTS = 10
"""The most forward candidates the demo asks any provider for. The page
keeps each provider's top-ranked ones, up to the number set for it."""

Payload = dict[str, Any]
Answers = tuple[list[Candidate], "str | None"]
"""One provider's candidates for one query, and its error message if it
failed (then the list is empty)."""


def geometry(geom: BaseGeometry | None) -> Payload | None:
    """A shapely geometry as a GeoJSON geometry dictionary, or None."""
    return None if geom is None or geom.is_empty else dict(mapping(geom))


MAX_SHAPE_RADIUS = 2_500_000.0
"""Shapes larger than this (metres) are not sent: built in a projection
centred on the answers, they come apart at continental scale. As
``errorgeopy.explore.MAX_SHAPE_RADIUS``, which needs folium to import."""


def shape(geom: BaseGeometry | None, radius: float | None) -> Payload | None:
    """``geometry(geom)``, or ``{"too_large": radius}`` for a shape too
    large to draw."""
    if radius is not None and radius > MAX_SHAPE_RADIUS:
        return {"too_large": radius}
    return geometry(geom)


class Demo:
    """A pool, asked one provider at a time, plus the answers it has already
    produced, so that switching providers on and off, changing how many
    candidates each contributes or moving a slider recomputes the
    statistics without asking the providers again (the pool's cache does
    that for answers, but not for failures).

    Each provider is reached through a pool of its own that shares the
    main pool's cache; the provider's :class:`~errorgeopy.Geocoder`, and so
    its rate limit, is the same object in both.
    """

    def __init__(self, pool: GeocoderPool) -> None:
        self.pool = pool
        self._lock = threading.Lock()
        self._answers: dict[tuple[str, str, str], Answers] = {}
        self._single = {
            g.name: GeocoderPool(geocoders=[g], cache=pool.cache, skip_errors=False)
            for g in pool.geocoders
        }

    @property
    def providers(self) -> list[Geocoder]:
        return self.pool.geocoders

    def provider_info(self) -> list[Payload]:
        """Each provider's name and service, whether geopy lets it be asked
        for a number of results (``limit``), and how many forward candidates
        the configuration asks it for: its ``limit``, 1 when it asks for
        exactly one, or :data:`MAX_RESULTS` when it asks for several
        without a limit."""
        info = []
        for g in self.providers:
            kwargs = g.geocode_kwargs
            if kwargs.get("exactly_one", True):
                results = 1
            else:
                results = int(kwargs.get("limit") or MAX_RESULTS)
            info.append(
                {
                    "name": g.name,
                    "service": g.service,
                    "limit": _takes_limit(g),
                    "results": max(1, min(results, MAX_RESULTS)),
                }
            )
        return info

    def _ask(self, method: str, g: Geocoder, query: Any) -> Answers:
        single = self._single[g.name]
        try:
            if method == "geocode":
                extra: dict[str, Any] = {"exactly_one": False}
                if _takes_limit(g):
                    extra["limit"] = MAX_RESULTS
                result: Geocode | ReverseGeocode = single.geocode(query, **extra)
            else:
                result = single.reverse(query)
        except geopy.exc.GeocoderServiceError as exc:
            return [], f"{g.name}: {type(exc).__name__}: {exc}"
        return result.candidates, None

    def answers(
        self, method: str, query: Any, providers: Sequence[str] | None = None
    ) -> dict[str, Answers]:
        """Each named provider's answers to ``query`` (all providers by
        default), asking those not yet asked in parallel."""
        wanted = [g for g in self.providers if providers is None or g.name in providers]
        key = json.dumps(query)
        with self._lock:
            missing = [g for g in wanted if (method, g.name, key) not in self._answers]
        if missing:
            with ThreadPoolExecutor(max_workers=len(missing)) as executor:
                asked = list(
                    executor.map(lambda g: self._ask(method, g, query), missing)
                )
            with self._lock:
                for g, answer in zip(missing, asked, strict=True):
                    self._answers[(method, g.name, key)] = answer
        with self._lock:
            return {g.name: self._answers[(method, g.name, key)] for g in wanted}

    def geocode(
        self,
        query: str,
        providers: Sequence[str] | None = None,
        counts: Mapping[str, int] | None = None,
    ) -> tuple[Geocode, list[str]]:
        """Forward geocodes ``query`` with the named providers (all by
        default), keeping each provider's top ``counts[name]`` candidates
        (all of them when it has no count), in provider order."""
        found = self.answers("geocode", query, providers)
        candidates = [
            c
            for name, (cands, _) in found.items()
            for c in cands
            if counts is None or name not in counts or c.rank < counts[name]
        ]
        errors = [error for _, error in found.values() if error]
        return Geocode(candidates, query=query, **_responses(found)), errors

    def reverse(
        self, lat: float, lon: float, providers: Sequence[str] | None = None
    ) -> tuple[ReverseGeocode, list[str]]:
        """Reverse geocodes a point with the named providers (all by
        default), as each is configured."""
        found = self.answers("reverse", [lat, lon], providers)
        candidates = [c for cands, _ in found.values() for c in cands]
        errors = [error for _, error in found.values() if error]
        result = ReverseGeocode(candidates, query=(lat, lon), **_responses(found))
        return result, errors

    def returned(self, method: str, query: Any) -> dict[str, int]:
        """How many candidates each provider asked so far returned."""
        key = json.dumps(query)
        with self._lock:
            return {
                name: len(cands)
                for (m, name, k), (cands, _) in self._answers.items()
                if m == method and k == key
            }


def _responses(found: Mapping[str, Answers]) -> dict[str, list[str]]:
    """Which of the providers asked found no match and which failed, as the
    pool records them on its results (``asked``, ``no_match``, ``failed``).
    The demo asks each provider through a pool of its own and puts the
    answers together itself, so it fills these in the same way."""
    return {
        "asked": list(found),
        "no_match": [
            name for name, (cands, error) in found.items() if not cands and not error
        ],
        "failed": [name for name, (_, error) in found.items() if error],
    }


def _responses_payload(result: Geocode | ReverseGeocode) -> Payload:
    return {
        "asked": result.asked,
        "answered": result.answered,
        "no_match": result.no_match,
        "failed": result.failed,
    }


def _takes_limit(g: Geocoder) -> bool:
    """Whether geopy lets this provider's ``geocode`` be asked for a number
    of results."""
    return "limit" in inspect.signature(g.geocoder.geocode).parameters


def geocode_payload(
    demo: Demo,
    query: str,
    distance: float,
    epsilon: float,
    first: bool,
    min_confidence: float | None,
    method: str = "dbscan",
    providers: Sequence[str] | None = None,
    counts: Mapping[str, int] | None = None,
) -> Payload:
    """Geocodes ``query`` and gathers everything the page draws, over every
    candidate, or (``first``) each provider's first choice only, or
    (``min_confidence``) only candidates whose provider reports at least
    that match confidence. ``method`` is ``"dbscan"`` (``epsilon`` as the
    neighbourhood) or ``"hierarchical"`` (``epsilon`` as the complete-linkage
    cut distance). ``providers`` and ``counts`` choose the providers and how
    many candidates each contributes (see :meth:`Demo.geocode`)."""
    result, caught = demo.geocode(query, providers, counts)
    scored = sum(c is not None for c in result.confidences)
    if min_confidence is not None:
        result = result.confident(min_confidence)
    if first:
        result = result.first_choices()
    if method == "hierarchical":
        clusters = result.clusters("hierarchical", distance=epsilon)
    else:
        clusters = result.clusters(epsilon=epsilon)
    features = clusters.features()
    for feature, metres, bbox in zip(
        features, result.medoid_distances, result.bboxes, strict=True
    ):
        feature["properties"]["medoid_distance"] = round(metres)
        feature["properties"]["bbox"] = None if bbox is None else list(bbox)
    medoid = result.medoid
    axes = result.ellipse_axes()
    medoid_radius = result.medoid_radius()
    return {
        "query": query,
        "scored": scored,
        "agreed": result.agreed_components,
        "components": result.component_agreement(),
        "providers": result.providers,
        **_responses_payload(result),
        "candidates": {"type": "FeatureCollection", "features": features},
        "agreement": result.agreement(distance),
        "clusters": len(clusters),
        "merge_distances": [round(h) for h in result.merge_distances()],
        "linkage": (
            [
                [int(a), int(b), round(float(h), 1), int(n)]
                for a, b, h, n in result.linkage()
            ]
            if len(result) >= 2
            else []
        ),
        "natural_distance": result.natural_distance(),
        "join_distances": [
            [a, b, round(metres)] for (a, b), metres in result.join_distances().items()
        ],
        "mbc_radius": result.mbc_radius,
        "mbc": shape(result.mbc, result.mbc_radius),
        "convex_hull": geometry(result.convex_hull),
        "ellipse": shape(result.ellipse(), None if axes is None else axes.semi_major),
        "ellipse_axes": None if axes is None else axes._asdict(),
        "medoid_circle": shape(result.medoid_circle(), medoid_radius),
        "medoid_radius": medoid_radius,
        "medoid": None if medoid is None else medoid.feature(),
        "returned": demo.returned("geocode", query),
        "warnings": caught,
    }


def reverse_payload(
    demo: Demo,
    lat: float,
    lon: float,
    distance: float,
    threshold: float,
    providers: Sequence[str] | None = None,
) -> Payload:
    """Reverse geocodes a point with the named providers (all by default)
    and compares the answers that come back, as addresses and as places on
    the map."""
    result, caught = demo.reverse(lat, lon, providers)
    features = result.features()
    consensus = result.consensus
    for feature, away, to_medoid, similarity, candidate in zip(
        features,
        result.displacements,
        result.medoid_distances,
        result.similarities,
        result,
        strict=True,
    ):
        feature["properties"]["displacement"] = round(away, 1)
        feature["properties"]["medoid_distance"] = round(to_medoid, 1)
        feature["properties"]["similarity"] = round(similarity, 2)
        feature["properties"]["consensus"] = candidate is consensus
    medoid = result.medoid
    return {
        "query": [lat, lon],
        "providers": result.providers,
        **_responses_payload(result),
        "candidates": {"type": "FeatureCollection", "features": features},
        "distinct": len(result.dedupe(threshold)),
        "agreed": result.agreed_components,
        "similarity": result.similarity(),
        "components": result.component_agreement(),
        "agreement": result.agreement(distance),
        "mbc_radius": result.mbc_radius,
        "mbc": geometry(result.mbc),
        "medoid": None if medoid is None else medoid.feature(),
        "warnings": caught,
    }


Static = tuple[bytes, str]
"""A response body and its content type."""


class JSONHandler(BaseHTTPRequestHandler):
    """Answers GET requests through :meth:`route`, sending a payload as
    JSON, static content as it is, and errors as JSON: 404 when the route
    returns None, 400 for a missing or malformed parameter (``KeyError``,
    ``ValueError``), 500 for anything else (shown on the page). Logs API
    requests only."""

    def route(self, path: str, params: dict[str, str]) -> Payload | Static | None:
        """The response to a GET of ``path`` with query ``params`` (the
        last value of each)."""
        raise NotImplementedError

    def do_GET(self) -> None:  # noqa: N802 (http.server's name)
        url = urlparse(self.path)
        params = {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            response = self.route(url.path, params)
            if response is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            elif isinstance(response, tuple):
                self._send(HTTPStatus.OK, *response)
            else:
                self._send_json(HTTPStatus.OK, response)
        except (KeyError, ValueError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"bad request: {exc}"})
        except Exception as exc:  # noqa: BLE001 (shown on the page)
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": f"{type(exc).__name__}: {exc}"},
            )

    def _send_json(self, status: HTTPStatus, payload: Payload) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json")

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        if "/api/" in self.path:
            super().log_message(format, *args)


def providers_param(params: Mapping[str, str]) -> list[str] | None:
    """The ``providers`` parameter, a comma-separated list of names, or
    None (all providers) when it is absent."""
    if "providers" not in params:
        return None
    return [p for p in params["providers"].split(",") if p]


def api(demo: Demo, path: str, params: Mapping[str, str]) -> Payload | None:
    """The demo's JSON API: ``/api/providers``, ``/api/geocode`` and
    ``/api/reverse``; None for any other path."""
    providers = providers_param(params)
    if path == "/api/providers":
        return {"providers": demo.provider_info(), "max": MAX_RESULTS}
    if path == "/api/geocode":
        return geocode_payload(
            demo,
            params["q"],
            float(params.get("distance", 1000)),
            float(params.get("epsilon", 1000)),
            params.get("first", "0") == "1",
            float(params["min_confidence"]) if "min_confidence" in params else None,
            params.get("method", "dbscan"),
            providers,
            _counts(params.get("counts")),
        )
    if path == "/api/reverse":
        return reverse_payload(
            demo,
            float(params["lat"]),
            float(params["lon"]),
            float(params.get("distance", 50)),
            float(params.get("threshold", 95)),
            providers,
        )
    return None


def make_handler(demo: Demo) -> type[BaseHTTPRequestHandler]:
    class Handler(JSONHandler):
        def route(self, path: str, params: dict[str, str]) -> Payload | Static | None:
            if path == "/":
                return PAGE.read_bytes(), "text/html"
            return api(demo, path, params)

    return Handler


def _counts(text: str | None) -> dict[str, int] | None:
    """The ``counts`` parameter, a JSON object of provider name to the
    number of candidates to keep, or None."""
    if not text:
        return None
    counts = json.loads(text)
    if not isinstance(counts, dict) or not all(
        isinstance(n, int) and not isinstance(n, bool) and n >= 1
        for n in counts.values()
    ):
        raise ValueError("counts must map provider names to whole numbers >= 1")
    return {str(name): n for name, n in counts.items()}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", type=Path, help="geocoder configuration (YAML)")
    parser.add_argument(
        "--cache", type=Path, help="SQLite file to keep responses in (default: memory)"
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="do not open a tab")
    args = parser.parse_args(argv)

    logging.getLogger("geopy").setLevel(logging.ERROR)  # retries log tracebacks
    cache = Cache(str(args.cache)) if args.cache else Cache()
    pool = (
        GeocoderPool.fromfile(str(args.config), cache=cache)
        if args.config
        else GeocoderPool(DEMO_CONFIG, cache=cache)
    )
    print(f"providers: {', '.join(g.name for g in pool.geocoders)}")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(Demo(pool)))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"errorgeopy demo at {url} (Ctrl-C to stop)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        cache.close()


if __name__ == "__main__":
    main()
