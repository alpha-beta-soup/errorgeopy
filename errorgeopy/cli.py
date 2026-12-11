"""The ``errorgeopy`` command: forward and reverse geocoding across providers
from the shell, one query or a CSV of them, out as text, GeoJSON or CSV.

::

    errorgeopy geocode "High Street, Lower Hutt"
    errorgeopy geocode --config config.yml --format geojson "..." > out.geojson
    errorgeopy geocode --input addresses.csv --column address --format csv
    errorgeopy reverse -- -41.2296,174.8829
    errorgeopy reverse --input points.csv --format summary
    errorgeopy geocode --input addresses.csv --flag 'contradiction>0.3'
    errorgeopy geocode --input addresses.csv --first --format report

``python -m errorgeopy`` runs the same command.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import warnings
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import IO, Any, Callable, TypeVar

from geopy.point import Point as GeopyPoint

from errorgeopy import __version__
from errorgeopy.batch import BatchReport, ProviderReport, batch_report
from errorgeopy.candidate import Candidate, CandidateCollection
from errorgeopy.geocode import Geocode
from errorgeopy.geocoders import ConfigError, GeocoderPool
from errorgeopy.precision import Precision
from errorgeopy.reverse import ReverseGeocode

FORMATS = ("text", "geojson", "csv", "summary", "report", "report-csv")
"""Output formats: ``text`` for reading, ``geojson`` (one FeatureCollection
of every candidate, with its query as a property), ``csv`` (one row per
candidate) and ``summary`` (one CSV row per query). ``text`` and
``summary`` report how many of the providers asked answered, and which
found no match or failed. ``report`` is a table of how each provider fared
across the whole batch (:func:`~errorgeopy.batch_report`), and
``report-csv`` the same as one CSV row per provider."""

METRICS: dict[str, str] = {
    "agreement": "share of candidates within --distance of the medoid, 0 to 1",
    "contradiction": "share of pairs further apart than their providers allow",
    "entropy": "cluster entropy, 0 all together to 1 all apart; weak for "
    "triage, as answers metres apart can still fall in separate clusters",
    "radius": "radius of the minimum bounding circle, metres",
    "response": "share of the providers asked that answered, 0 to 1",
    "providers": "how many providers have a candidate in the view",
    "similarity": "how alike the addresses are, 0 to 1 (reverse only)",
}
"""The measures ``--flag`` can test, each of the view that is written out
(after ``--first`` and the precision and confidence filters)."""

_CONDITION = re.compile(r"^\s*([A-Za-z_]+)\s*(<=|>=|<|>)\s*(\S+)\s*$")

CANDIDATE_COLUMNS = (
    "query",
    "provider",
    "rank",
    "latitude",
    "longitude",
    "address",
    "precision",
    "confidence",
    "medoid_distance",
    "cluster",
)
REVERSE_CANDIDATE_COLUMNS = (
    "query",
    "provider",
    "rank",
    "latitude",
    "longitude",
    "address",
    "precision",
    "confidence",
    "displacement",
    "similarity",
)
SUMMARY_COLUMNS = (
    "query",
    "candidates",
    "providers",
    "asked",
    "answered",
    "no_match",
    "failed",
    "agreement",
    "mbc_radius",
    "clusters",
    "natural_distance",
    "medoid_provider",
    "medoid_latitude",
    "medoid_longitude",
    "medoid_address",
)
REPORT_COLUMNS = (
    "provider",
    "results",
    "asked",
    "answered",
    "no_match",
    "failed",
    "answer_rate",
    "no_match_rate",
    "failure_rate",
    "first_choices",
    "compared",
    "median_distance",
    "p90_distance",
    "odd_one_out",
    "odd_one_out_rate",
    "confidence",
    "confidences",
    *(f"precision_{p}" for p in sorted(Precision, reverse=True)),
)
REVERSE_SUMMARY_COLUMNS = (
    "query",
    "candidates",
    "providers",
    "asked",
    "answered",
    "no_match",
    "failed",
    "similarity",
    "mbc_radius",
    "nearest_provider",
    "nearest_displacement",
    "consensus_provider",
    "consensus_address",
)


# --------------------------------------------------------------------------- #
# Argument parsing
# --------------------------------------------------------------------------- #


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="errorgeopy",
        description="Geocode with several providers at once and measure how "
        "much they disagree.",
    )
    parser.add_argument(
        "--version", action="version", version=f"errorgeopy {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def common(sub: argparse.ArgumentParser, what: str) -> None:
        sub.add_argument(
            "queries",
            nargs="*",
            metavar="QUERY",
            help=f"{what}; omit to read them from --input",
        )
        sub.add_argument(
            "-i",
            "--input",
            metavar="FILE",
            help="a CSV file of queries (or - for one query per line on standard "
            "input); results come out in the same order",
        )
        sub.add_argument(
            "-c",
            "--config",
            metavar="FILE",
            help="provider configuration, YAML or JSON (see the README); without "
            "it, the free providers that need no key",
        )
        sub.add_argument(
            "--cache",
            metavar="FILE",
            help="a SQLite file in which to keep providers' answers, so repeated "
            "queries send no requests",
        )
        sub.add_argument(
            "-f",
            "--format",
            choices=FORMATS,
            default="text",
            help="text (default): readable; geojson: every candidate as a "
            "Feature; csv: one row per candidate; summary: one row per query; "
            "report: a table of how each provider fared across the batch; "
            "report-csv: the same, one CSV row per provider",
        )
        sub.add_argument(
            "--flag",
            metavar="CONDITION",
            action="append",
            type=_condition,
            default=[],
            help="write only the queries meeting this condition, METRIC<VALUE "
            "or METRIC>VALUE (also <=, >=), such as 'contradiction>0.3' or "
            "'agreement<0.6'; quote it, or the shell reads > as redirection. "
            "Repeat for any of several conditions. A measure that is undefined "
            "for a query (agreement of one candidate, say) never meets a "
            "condition. Prefer agreement and contradiction to entropy, which "
            "splits even answers metres apart. Metrics: " + ", ".join(METRICS),
        )
        sub.add_argument(
            "--first",
            action="store_true",
            help=(
                "keep only each provider's best-ranked answer that passes "
                "the other filters"
            ),
        )
        levels = ", ".join(p.name.lower() for p in Precision)
        sub.add_argument(
            "--precision",
            metavar="PRECISION",
            type=_precision,
            help="keep only candidates of exactly this precision (with --first, "
            "each provider's best answer of this precision): " + levels,
        )
        sub.add_argument(
            "--at-least",
            metavar="PRECISION",
            type=_precision,
            help="keep only candidates located at least this precisely",
        )
        sub.add_argument(
            "--at-most",
            metavar="PRECISION",
            type=_precision,
            help="keep only candidates located no more precisely than this; "
            "unknown precision is dropped",
        )
        sub.add_argument(
            "--confident",
            metavar="SCORE",
            type=float,
            help="keep only candidates whose provider reports a match confidence "
            "of at least SCORE (0 to 1); providers reporting none are dropped",
        )
        sub.add_argument(
            "--distance",
            metavar="METRES",
            type=float,
            default=1000.0,
            help="agreement distance: the share of candidates within this far of "
            "the medoid (default 1000)",
        )
        sub.add_argument(
            "--indent",
            type=int,
            metavar="N",
            help="indent GeoJSON output by N spaces",
        )
        sub.add_argument(
            "--fail",
            action="store_true",
            help="stop with an error when a provider fails, instead of skipping "
            "it with a warning",
        )
        sub.add_argument(
            "-q",
            "--quiet",
            action="store_true",
            help="no progress or warnings on standard error",
        )

    geocode = subparsers.add_parser(
        "geocode", help="find places for addresses", description="Forward geocoding."
    )
    common(geocode, "addresses to find")
    geocode.add_argument(
        "--column",
        metavar="NAME",
        default="address",
        help="the column of --input holding the address (default: address, or "
        "the first column if there is no header by that name)",
    )
    geocode.add_argument(
        "--epsilon",
        metavar="METRES",
        type=float,
        default=1000.0,
        help="DBSCAN neighbourhood for the cluster labels (default 1000)",
    )

    reverse = subparsers.add_parser(
        "reverse",
        help="find addresses for points",
        description="Reverse geocoding. Points are LAT,LON; put -- before a "
        "point that starts with a minus sign.",
    )
    common(reverse, "points to find addresses for, as LAT,LON")
    reverse.add_argument(
        "--columns",
        metavar="LAT,LON",
        default="latitude,longitude",
        help="the columns of --input holding the point (default: "
        "latitude,longitude; lat,lon is also recognised)",
    )
    return parser


@dataclass(frozen=True)
class Condition:
    """One ``--flag`` condition: a metric, a comparison and a value."""

    metric: str
    operator: str
    value: float

    def __str__(self) -> str:
        return f"{self.metric}{self.operator}{self.value:g}"

    def met(self, result: CandidateCollection, distance: float) -> bool:
        """Whether ``result`` meets the condition; never when the metric is
        undefined for it."""
        measured = _measure(result, self.metric, distance)
        if measured is None:
            return False
        if self.operator == "<":
            return measured < self.value
        if self.operator == "<=":
            return measured <= self.value
        if self.operator == ">":
            return measured > self.value
        return measured >= self.value


def _measure(result: CandidateCollection, metric: str, distance: float) -> float | None:
    if metric == "agreement":
        return result.agreement(distance)
    if metric == "contradiction":
        return result.contradiction()
    if metric == "entropy":
        return result.cluster_entropy()
    if metric == "radius":
        return result.mbc_radius
    if metric == "response":
        return result.response_rate
    if metric == "similarity":
        # Forward results have no address set to compare, so never flag.
        return result.similarity() if isinstance(result, ReverseGeocode) else None
    return float(len(result.providers))


def _condition(text: str) -> Condition:
    match = _CONDITION.match(text)
    metrics = ", ".join(METRICS)
    if match is None:
        hint = (
            "; quote the condition, as the shell reads < and > as redirection"
            if text.strip().lower() in METRICS
            else ""
        )
        raise argparse.ArgumentTypeError(
            f"{text!r} is not METRIC<VALUE or METRIC>VALUE (also <=, >=), "
            f"such as 'contradiction>0.3'{hint}"
        )
    metric, operator, number = match.groups()
    metric = metric.lower()
    if metric not in METRICS:
        raise argparse.ArgumentTypeError(
            f"{metric!r} is not a metric; choose from {metrics}"
        )
    try:
        value = float(number)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{number!r} in {text!r} is not a number"
        ) from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"{number!r} in {text!r} is not finite")
    return Condition(metric, operator, value)


def _precision(name: str) -> Precision:
    try:
        return Precision[name.upper()]
    except KeyError:
        choices = ", ".join(p.name.lower() for p in Precision)
        raise argparse.ArgumentTypeError(f"{name!r} is not one of {choices}") from None


# --------------------------------------------------------------------------- #
# Input
# --------------------------------------------------------------------------- #


def _read_queries(args: argparse.Namespace, stdin: IO[str]) -> list[Any]:
    """The queries from the command line or ``--input``, as strings for
    geocoding and ``geopy.point.Point`` objects for reverse geocoding."""
    parse = _point if args.command == "reverse" else str
    if args.queries:
        if args.input:
            raise SystemExit(
                "give queries on the command line or with --input, not both"
            )
        return [parse(q) for q in args.queries]
    if not args.input:
        raise SystemExit(
            "no queries: give some, or --input FILE (- for standard input)"
        )
    if args.input == "-":
        return [parse(line) for line in stdin.read().splitlines() if line.strip()]
    with open(args.input, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    if args.command == "reverse":
        return _points_from_rows(rows, header, args.columns)
    if args.column in header:
        index = header.index(args.column)
        rows = rows[1:]
    else:
        index = 0
    return [row[index] for row in rows if row and row[index].strip()]


def _points_from_rows(
    rows: list[list[str]], header: list[str], columns: str
) -> list[Any]:
    wanted = [c.strip() for c in columns.split(",")]
    if len(wanted) != 2:
        raise SystemExit("--columns must name two columns, LAT,LON")
    lower = [h.lower() for h in header]
    aliases = {
        wanted[0].lower(): ["latitude", "lat", "y"],
        wanted[1].lower(): ["longitude", "lon", "lng", "long", "x"],
    }
    indices: list[int] = []
    for name, fallbacks in aliases.items():
        for candidate in [name, *fallbacks]:
            if candidate in lower:
                indices.append(lower.index(candidate))
                break
    if len(indices) == 2:
        body = rows[1:]
    else:
        indices = [0, 1]
        body = rows
    return [
        GeopyPoint(float(row[indices[0]]), float(row[indices[1]]))
        for row in body
        if len(row) > max(indices) and row[indices[0]].strip()
    ]


def _point(text: str) -> GeopyPoint:
    try:
        return GeopyPoint(text)
    except ValueError:
        raise SystemExit(f"{text!r} is not a point; give LAT,LON") from None


# --------------------------------------------------------------------------- #
# Views and output
# --------------------------------------------------------------------------- #


R = TypeVar("R", bound=CandidateCollection)


def _view(result: R, args: argparse.Namespace) -> R:
    """``result`` narrowed by ``--precision``, ``--at-least``, ``--at-most``
    and ``--confident``, then by ``--first``: each provider's best-ranked
    answer that passes the filters."""
    if args.precision is not None:
        result = result.exactly(args.precision)
    if args.at_least is not None:
        result = result.at_least(args.at_least)
    if args.at_most is not None:
        result = result.at_most(args.at_most)
    if args.confident is not None:
        result = result.confident(args.confident)
    if args.first:
        result = result.first_choices()
    return result


def _fmt_metres(metres: float | None) -> str:
    if metres is None:
        return "-"
    return f"{metres / 1000:.1f} km" if metres >= 10000 else f"{metres:.0f} m"


def _fmt_share(share: float | None) -> str:
    return "-" if share is None else f"{share:.0%}"


def _fmt_point(candidate: Candidate) -> str:
    return f"{candidate.point.latitude:.5f}, {candidate.point.longitude:.5f}"


def _query_text(result: CandidateCollection) -> str:
    query = result.query
    if isinstance(query, GeopyPoint):
        return f"{query.latitude:.5f}, {query.longitude:.5f}"
    return str(query)


def _responses_text(result: CandidateCollection) -> str:
    """ "3 of 5 providers answered (no match: X; failed: Y)", or nothing
    when the providers asked are unknown. These are the query's providers,
    before any filter: a provider whose answers were all filtered out still
    answered."""
    asked, answered = result.asked, result.answered
    if asked is None or answered is None:
        return ""
    silent = [
        f"{what}: {', '.join(names)}"
        for what, names in (("no match", result.no_match), ("failed", result.failed))
        if names
    ]
    return (
        f"  {len(answered)} of {len(asked)} provider{'s' if len(asked) != 1 else ''}"
        " answered" + (f" ({'; '.join(silent)})" if silent else "") + "\n"
    )


def _responses_row(result: CandidateCollection) -> list[Any]:
    """The ``asked``, ``answered`` (a count), ``no_match`` and ``failed``
    summary columns, blank when the providers asked are unknown."""
    answered = result.answered
    if answered is None:
        return ["", "", "", ""]
    return [
        ";".join(result.asked or []),
        len(answered),
        ";".join(result.no_match or []),
        ";".join(result.failed or []),
    ]


def _round(value: float | None, places: int = 0) -> float | int | str:
    if value is None:
        return ""
    return round(value, places) if places else round(value)


def _text_geocode(result: Geocode, args: argparse.Namespace, out: IO[str]) -> None:
    clusters = result.clusters(epsilon=args.epsilon)
    out.write(f"{_query_text(result)}\n")
    out.write(_responses_text(result))
    if not len(result):
        out.write("  no candidates\n\n")
        return
    medoid = result.medoid
    agreement = result.agreement(args.distance)
    out.write(
        f"  {len(result)} candidate{'s' if len(result) != 1 else ''} from "
        f"{len(result.providers)} provider{'s' if len(result.providers) != 1 else ''}"
        f" · agreement {_fmt_share(agreement)} within {_fmt_metres(args.distance)}"
        f" · bounding radius {_fmt_metres(result.mbc_radius)}"
        f" · {len(clusters)} cluster{'s' if len(clusters) != 1 else ''}"
        f" at {_fmt_metres(args.epsilon)}\n"
    )
    agreed = result.agreed_components
    if agreed:
        out.write(
            "  agreed: " + ", ".join(f"{k} {v}" for k, v in agreed.items()) + "\n"
        )
    merges = result.merge_distances()
    if merges:
        natural = result.natural_distance()
        out.write("  groups at: " + ", ".join(_fmt_metres(m) for m in merges))
        out.write(f" (natural cut {_fmt_metres(natural)})\n" if natural else "\n")
    width = max(len(c.provider) for c in result)
    for c, metres, label in zip(result, result.medoid_distances, clusters.labels):
        tag = " medoid" if c is medoid else ""
        conf = "" if c.confidence is None else f" {c.confidence:.0%}"
        out.write(
            f"  {c.provider:<{width}} #{c.rank} {str(c.precision):<12}{conf:>5} "
            f"{_fmt_point(c)}  {_fmt_metres(metres):>7} to medoid  cluster {label}"
            f"{tag}\n    {c.address}\n"
        )
    out.write("\n")


def _text_reverse(
    result: ReverseGeocode, args: argparse.Namespace, out: IO[str]
) -> None:
    out.write(f"{_query_text(result)}\n")
    out.write(_responses_text(result))
    if not len(result):
        out.write("  no candidates\n\n")
        return
    similarity = result.similarity()
    nearest = result.nearest
    consensus = result.consensus
    out.write(
        f"  {len(result)} candidate{'s' if len(result) != 1 else ''} from "
        f"{len(result.providers)} provider{'s' if len(result.providers) != 1 else ''}"
        f" · bounding radius {_fmt_metres(result.mbc_radius)}"
        + (f" · addresses {similarity:.0%} alike" if similarity is not None else "")
        + "\n"
    )
    if consensus is not None:
        out.write(f"  consensus: {consensus.address}\n")
    agreed = result.agreed_components
    if agreed:
        out.write(
            "  agreed: " + ", ".join(f"{k} {v}" for k, v in agreed.items()) + "\n"
        )
    width = max(len(c.provider) for c in result)
    for c, metres, sim in zip(result, result.displacements, result.similarities):
        tags = (" nearest" if c is nearest else "") + (
            " consensus" if c is consensus else ""
        )
        out.write(
            f"  {c.provider:<{width}} #{c.rank} {str(c.precision):<12} "
            f"{_fmt_point(c)}  {_fmt_metres(metres):>7} away  "
            f"{_fmt_share(sim)} alike{tags}\n"
            f"    {c.address}\n"
        )
    out.write("\n")


def _rows_geocode(result: Geocode, args: argparse.Namespace) -> Iterator[list[Any]]:
    clusters = result.clusters(epsilon=args.epsilon)
    query = _query_text(result)
    for c, metres, label in zip(result, result.medoid_distances, clusters.labels):
        yield [
            query,
            c.provider,
            c.rank,
            c.point.latitude,
            c.point.longitude,
            c.address,
            str(c.precision),
            "" if c.confidence is None else c.confidence,
            _round(metres),
            int(label),
        ]


def _rows_reverse(
    result: ReverseGeocode, args: argparse.Namespace
) -> Iterator[list[Any]]:
    query = _query_text(result)
    for c, metres, sim in zip(result, result.displacements, result.similarities):
        yield [
            query,
            c.provider,
            c.rank,
            c.point.latitude,
            c.point.longitude,
            c.address,
            str(c.precision),
            "" if c.confidence is None else c.confidence,
            _round(metres),
            round(sim, 3),
        ]


def _summary_geocode(result: Geocode, args: argparse.Namespace) -> list[Any]:
    medoid = result.medoid
    return [
        _query_text(result),
        len(result),
        ";".join(result.providers),
        *_responses_row(result),
        _round(result.agreement(args.distance), 3) if len(result) else "",
        _round(result.mbc_radius),
        len(result.clusters(epsilon=args.epsilon)) if len(result) else 0,
        _round(result.natural_distance()),
        "" if medoid is None else medoid.provider,
        "" if medoid is None else medoid.point.latitude,
        "" if medoid is None else medoid.point.longitude,
        "" if medoid is None else medoid.address,
    ]


def _summary_reverse(result: ReverseGeocode, args: argparse.Namespace) -> list[Any]:
    nearest = result.nearest
    consensus = result.consensus
    displacements = dict(zip(result, result.displacements))
    return [
        _query_text(result),
        len(result),
        ";".join(result.providers),
        *_responses_row(result),
        _round(result.similarity(), 3),
        _round(result.mbc_radius),
        "" if nearest is None else nearest.provider,
        "" if nearest is None else _round(displacements[nearest]),
        "" if consensus is None else consensus.provider,
        "" if consensus is None else consensus.address,
    ]


def _report_row(p: ProviderReport) -> list[Any]:
    return [
        p.provider,
        p.results,
        p.asked,
        p.answered,
        p.no_match,
        p.failed,
        _round(p.answer_rate, 3),
        _round(p.no_match_rate, 3),
        _round(p.failure_rate, 3),
        p.first_choices,
        p.compared,
        _round(p.median_distance),
        _round(p.p90_distance),
        p.odd_one_out,
        _round(p.odd_one_out_rate, 3),
        _round(p.confidence, 3),
        p.confidences,
        *p.precisions.values(),
    ]


def _precision_mix(p: ProviderReport) -> str:
    return ", ".join(f"{level} {n}" for level, n in p.precisions.items() if n) or "-"


def _text_report(report: BatchReport, out: IO[str]) -> None:
    """The providers across the batch as two tables: one row per provider,
    then the median distance between each pair's first choices."""
    out.write(
        f"{report.results} quer{'y' if report.results == 1 else 'ies'}, "
        f"{len(report.providers)} provider"
        f"{'' if len(report.providers) == 1 else 's'}\n"
    )
    if not report.providers:
        return
    header = (
        "provider",
        "asked",
        "answered",
        "no match",
        "failed",
        "compared",
        "median",
        "p90",
        "odd one out",
        "confidence",
        "precision (first choices)",
    )
    rows = [
        (
            p.provider,
            str(p.asked),
            _fmt_share(p.answer_rate),
            _fmt_share(p.no_match_rate),
            _fmt_share(p.failure_rate),
            str(p.compared),
            _fmt_metres(p.median_distance),
            _fmt_metres(p.p90_distance),
            "-"
            if p.odd_one_out_rate is None
            else f"{p.odd_one_out} ({p.odd_one_out_rate:.0%})",
            "-" if p.confidence is None else f"{p.confidence:.2f} ({p.confidences})",
            _precision_mix(p),
        )
        for p in report.providers.values()
    ]
    out.write("\n" + _table(header, rows, left=(0, len(header) - 1)))
    names = [p.provider for p in report.providers.values() if p.first_choices]
    if report.pairs:
        out.write("\nmedian distance between first choices\n")
        numbered = [f"{i} {name}" for i, name in enumerate(names, 1)]
        matrix = [
            (
                numbered[i],
                *(
                    "" if i == j else _fmt_metres(report.median_distance(a, b))
                    for j, b in enumerate(names)
                ),
            )
            for i, a in enumerate(names)
        ]
        out.write(
            _table(("", *(str(i) for i in range(1, len(names) + 1))), matrix, left=(0,))
        )
    out.write(
        "\ncompared: queries with first choices from at least three providers, "
        "over which median and p90 (distance from the medoid of the first "
        f"choices) and odd one out (at {_fmt_metres(report.distance)}) count\n"
    )


def _table(
    header: Sequence[str], rows: Sequence[Sequence[str]], left: Sequence[int]
) -> str:
    """Columns padded to their widest cell, left-aligned where named in
    ``left`` and right-aligned otherwise."""
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]

    def line(cells: Sequence[str]) -> str:
        return "  ".join(
            c.ljust(w) if i in left else c.rjust(w)
            for i, (c, w) in enumerate(zip(cells, widths))
        ).rstrip()

    return "".join(line(r) + "\n" for r in [header, *rows])


def _write(
    results: Iterable[Any],
    args: argparse.Namespace,
    out: IO[str],
    err: IO[str],
    total: int,
) -> None:
    reverse = args.command == "reverse"
    progress = not args.quiet and total > 1 and err.isatty()
    conditions: list[Condition] = args.flag

    def each() -> Iterator[Any]:
        for i, result in enumerate(results, 1):
            if progress:
                err.write(f"\r{i}/{total}")
                err.flush()
            view = _view(result, args)
            if not conditions or any(c.met(view, args.distance) for c in conditions):
                yield view
        if progress:
            err.write("\r" + " " * 12 + "\r")

    if args.format in ("report", "report-csv"):
        report = batch_report(each(), distance=args.distance)
        if args.format == "report":
            _text_report(report, out)
        else:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(REPORT_COLUMNS)
            writer.writerows(_report_row(p) for p in report.providers.values())
    elif args.format == "text":
        for result in each():
            (_text_reverse if reverse else _text_geocode)(result, args, out)
    elif args.format == "geojson":
        features = []
        for result in each():
            if reverse:
                features.extend(result.features())
            else:
                features.extend(result.clusters(epsilon=args.epsilon).features())
        collection = {"type": "FeatureCollection", "features": features}
        out.write(json.dumps(collection, indent=args.indent) + "\n")
    elif args.format == "csv":
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(REVERSE_CANDIDATE_COLUMNS if reverse else CANDIDATE_COLUMNS)
        for result in each():
            writer.writerows(
                (_rows_reverse if reverse else _rows_geocode)(result, args)
            )
    else:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(REVERSE_SUMMARY_COLUMNS if reverse else SUMMARY_COLUMNS)
        for result in each():
            writer.writerow(
                (_summary_reverse if reverse else _summary_geocode)(result, args)
            )


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def _build_pool(args: argparse.Namespace) -> GeocoderPool:
    if args.config:
        return GeocoderPool.fromfile(
            args.config, skip_errors=not args.fail, cache=args.cache
        )
    return GeocoderPool(skip_errors=not args.fail, cache=args.cache)


def main(
    argv: Sequence[str] | None = None,
    *,
    pool: GeocoderPool | None = None,
    stdin: IO[str] | None = None,
    stdout: IO[str] | None = None,
    stderr: IO[str] | None = None,
) -> int:
    """Runs the command and returns its exit status: 0 on success, 1 when a
    provider failed under ``--fail`` or the configuration is bad, 2 for a
    usage error. ``pool`` replaces the one built from the arguments, for
    tests and embedding."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    args = _parser().parse_args(argv)
    if args.confident is not None and not 0 <= args.confident <= 1:
        _parser().error("--confident must be between 0 and 1")
    try:
        queries = _read_queries(args, stdin or sys.stdin)
    except SystemExit as exc:
        err.write(f"errorgeopy: {exc}\n")
        return 2
    except OSError as exc:
        err.write(f"errorgeopy: {exc}\n")
        return 2
    try:
        pool = pool or _build_pool(args)
    except (ConfigError, OSError, ValueError) as exc:
        err.write(f"errorgeopy: {exc}\n")
        return 1
    many: Callable[[Iterable[Any]], Iterator[Any]] = (
        pool.reverse_many if args.command == "reverse" else pool.geocode_many
    )
    with warnings.catch_warnings():
        if args.quiet:
            warnings.simplefilter("ignore")
        else:
            warnings.simplefilter("always")

            def show(message: Warning | str, *_: Any, **__: Any) -> None:
                err.write(f"warning: {message}\n")

            warnings.showwarning = show
        try:
            _write(many(queries), args, out, err, len(queries))
        except Exception as exc:  # a provider failure under --fail, or a bad point
            err.write(f"errorgeopy: {type(exc).__name__}: {exc}\n")
            return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
