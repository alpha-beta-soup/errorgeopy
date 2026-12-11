"""A slide deck about errorgeopy, served from a local process so that every
example slide runs live: each has a default query (or point, or list of
queries) and an input to change it. Run from the repository root (the
package's dependencies must be installed, the package itself need not be),
then open the address it prints::

    python docs/slides.py                                  # free default providers
    python docs/slides.py --config config.yml --cache slides.sqlite

The server is the interactive demo's (``docs/demo.py``): the same pool,
asked one provider at a time, the same in-memory record of answers, and
the demo's own API under ``/api/``. The slides add ``/api/slides/...``
endpoints that gather what each slide draws, so every measure on screen is
computed here, by the library; the page only draws. It is a demonstration,
not a service: do not expose it beyond your own machine.

Arrow keys, Page Up and Page Down, or the buttons move between slides; the
slide number is in the address's ``#``. Query parameters set a slide's
starting input, for example ``/?basic=Petone&reverse=-41.2296,174.8829#9``
(see :data:`URL_PARAMETERS`).
"""

from __future__ import annotations

import argparse
import logging
import math
import sys
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
# Run from a checkout without installing the package, and reach demo.py.
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from demo import (  # noqa: E402
    DEMO_CONFIG,
    Demo,
    JSONHandler,
    Payload,
    Static,
    api,
    providers_param,
    shape,
)

from errorgeopy import (  # noqa: E402
    COMPARED_COMPONENTS,
    BatchReport,
    Cache,
    Candidate,
    CandidateCollection,
    Geocode,
    GeocoderPool,
    Precision,
    ProviderReport,
    batch_report,
)
from errorgeopy.cli import Condition, _condition  # noqa: E402

STATIC: dict[str, tuple[str, str]] = {
    "/": ("slides.html", "text/html"),
    "/slides.css": ("slides.css", "text/css"),
    "/slides.js": ("slides.js", "text/javascript"),
}
"""The page and its files, by the path they are served at."""

DEFAULTS: Payload = {
    "basic": "10 Downing Street, London",
    "where": "High Street, Lower Hutt",
    "views": "Petone",
    "clusters": "Springfield",
    "dissent": "Victoria",
    "reverse": [-41.2296258, 174.8828724],
    "expect": "2A Tory Street, Petone",
    "parts": "2A Tory Street, Petone",
    "distance": 500.0,
    "epsilon": 1000.0,
    "batch": [
        "10 Downing Street, London",
        "Brandenburger Tor, Berlin",
        "1600 Pennsylvania Avenue NW, Washington DC",
        "Sydney Opera House",
        "2A Tory Street, Petone",
        "High Street, Lower Hutt",
        "Springfield",
        "Shibuya Crossing, Tokyo",
        "Plaza Mayor, Madrid",
        "Avenida Paulista 1578, Sao Paulo",
        "Rue de Rivoli, Paris",
        "Cape Town Station",
    ],
    "flags": ["contradiction>0.3", "agreement<0.6", "providers<2"],
    "batch_distance": 1000.0,
}
"""Each example slide's starting input. Twelve varied places for the batch,
so a first run asks Nominatim twelve times, a second apart."""

URL_PARAMETERS = (
    "basic",
    "where",
    "views",
    "clusters",
    "dissent",
    "reverse",
    "expect",
    "parts",
    "batch",
)
"""Query parameters the page reads to override a slide's default:
``reverse`` as ``lat,lon`` and ``batch`` as queries separated by ``|``."""

MAX_BATCH = 25
"""The most queries one batch may hold: this is a demonstration, and the
free providers ask for light use."""

View = Callable[[Geocode], Geocode]

VIEWS: dict[str, tuple[str, str, View]] = {
    "all": ("Every candidate", "result", lambda r: r),
    "first": ("First choices", "result.first_choices()", lambda r: r.first_choices()),
    "street": (
        "Street or better",
        "result.at_least(Precision.STREET)",
        lambda r: r.at_least(Precision.STREET),
    ),
    "street_first": (
        "Street or better, one each",
        "result.at_least(Precision.STREET).first_choices()",
        lambda r: r.at_least(Precision.STREET).first_choices(),
    ),
    "locality": (
        "Places only",
        "result.exactly(Precision.LOCALITY)",
        lambda r: r.exactly(Precision.LOCALITY),
    ),
    "first_locality": (
        "First place each",
        "result.first_choices(Precision.LOCALITY)",
        lambda r: r.first_choices(Precision.LOCALITY),
    ),
    "confident": (
        "Confident (0.9+)",
        "result.confident(0.9)",
        lambda r: r.confident(0.9),
    ),
}
"""The views the slides offer: a label, the Python that makes it, and the
function itself."""


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _index(collection: CandidateCollection, candidate: Candidate | None) -> int | None:
    """The position of ``candidate`` in ``collection``, by identity (views
    and clusters hold the same objects as the result they came from)."""
    if candidate is None:
        return None
    for i, c in enumerate(collection):
        if c is candidate:
            return i
    return None


def _round(value: float | None, places: int = 1) -> float | None:
    return None if value is None else round(value, places)


def _brief(candidate: Candidate | None) -> Payload | None:
    """A candidate's provider, address, precision and position."""
    if candidate is None:
        return None
    return {
        "provider": candidate.provider,
        "address": candidate.address,
        "precision": str(candidate.precision),
        "lon": candidate.point.longitude,
        "lat": candidate.point.latitude,
    }


def _responses(result: CandidateCollection) -> Payload:
    return {
        "asked": result.asked,
        "answered": result.answered,
        "no_match": result.no_match,
        "failed": result.failed,
        "response_rate": result.response_rate,
    }


def _counts(demo: Demo) -> dict[str, int]:
    """How many candidates the slides keep from each provider: as many as
    its configuration asks for (see :meth:`Demo.provider_info`)."""
    return {p["name"]: int(p["results"]) for p in demo.provider_info()}


def _view(name: str) -> tuple[str, str, View]:
    if name not in VIEWS:
        raise ValueError(f"unknown view {name!r}; choose from {', '.join(VIEWS)}")
    return VIEWS[name]


def metres(value: float | None) -> str:
    """A distance for a sentence: ``"12 m"``, ``"3.4 km"``, ``"1,234 km"``."""
    if value is None:
        return "n/a"
    if value < 1000:
        return f"{value:.0f} m"
    if value < 100_000:
        return f"{value / 1000:.1f} km"
    return f"{value / 1000:,.0f} km"


def pool_code(config: Path | None) -> str:
    """The Python that builds the pool the slides use, for their snippets."""
    if config is not None:
        return (
            "from errorgeopy import GeocoderPool, Precision\n\n"
            f'pool = GeocoderPool.fromfile("{config.name}")'
        )
    lines = [
        "from errorgeopy import GeocoderPool, Precision",
        "",
        "pool = GeocoderPool({",
    ]
    for name, settings in DEMO_CONFIG.items():
        asks = settings["geocode"]
        assert isinstance(asks, dict)
        limit = f', "limit": {asks["limit"]}' if "limit" in asks else ""
        lines.append(
            f'    "{name}": {{"user_agent": "my-app", '
            f'"geocode": {{"exactly_one": False{limit}}}}},'
        )
    lines.append("})  # the free providers, several answers each")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Forward geocoding
# --------------------------------------------------------------------------- #


def view_row(key: str, view: Geocode, distance: float) -> Payload:
    """One row of the views table: how a view of the result measures."""
    label, expr, _ = VIEWS[key]
    return {
        "key": key,
        "label": label,
        "expr": expr,
        "candidates": len(view),
        "providers": view.providers,
        "mbc_radius": _round(view.mbc_radius),
        "agreement": view.agreement(distance),
        "contradiction": view.contradiction(),
        "medoid": _brief(view.medoid),
    }


def geocode_slide(
    demo: Demo,
    query: str,
    view: str = "all",
    distance: float = 500.0,
    epsilon: float = 1000.0,
    providers: Sequence[str] | None = None,
) -> Payload:
    """Everything the forward slides draw for one query, seen through one
    of :data:`VIEWS`: the candidates, where the answers centre and how far
    they spread, the clusters at ``epsilon`` metres, who dissents, who
    answered, and agreement on the parts of the address. Dissent and the
    odd one out are measured on the view's first choices, so that each
    provider counts once."""
    if distance < 0 or epsilon <= 0:
        raise ValueError("distance must be >= 0 and epsilon > 0")
    _, expr, make = _view(view)
    result, warnings = demo.geocode(query, providers, _counts(demo))
    shown = make(result)
    clusters = shown.clusters(epsilon=epsilon)
    features = clusters.features()
    for i, (feature, away) in enumerate(zip(features, shown.medoid_distances)):
        feature["properties"].update(
            index=i,
            medoid_distance=round(away, 1),
            within=away <= distance,
            components={key: shown[i].components[key] for key in COMPARED_COMPONENTS},
        )
    first = shown.first_choices()
    first_expr = (
        expr if expr.endswith(".first_choices()") else f"{expr}.first_choices()"
    )
    centroid = shown.centroid
    return {
        "query": query,
        "view": view,
        "expr": expr,
        "providers": shown.providers,
        "first_expr": first_expr,
        "distance": distance,
        "epsilon": epsilon,
        "views": [
            view_row(key, make_view(result), distance)
            for key, (_, _, make_view) in VIEWS.items()
        ],
        "candidates": {"type": "FeatureCollection", "features": features},
        "medoid": _index(shown, shown.medoid),
        "central": _index(shown, shown.central),
        "centroid": None if centroid is None else [centroid.x, centroid.y],
        "mbc_radius": _round(shown.mbc_radius),
        "mbc": shape(shown.mbc, shown.mbc_radius),
        "agreement": shown.agreement(distance),
        "contradiction": shown.contradiction(),
        "cluster_entropy": shown.cluster_entropy(),
        "clusters": [
            {
                "label": cluster.label,
                "size": len(cluster),
                "providers": cluster.providers,
                "precision": str(cluster.precision),
                "medoid": _index(shown, cluster.medoid),
                "address": cluster.medoid.address,
            }
            for cluster in clusters
        ],
        "first": {
            "providers": first.providers,
            "contradiction": first.contradiction(),
            "agreement": first.agreement(distance),
            "mbc_radius": _round(first.mbc_radius),
            "odd_one_out": first.odd_one_out(distance),
            "dissent": [
                {
                    "provider": d.provider,
                    "removed": d.removed,
                    "mbc_shrink": _round(d.mbc_shrink),
                    "agreement_gain": d.agreement_gain,
                    "contradiction_drop": d.contradiction_drop,
                }
                for d in first.dissent(distance).values()
            ],
            "indices": [_index(shown, c) for c in first],
        },
        "component_agreement": shown.component_agreement(),
        "agreed_components": shown.agreed_components,
        "compared_components": list(COMPARED_COMPONENTS),
        **_responses(shown),
        "returned": demo.returned("geocode", query),
        "warnings": warnings,
    }


# --------------------------------------------------------------------------- #
# Reverse geocoding
# --------------------------------------------------------------------------- #


def reverse_slide(
    demo: Demo,
    lat: float,
    lon: float,
    expect: str = "",
    distance: float = 50.0,
    providers: Sequence[str] | None = None,
) -> Payload:
    """What the reverse slide draws for one point: each provider's address,
    how far it moved and how alike its wording is to the consensus; the
    consensus, nearest and medoid; how alike the addresses are overall; and,
    given an expected address, the answers ranked against it."""
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("lat must be within ±90 and lon within ±180")
    result, warnings = demo.reverse(lat, lon, providers)
    features = result.features()
    consensus = result.consensus
    for i, (feature, away, alike, candidate) in enumerate(
        zip(features, result.displacements, result.similarities, result)
    ):
        feature["properties"].update(
            index=i,
            displacement=round(away, 1),
            similarity=round(alike, 3),
            consensus=candidate is consensus,
        )
    street = result.first_choices().at_least(Precision.STREET)
    extracted = result.extract(expect) if expect.strip() else []
    return {
        "query": [lat, lon],
        "expect": expect,
        "distance": distance,
        "candidates": {"type": "FeatureCollection", "features": features},
        "consensus": _index(result, consensus),
        "street_consensus": _brief(street.consensus),
        "nearest": _index(result, result.nearest),
        "medoid": _index(result, result.medoid),
        "similarity": result.similarity(),
        "common_tokens": result.common_tokens(),
        "distinct": len(result.dedupe()),
        "extract": [
            {
                "index": _index(result, c),
                "provider": c.provider,
                "address": c.address,
                "score": score,
            }
            for c, score in extracted
        ],
        "agreement": result.agreement(distance),
        "mbc_radius": _round(result.mbc_radius),
        "mbc": shape(result.mbc, result.mbc_radius),
        "component_agreement": result.component_agreement(),
        "agreed_components": result.agreed_components,
        **_responses(result),
        "warnings": warnings,
    }


# --------------------------------------------------------------------------- #
# Batches
# --------------------------------------------------------------------------- #


def parse_queries(text: str) -> list[str]:
    """Queries one per line (or separated by ``|``), blank lines and
    repeats dropped, at most :data:`MAX_BATCH`."""
    queries = list(
        dict.fromkeys(q.strip() for q in text.replace("|", "\n").splitlines())
    )
    queries = [q for q in queries if q]
    if not queries:
        raise ValueError("no queries")
    if len(queries) > MAX_BATCH:
        raise ValueError(f"at most {MAX_BATCH} queries, not {len(queries)}")
    return queries


def parse_flags(text: str) -> list[Condition]:
    """``--flag`` conditions, as the command line reads them, separated by
    commas."""
    conditions = []
    for part in text.split(","):
        if part.strip():
            try:
                conditions.append(_condition(part.strip()))
            except argparse.ArgumentTypeError as exc:
                raise ValueError(str(exc)) from None
    return conditions


def batch_slide(
    demo: Demo,
    queries: Sequence[str],
    flags: Sequence[Condition],
    distance: float = 1000.0,
    providers: Sequence[str] | None = None,
) -> Payload:
    """Geocodes each query in turn (through the demo, so nothing asked
    before is asked again) and reports the batch on each provider's first
    choices, as ``errorgeopy geocode --first --format report`` does: each
    query's measures and the flags it meets, :func:`~errorgeopy.batch_report`
    per provider and per pair, and sentences drawn from them."""
    if distance < 0:
        raise ValueError("distance must be non-negative")
    counts = _counts(demo)
    firsts: list[Geocode] = []
    warnings: list[str] = []
    for query in queries:
        result, caught = demo.geocode(query, providers, counts)
        firsts.append(result.first_choices())
        warnings += caught
    report = batch_report(firsts, distance)
    rows = [
        {
            "query": first.query,
            "providers": first.providers,
            "asked": first.asked,
            "response_rate": first.response_rate,
            "no_match": first.no_match,
            "failed": first.failed,
            "agreement": first.agreement(distance),
            "contradiction": first.contradiction(),
            "mbc_radius": _round(first.mbc_radius),
            "odd_one_out": first.odd_one_out(distance),
            "medoid": _brief(first.medoid),
            "flags": [str(c) for c in flags if c.met(first, distance)],
        }
        for first in firsts
    ]
    names = list(report.providers)
    return {
        "queries": list(queries),
        "distance": distance,
        "flags": [str(c) for c in flags],
        "rows": rows,
        "providers": [
            {
                "provider": p.provider,
                "asked": p.asked,
                "answered": p.answered,
                "no_match": p.no_match,
                "failed": p.failed,
                "answer_rate": p.answer_rate,
                "compared": p.compared,
                "median_distance": _round(p.median_distance),
                "p90_distance": _round(p.p90_distance),
                "odd_one_out": p.odd_one_out,
                "odd_one_out_rate": p.odd_one_out_rate,
                "precisions": {str(k): v for k, v in p.precisions.items()},
                "confidence": p.confidence,
            }
            for p in report.providers.values()
        ],
        "pairs": {
            "names": names,
            "median": [
                [_round(report.median_distance(a, b)) for b in names] for a in names
            ],
            "shared": [[_shared(report, a, b) for b in names] for a in names],
        },
        "conclusions": conclusions(report, rows),
        "caveat": caveat(report),
        "warnings": warnings,
    }


def _shared(report: BatchReport, a: str, b: str) -> int | None:
    """How many queries two providers both had a first choice for."""
    pair = None if a == b else report.pair(a, b)
    return None if pair is None else pair.shared


def _possessive(reports: Sequence[ProviderReport]) -> str:
    """``"A's"`` or ``"A's and B's"``."""
    return " and ".join(f"{p.provider}'s" for p in reports)


def caveat(report: BatchReport) -> str:
    """The warning that goes with every conclusion."""
    return (
        f"{report.results} quer{'y' if report.results == 1 else 'ies'} is a small "
        "sample, and the reference is the providers' own consensus, not ground "
        "truth: these sentences describe this batch, not the providers in "
        "general. A provider can be alone and right."
    )


def conclusions(report: BatchReport, rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """Short, hedged sentences drawn from a batch: who sat closest to the
    others' consensus and who furthest, who was the odd one out, who found
    nothing or failed, which pair agreed most, and how many queries would
    go to a person. Only what the numbers support: a sentence is left out
    when its numbers are missing or do not separate the providers."""
    said: list[str] = []
    n = report.results
    measured = [p for p in report.providers.values() if p.median_distance is not None]
    if len(measured) >= 2:
        low = min(p.median_distance or 0.0 for p in measured)
        high = max(p.median_distance or 0.0 for p in measured)
        best = [p for p in measured if p.median_distance == low]
        worst = [p for p in measured if p.median_distance == high]
        if low != high:
            said.append(
                f"In this batch, {_possessive(best)} first choice"
                f"{'s' if len(best) > 1 else ''} sat closest to "
                f"the consensus: a median of {metres(low)} from the medoid of the "
                f"first choices, over {best[0].compared} of {n} queries; "
                f"{_possessive(worst)} sat furthest, at a median of {metres(high)}."
            )
        else:
            said.append(
                "The providers sat at the same median distance from the consensus "
                f"({metres(low)}), so the medians do not separate them."
            )
        tail = max(measured, key=lambda p: p.p90_distance or 0.0)
        if tail.p90_distance is not None and tail.p90_distance >= 1000:
            said.append(
                f"When {tail.provider} was off, it tended to be well off: its 90th "
                f"percentile distance from the medoid was {metres(tail.p90_distance)}."
            )
    elif report.providers:
        said.append(
            "Too few queries had first choices from three or more providers to "
            "say who sits closest to the consensus."
        )
    compared = [p for p in report.providers.values() if p.compared]
    odd = [p for p in compared if p.odd_one_out]
    if odd:
        most = max(p.odd_one_out for p in odd)
        leaders = [p for p in odd if p.odd_one_out == most]
        names = " and ".join(p.provider for p in leaders)
        said.append(
            f"{names} {'was' if len(leaders) == 1 else 'were each'} the odd one out "
            f"most often: {most} time{'s' if most != 1 else ''} in "
            f"{leaders[0].compared} comparable quer"
            f"{'y' if leaders[0].compared == 1 else 'ies'}. "
            "Worth a look, not a verdict."
        )
    elif compared:
        said.append(
            "No provider stood out as the odd one out in any query: when they "
            "disagreed, it was not one against the rest."
        )
    for p in report.providers.values():
        if p.asked and p.no_match:
            said.append(
                f"{p.provider} found nothing for {p.no_match} of {p.asked} "
                f"quer{'y' if p.asked == 1 else 'ies'}."
            )
        if p.asked and p.failed:
            said.append(
                f"{p.provider} failed on {p.failed} of {p.asked} "
                f"quer{'y' if p.asked == 1 else 'ies'} (an error, not a no-match)."
            )
    pairs = [pair for pair in report.pairs.values() if pair.shared >= 2]
    if len(pairs) >= 2:
        close = min(pairs, key=lambda pair: pair.median_distance)
        far = max(pairs, key=lambda pair: pair.median_distance)
        if close is not far:
            said.append(
                f"{close.first} and {close.second} agreed most closely with each "
                f"other (median {metres(close.median_distance)} apart over "
                f"{close.shared} queries); {far.first} and {far.second} least "
                f"(median {metres(far.median_distance)})."
            )
    for pair in pairs:
        if pair.median_distance < 1 and len(report.providers) >= 3:
            said.append(
                f"{pair.first} and {pair.second} usually gave the same point (a "
                f"median of {metres(pair.median_distance)} apart), which suggests "
                "they draw on the same data: their agreement is not independent "
                "confirmation, and with few providers it can decide the medoid."
            )
    flagged = [row for row in rows if row["flags"]]
    if rows:
        if flagged:
            listed = "; ".join(
                f"{row['query']} ({', '.join(row['flags'])})" for row in flagged[:4]
            )
            more = f" and {len(flagged) - 4} more" if len(flagged) > 4 else ""
            said.append(
                f"{len(flagged)} of {len(rows)} queries would go to a person to "
                f"check: {listed}{more}."
            )
        else:
            said.append(f"None of the {len(rows)} queries met a flag condition.")
    return said


# --------------------------------------------------------------------------- #
# Server
# --------------------------------------------------------------------------- #


def slides_config(demo: Demo, config: Path | None) -> Payload:
    return {
        "defaults": DEFAULTS,
        "providers": demo.provider_info(),
        "views": {
            key: {"label": label, "expr": expr}
            for key, (label, expr, _) in VIEWS.items()
        },
        "pool_code": pool_code(config),
        "max_batch": MAX_BATCH,
        "url_parameters": list(URL_PARAMETERS),
    }


def _float(params: Mapping[str, str], name: str, default: float) -> float:
    value = float(params.get(name, default))
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return value


def slides_api(
    demo: Demo, path: str, params: Mapping[str, str], config: Path | None = None
) -> Payload | None:
    """The slides' JSON API under ``/api/slides/``; None for other paths."""
    providers = providers_param(params)
    if path == "/api/slides/config":
        return slides_config(demo, config)
    if path == "/api/slides/geocode":
        return geocode_slide(
            demo,
            params["q"],
            params.get("view", "all"),
            _float(params, "distance", DEFAULTS["distance"]),
            _float(params, "epsilon", DEFAULTS["epsilon"]),
            providers,
        )
    if path == "/api/slides/reverse":
        return reverse_slide(
            demo,
            _float(params, "lat", math.nan),
            _float(params, "lon", math.nan),
            params.get("expect", ""),
            _float(params, "distance", 50.0),
            providers,
        )
    if path == "/api/slides/batch":
        return batch_slide(
            demo,
            parse_queries(params.get("queries", "")),
            parse_flags(params.get("flags", ",".join(DEFAULTS["flags"]))),
            _float(params, "distance", DEFAULTS["batch_distance"]),
            providers,
        )
    return None


def make_handler(demo: Demo, config: Path | None = None) -> type[JSONHandler]:
    class Handler(JSONHandler):
        def route(self, path: str, params: dict[str, str]) -> Payload | Static | None:
            if path in STATIC:
                name, content_type = STATIC[path]
                return (HERE / name).read_bytes(), content_type
            if path.startswith("/api/slides/"):
                return slides_api(demo, path, params, config)
            return api(demo, path, params)

    return Handler


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", type=Path, help="geocoder configuration (YAML)")
    parser.add_argument(
        "--cache", type=Path, help="SQLite file to keep responses in (default: memory)"
    )
    parser.add_argument("--port", type=int, default=8766)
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
    server = ThreadingHTTPServer(
        ("127.0.0.1", args.port), make_handler(Demo(pool), args.config)
    )
    url = f"http://127.0.0.1:{args.port}/"
    print(f"errorgeopy slides at {url} (Ctrl-C to stop)")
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
