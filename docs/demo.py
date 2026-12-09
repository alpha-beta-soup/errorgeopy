"""A small interactive demo: a local web page that geocodes what you type
across a pool of providers and maps the disagreement. Run from the repository
root (the package's dependencies must be installed, the package itself
need not be), then open the address it prints::

    python docs/demo.py                                  # free default providers
    python docs/demo.py --config config.yml --cache demo.sqlite

The page shows every candidate coloured by provider, the medoid, the minimum
bounding circle and the convex hull, with the agreement score and DBSCAN
clusters recomputed as you move the sliders. Clicking the map reverse
geocodes that point. Responses are cached (in memory unless ``--cache`` names
a file) so that changing a slider does not ask the providers again.

The server is the standard library's; the page uses Leaflet and OpenStreetMap
tiles from the web. It is a demonstration, not a service: do not expose it
beyond your own machine.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import warnings
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from shapely.geometry import mapping
from shapely.geometry.base import BaseGeometry

# Run from a checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from errorgeopy import Cache, Geocode, GeocoderPool, ReverseGeocode  # noqa: E402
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
Payload = dict[str, Any]


def geometry(geom: BaseGeometry | None) -> Payload | None:
    """A shapely geometry as a GeoJSON geometry dictionary, or None."""
    return None if geom is None or geom.is_empty else dict(mapping(geom))


class Demo:
    """A pool plus the results it has already produced, so that moving a
    slider recomputes the statistics without asking the providers again
    (the pool's cache does that for answers, but not for failures)."""

    def __init__(self, pool: GeocoderPool) -> None:
        self.pool = pool
        self._lock = threading.Lock()
        self._geocodes: dict[str, tuple[Geocode, list[str]]] = {}
        self._reverses: dict[tuple[float, float], tuple[ReverseGeocode, list[str]]] = {}

    def geocode(self, query: str) -> tuple[Geocode, list[str]]:
        with self._lock:
            if query not in self._geocodes:
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always")
                    result = self.pool.geocode(query)
                self._geocodes[query] = (result, [str(w.message) for w in caught])
            return self._geocodes[query]

    def reverse(self, lat: float, lon: float) -> tuple[ReverseGeocode, list[str]]:
        with self._lock:
            if (lat, lon) not in self._reverses:
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always")
                    result = self.pool.reverse((lat, lon))
                self._reverses[(lat, lon)] = (result, [str(w.message) for w in caught])
            return self._reverses[(lat, lon)]


def geocode_payload(
    demo: Demo,
    query: str,
    distance: float,
    epsilon: float,
    first: bool,
    min_confidence: float | None,
    method: str = "dbscan",
) -> Payload:
    """Geocodes ``query`` and gathers everything the page draws, over every
    candidate, or (``first``) each provider's first choice only, or
    (``min_confidence``) only candidates whose provider reports at least
    that match confidence. ``method`` is ``"dbscan"`` (``epsilon`` as the
    neighbourhood) or ``"hierarchical"`` (``epsilon`` as the complete-linkage
    cut distance)."""
    result, caught = demo.geocode(query)
    scored = sum(c is not None for c in result.confidences)
    if first:
        result = result.first_choices()
    if min_confidence is not None:
        result = result.confident(min_confidence)
    if method == "hierarchical":
        clusters = result.clusters("hierarchical", distance=epsilon)
    else:
        clusters = result.clusters(epsilon=epsilon)
    features = clusters.features()
    for feature, metres in zip(features, result.medoid_distances):
        feature["properties"]["medoid_distance"] = round(metres)
    medoid = result.medoid
    return {
        "query": query,
        "scored": scored,
        "agreed": result.agreed_components,
        "components": result.component_agreement(),
        "providers": result.providers,
        "candidates": {"type": "FeatureCollection", "features": features},
        "agreement": result.agreement(distance),
        "clusters": len(clusters),
        "merge_distances": [round(h) for h in result.merge_distances()],
        "natural_distance": result.natural_distance(),
        "join_distances": [
            [a, b, round(metres)] for (a, b), metres in result.join_distances().items()
        ],
        "mbc_radius": result.mbc_radius,
        "mbc": geometry(result.mbc),
        "convex_hull": geometry(result.convex_hull),
        "medoid": None if medoid is None else medoid.feature(),
        "warnings": caught,
    }


def reverse_payload(
    demo: Demo, lat: float, lon: float, distance: float, threshold: float
) -> Payload:
    """Reverse geocodes a point and compares the answers that come back, as
    addresses and as places on the map."""
    result, caught = demo.reverse(lat, lon)
    features = result.features()
    consensus = result.consensus
    for feature, away, to_medoid, similarity, candidate in zip(
        features,
        result.displacements,
        result.medoid_distances,
        result.similarities,
        result,
    ):
        feature["properties"]["displacement"] = round(away, 1)
        feature["properties"]["medoid_distance"] = round(to_medoid, 1)
        feature["properties"]["similarity"] = round(similarity, 2)
        feature["properties"]["consensus"] = candidate is consensus
    medoid = result.medoid
    return {
        "query": [lat, lon],
        "providers": result.providers,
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


def make_handler(demo: Demo) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server's name)
            url = urlparse(self.path)
            params = {k: v[-1] for k, v in parse_qs(url.query).items()}
            try:
                if url.path == "/":
                    self._send(HTTPStatus.OK, PAGE.read_bytes(), "text/html")
                elif url.path == "/api/geocode":
                    payload = geocode_payload(
                        demo,
                        params["q"],
                        float(params.get("distance", 1000)),
                        float(params.get("epsilon", 1000)),
                        params.get("first", "0") == "1",
                        (
                            float(params["min_confidence"])
                            if "min_confidence" in params
                            else None
                        ),
                        params.get("method", "dbscan"),
                    )
                    self._send_json(HTTPStatus.OK, payload)
                elif url.path == "/api/reverse":
                    payload = reverse_payload(
                        demo,
                        float(params["lat"]),
                        float(params["lon"]),
                        float(params.get("distance", 50)),
                        float(params.get("threshold", 95)),
                    )
                    self._send_json(HTTPStatus.OK, payload)
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            except (KeyError, ValueError) as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST, {"error": f"bad request: {exc}"}
                )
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

    return Handler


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
