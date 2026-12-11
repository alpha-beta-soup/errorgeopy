"""The errorgeopy command, run against a pool of fake providers."""

from __future__ import annotations

import argparse
import csv
import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import geopy.exc
import pytest
from geopy.geocoders.base import Geocoder as GeopyGeocoder
from geopy.location import Location as GeopyLocation

from errorgeopy import Geocoder, GeocoderPool, register_confidence
from errorgeopy.cli import FORMATS, main

from .conftest import make_location


class Fake(GeopyGeocoder):  # type: ignore[misc]
    def __init__(
        self, results: list[GeopyLocation], error: Exception | None = None
    ) -> None:
        super().__init__()
        self.results = results
        self.error = error

    def _answer(self, exactly_one: bool) -> Any:
        if self.error:
            raise self.error
        return self.results[0] if exactly_one else list(self.results)

    def geocode(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        return self._answer(exactly_one)

    def reverse(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        return self._answer(exactly_one)


def located(
    address: str, lat: float, lon: float, score: float | None = None
) -> GeopyLocation:
    raw: dict[str, Any] = {"address": address}
    if score is not None:
        raw["score"] = score
    return make_location(address, lat, lon, raw)


MANY: dict[str, Any] = {
    "geocode": {"exactly_one": False},
    "reverse": {"exactly_one": False},
    "limits": {"max_retries": 0},
}


@pytest.fixture
def pool() -> GeocoderPool:
    """Two providers 300 m apart in Lower Hutt, one of them reporting a score."""
    a = Fake(
        [
            located("10 High Street, Lower Hutt", -41.2100, 174.9060, 0.95),
            located("High Street, Lower Hutt", -41.2150, 174.9100, 0.5),
        ]
    )
    b = Fake([located("High St, Lower Hutt", -41.2110, 174.9090)])
    return GeocoderPool(
        geocoders=[
            Geocoder.from_instance(a, MANY, name="Alpha"),
            Geocoder.from_instance(b, MANY, name="Beta"),
        ]
    )


@pytest.fixture(autouse=True)
def fake_confidence() -> Any:
    register_confidence("Fake", lambda raw: raw.get("score"))
    yield
    from errorgeopy import confidence

    confidence._REGISTRY.pop("Fake", None)


def run(pool: GeocoderPool, *argv: str, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), pool=pool, stdin=io.StringIO(stdin), stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


# --------------------------------------------------------------------------- #
# Forward
# --------------------------------------------------------------------------- #


def test_geocode_text(pool: GeocoderPool) -> None:
    code, out, err = run(pool, "geocode", "High Street, Lower Hutt")
    assert code == 0 and err == ""
    assert out.startswith("High Street, Lower Hutt\n")
    assert "3 candidates from 2 providers" in out
    assert "medoid" in out and "groups at:" in out
    assert "Alpha #0 unknown" in out and " 95% " in out
    assert out.count("cluster 0") == 3


def test_geocode_geojson(pool: GeocoderPool) -> None:
    code, out, _ = run(pool, "geocode", "-f", "geojson", "--indent", "2", "a", "b")
    assert code == 0
    collection = json.loads(out)
    assert collection["type"] == "FeatureCollection"
    assert len(collection["features"]) == 6
    props = collection["features"][0]["properties"]
    assert (
        props["query"] == "a" and props["cluster"] == 0 and props["confidence"] == 0.95
    )
    assert {f["properties"]["query"] for f in collection["features"]} == {"a", "b"}


def test_geocode_csv(pool: GeocoderPool) -> None:
    code, out, _ = run(pool, "geocode", "--format", "csv", "a")
    assert code == 0
    rows = list(csv.DictReader(io.StringIO(out)))
    assert len(rows) == 3
    assert rows[0]["provider"] == "Alpha" and rows[0]["confidence"] == "0.95"
    assert rows[2]["provider"] == "Beta" and rows[2]["confidence"] == ""
    assert all(r["cluster"] == "0" for r in rows)
    assert rows[0]["medoid_distance"] != ""


def test_geocode_summary_from_csv_file(pool: GeocoderPool, tmp_path: Path) -> None:
    table = tmp_path / "addresses.csv"
    table.write_text("id,address\n1,High Street\n2,Queens Drive\n3,\n")
    code, out, _ = run(pool, "geocode", "--input", str(table), "--format", "summary")
    assert code == 0
    rows = list(csv.DictReader(io.StringIO(out)))
    assert [r["query"] for r in rows] == ["High Street", "Queens Drive"], (
        "blank rows skipped"
    )
    assert rows[0]["candidates"] == "3" and rows[0]["providers"] == "Alpha;Beta"
    assert rows[0]["medoid_provider"] in {"Alpha", "Beta"}
    assert 0 < float(rows[0]["agreement"]) <= 1
    assert rows[0]["clusters"] == "1"


def test_geocode_headerless_csv_uses_first_column(
    pool: GeocoderPool, tmp_path: Path
) -> None:
    table = tmp_path / "plain.csv"
    table.write_text("High Street\nQueens Drive\n")
    code, out, _ = run(pool, "geocode", "-i", str(table), "-f", "summary")
    assert code == 0
    assert [r["query"] for r in csv.DictReader(io.StringIO(out))] == [
        "High Street",
        "Queens Drive",
    ]


def test_geocode_from_stdin(pool: GeocoderPool) -> None:
    code, out, _ = run(
        pool, "geocode", "-i", "-", "-f", "summary", stdin="one\n\ntwo\n"
    )
    assert code == 0
    assert [r["query"] for r in csv.DictReader(io.StringIO(out))] == ["one", "two"]


@pytest.mark.parametrize("command", ["geocode", "reverse"])
def test_text_with_one_candidate(pool: GeocoderPool, command: str) -> None:
    query = "a" if command == "geocode" else "-41.21,174.906"
    code, out, err = run(pool, command, "--confident", "0.9", "--", query, query)
    assert code == 0 and err == ""
    assert out.count("1 candidate from 1 provider") == 2  # the batch carries on
    if command == "geocode":
        assert "agreement - within" in out


def test_views(pool: GeocoderPool) -> None:
    _, out, _ = run(pool, "geocode", "-f", "csv", "--first", "a")
    assert [r["provider"] for r in csv.DictReader(io.StringIO(out))] == [
        "Alpha",
        "Beta",
    ]
    _, out, _ = run(pool, "geocode", "-f", "csv", "--confident", "0.9", "a")
    assert [r["rank"] for r in csv.DictReader(io.StringIO(out))] == ["0"]
    _, out, _ = run(pool, "geocode", "-f", "csv", "--at-least", "street", "a")
    assert list(csv.DictReader(io.StringIO(out))) == []
    _, out, _ = run(pool, "geocode", "--at-least", "street", "a")
    assert "no candidates" in out
    _, out, _ = run(pool, "geocode", "-f", "summary", "--at-least", "street", "a")
    assert list(csv.DictReader(io.StringIO(out)))[0]["candidates"] == "0"


def test_precision_flags() -> None:
    from dataclasses import replace

    from errorgeopy import Geocode, Precision
    from errorgeopy.cli import _view

    from .conftest import make_candidate

    # Photon ranks Petone railway station above the suburb.
    rows = [
        ("Photon", 0, Precision.POINT, "station"),
        ("Photon", 1, Precision.LOCALITY, "suburb"),
        ("Nominatim", 0, Precision.LOCALITY, "suburb"),
        ("ArcGIS", 0, Precision.UNKNOWN, "?"),
    ]
    g = Geocode(
        [
            replace(make_candidate(a, 0, 0, p, r), precision=level)
            for p, r, level, a in rows
        ],
        query="Petone",
    )

    def view(**flags: Any) -> Geocode:
        args = argparse.Namespace(
            first=False, precision=None, at_least=None, at_most=None, confident=None
        )
        vars(args).update(flags)
        result = _view(g, args)
        assert isinstance(result, Geocode) and result.query == "Petone"
        return result

    first = view(first=True, precision=Precision.LOCALITY)
    assert [(c.provider, c.rank) for c in first] == [("Photon", 1), ("Nominatim", 0)]
    assert len(view(precision=Precision.LOCALITY)) == 2
    assert view(precision=Precision.UNKNOWN).addresses == ["?"]
    assert view(at_most=Precision.LOCALITY).addresses == ["suburb", "suburb"]
    assert view(first=True, at_most=Precision.LOCALITY).providers == [
        "Photon",
        "Nominatim",
    ]


def test_precision_flag_parses(pool: GeocoderPool) -> None:
    code, _, _ = run(pool, "geocode", "--first", "--precision", "locality", "a")
    assert code == 0
    code, _, _ = run(pool, "geocode", "--at-most", "street", "a")
    assert code == 0


# --------------------------------------------------------------------------- #
# Reverse
# --------------------------------------------------------------------------- #


def test_reverse_text_and_csv(pool: GeocoderPool) -> None:
    code, out, err = run(pool, "reverse", "--", "-41.2105,174.9070")
    assert code == 0 and err == ""
    assert out.startswith("-41.21050, 174.90700\n")
    assert "consensus:" in out and "nearest" in out and "alike" in out
    code, out, _ = run(pool, "reverse", "-f", "csv", "--", "-41.2105,174.9070")
    rows = list(csv.DictReader(io.StringIO(out)))
    assert len(rows) == 3 and rows[0]["query"] == "-41.21050, 174.90700"
    assert (
        float(rows[0]["displacement"]) < 200 and 0 <= float(rows[0]["similarity"]) <= 1
    )


def test_reverse_summary_from_csv(pool: GeocoderPool, tmp_path: Path) -> None:
    table = tmp_path / "points.csv"
    table.write_text("name,lat,lon\np,-41.2105,174.9070\nq,-41.2150,174.9100\n")
    code, out, _ = run(pool, "reverse", "-i", str(table), "-f", "summary")
    assert code == 0
    rows = list(csv.DictReader(io.StringIO(out)))
    assert (
        len(rows) == 2 and rows[0]["nearest_provider"] and rows[0]["consensus_address"]
    )
    assert rows[0]["nearest_displacement"] != ""
    code, out, _ = run(
        pool, "reverse", "-i", str(table), "-f", "geojson", "--columns", "lat,lon"
    )
    assert len(json.loads(out)["features"]) == 6


def test_reverse_bad_point(pool: GeocoderPool) -> None:
    code, _, err = run(pool, "reverse", "somewhere")
    assert code == 2 and "not a point" in err


# --------------------------------------------------------------------------- #
# Errors and edges
# --------------------------------------------------------------------------- #


def test_usage_errors(pool: GeocoderPool) -> None:
    code, _, err = run(pool, "geocode")
    assert code == 2 and "no queries" in err
    code, _, err = run(pool, "geocode", "a", "--input", "x.csv")
    assert code == 2 and "not both" in err
    code, _, err = run(pool, "geocode", "-i", "/nonexistent/file.csv")
    assert code == 2
    with pytest.raises(SystemExit) as exc:
        main(["geocode", "--at-least", "rooftop", "a"], pool=pool, stderr=io.StringIO())
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        main(["geocode", "--confident", "7", "a"], pool=pool, stderr=io.StringIO())


def test_failing_provider_warns_or_fails() -> None:
    bad = Fake([], error=geopy.exc.GeocoderServiceError("down"))
    good = Fake([located("x", -41.2, 174.9)])
    skipping = GeocoderPool(
        geocoders=[
            Geocoder.from_instance(bad, MANY, name="Bad"),
            Geocoder.from_instance(good, MANY, name="Good"),
        ]
    )
    code, out, err = run(skipping, "geocode", "-f", "summary", "a")
    assert code == 0 and "warning: Fake.geocode failed" in err
    assert list(csv.DictReader(io.StringIO(out)))[0]["providers"] == "Good"
    code, _, err = run(skipping, "geocode", "-q", "-f", "summary", "a")
    assert code == 0 and err == ""
    failing = GeocoderPool(
        geocoders=[Geocoder.from_instance(bad, MANY, name="Bad")], skip_errors=False
    )
    code, _, err = run(failing, "geocode", "--fail", "a")
    assert code == 1 and "GeocoderServiceError" in err


def test_silent_providers_are_reported() -> None:
    bad = Fake([], error=geopy.exc.GeocoderServiceError("down"))
    good = Fake([located("10 High Street, Lower Hutt", -41.21, 174.906)])
    empty = Fake([])
    pool = GeocoderPool(
        geocoders=[
            Geocoder.from_instance(good, MANY, name="Good"),
            Geocoder.from_instance(empty, MANY, name="Empty"),
            Geocoder.from_instance(bad, MANY, name="Bad"),
        ]
    )
    for command, query in (("geocode", "a"), ("reverse", "-41.21,174.906")):
        _, out, _ = run(pool, command, "-q", "--", query)
        assert "  1 of 3 providers answered (no match: Empty; failed: Bad)\n" in out
        _, out, _ = run(pool, command, "-q", "-f", "summary", "--", query)
        (row,) = csv.DictReader(io.StringIO(out))
        assert row["asked"] == "Good;Empty;Bad"
        assert row["answered"] == "1"
        assert row["no_match"] == "Empty" and row["failed"] == "Bad"
        assert row["providers"] == "Good"
    # a filter that leaves nothing: Good still answered the query
    _, out, _ = run(pool, "geocode", "-q", "--at-least", "street", "a")
    assert "1 of 3 providers answered" in out and "no candidates" in out
    _, out, _ = run(pool, "geocode", "-q", "-f", "summary", "--at-least", "street", "a")
    (row,) = csv.DictReader(io.StringIO(out))
    assert row["providers"] == "" and row["answered"] == "1"


def test_all_providers_answering(pool: GeocoderPool) -> None:
    _, out, _ = run(pool, "geocode", "a")
    assert "  2 of 2 providers answered\n" in out
    _, out, _ = run(pool, "reverse", "-f", "summary", "--", "-41.21,174.906")
    (row,) = csv.DictReader(io.StringIO(out))
    assert (row["answered"], row["no_match"], row["failed"]) == ("2", "", "")


def test_formats_are_documented() -> None:
    assert FORMATS == ("text", "geojson", "csv", "summary", "report", "report-csv")


def test_module_entry_point() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "errorgeopy", "--version"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0 and result.stdout.startswith("errorgeopy ")
    result = subprocess.run(
        [sys.executable, "-m", "errorgeopy"], capture_output=True, text=True
    )
    assert result.returncode == 2 and "usage:" in result.stderr


def test_first_applies_after_the_filters() -> None:
    from dataclasses import replace

    from errorgeopy import Geocode, Precision
    from errorgeopy.cli import _view

    from .conftest import make_candidate

    # Photon's top answer is a street; its second, an address point.
    street = make_candidate("street", 0, 0, "Photon", 0)
    point = make_candidate("point", 0, 0, "Photon", 1)
    g = Geocode(
        [
            replace(street, precision=Precision.STREET),
            replace(point, precision=Precision.POINT),
        ]
    )
    args = argparse.Namespace(
        first=True, precision=None, at_least=None, at_most=None, confident=None
    )
    assert _view(g, args).addresses == ["street"]
    # --first --at-least point: Photon's best point, not nothing.
    args.at_least = Precision.POINT
    assert _view(g, args).addresses == ["point"]


# --------------------------------------------------------------------------- #
# Triage (--flag) and the provider report
# --------------------------------------------------------------------------- #


class ByQuery(GeopyGeocoder):  # type: ignore[misc]
    """Answers each query from a table; no entry is no match."""

    def __init__(self, table: dict[str, list[GeopyLocation]]) -> None:
        super().__init__()
        self.table = table

    def geocode(self, query: Any, *, exactly_one: bool = True, **kwargs: Any) -> Any:
        found = self.table.get(str(query), [])
        if exactly_one:
            return found[0] if found else None
        return found


@pytest.fixture(autouse=True)
def by_query_precision() -> Any:
    """Auckland is a region, everything else a locality."""
    from errorgeopy import Precision, precision
    from errorgeopy.precision import register_precision

    register_precision(
        "ByQuery",
        lambda raw: (
            Precision.REGION if raw["address"] == "Auckland" else Precision.LOCALITY
        ),
    )
    yield
    precision._REGISTRY.pop("ByQuery", None)


def triage_pool() -> GeocoderPool:
    """Three queries: "agreed" (three providers within metres), "split"
    (Stray answers in Auckland, as a region) and "lonely" (only Alpha
    answers). Every other answer is a locality in Petone."""
    near = {
        "Alpha": (-41.2235, 174.8710),
        "Beta": (-41.2230, 174.8700),
        "Gamma": (-41.2240, 174.8705),
    }
    tables: dict[str, dict[str, list[GeopyLocation]]] = {n: {} for n in near}
    tables["Stray"] = {"split": [located("Auckland", -36.8485, 174.7633)]}
    for name, (lat, lon) in near.items():
        tables[name]["agreed"] = [located("Petone", lat, lon)]
        tables[name]["split"] = [located("Petone", lat, lon)]
    tables["Alpha"]["lonely"] = [located("Petone", *near["Alpha"])]
    broken = Fake([], error=geopy.exc.GeocoderServiceError("down"))
    return GeocoderPool(
        geocoders=[
            *(
                Geocoder.from_instance(ByQuery(t), MANY, name=n)
                for n, t in tables.items()
            ),
            Geocoder.from_instance(broken, MANY, name="Broken"),
        ]
    )


QUERIES = ("agreed", "split", "lonely")


def flagged(*conditions: str, extra: tuple[str, ...] = ()) -> list[str]:
    argv = ["geocode", "-q", "-f", "summary", *extra]
    for c in conditions:
        argv += ["--flag", c]
    code, out, err = run(triage_pool(), *argv, *QUERIES)
    assert code == 0, err
    return [row["query"] for row in csv.DictReader(io.StringIO(out))]


def test_flag_conditions() -> None:
    assert flagged() == list(QUERIES)
    assert flagged("contradiction>0.3") == ["split"]
    assert flagged("agreement<0.9") == ["split"]
    assert flagged("radius>1000") == ["split"]
    assert flagged("radius<=1000") == ["agreed"]  # lonely has no radius
    # Entropy is defined for both measurable queries; one answer has none.
    # The agreed answers are metres apart, inside the noise floor of
    # localities, so they are one cluster.
    assert flagged("entropy>=0") == ["agreed", "split"]
    assert flagged("entropy>0") == ["split"]
    assert flagged("entropy>1") == []
    assert flagged("providers<2") == ["lonely"]
    assert flagged("response<0.5") == ["lonely"]  # 1 of 5
    assert flagged("response>0.6") == ["split"]  # 4 of 5; agreed is 3 of 5
    assert flagged("response>=0.6") == ["agreed", "split"]
    # Repeated conditions: any of them.
    assert flagged("agreement<0.9", "providers<2") == ["split", "lonely"]
    assert flagged("AGREEMENT < 0.9") == ["split"]


def test_undefined_measures_never_flag() -> None:
    # "lonely" has one candidate: no agreement, radius, contradiction or
    # entropy, so neither side of any of those conditions flags it.
    for metric in ("agreement", "radius", "contradiction", "entropy"):
        assert "lonely" not in flagged(f"{metric}<1e12")
        assert "lonely" not in flagged(f"{metric}>-1")


def test_flag_applies_after_the_views() -> None:
    # Without Stray's region-level answer, "split" agrees.
    assert flagged("agreement<0.9", extra=("--at-least", "locality")) == []
    assert flagged("providers<3", extra=("--at-least", "locality")) == ["lonely"]
    assert flagged("providers>=3", extra=("--first",)) == ["agreed", "split"]


def test_flag_with_text_output() -> None:
    code, out, _ = run(
        triage_pool(), "geocode", "-q", "--flag", "providers<2", *QUERIES
    )
    assert code == 0
    assert out.startswith("lonely\n") and "agreed" not in out and "split" not in out


@pytest.mark.parametrize(
    ("condition", "message"),
    [
        ("contradiction", "quote the condition"),
        ("contradiction=0.3", "is not METRIC<VALUE"),
        ("bogus>1", "'bogus' is not a metric"),
        ("agreement<high", "'high' in 'agreement<high' is not a number"),
        ("radius>nan", "is not finite"),
        ("radius>inf", "is not finite"),
        (">0.3", "is not METRIC<VALUE"),
    ],
)
def test_flag_errors(
    condition: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["geocode", "--flag", condition, "a"], pool=triage_pool())
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "argument --flag" in err and message in err


def test_condition_parsing() -> None:
    from errorgeopy import Condition

    parse = Condition.parse
    assert parse("contradiction>0.3") == Condition("contradiction", ">", 0.3)
    assert parse(" agreement <= 0.5 ") == Condition("agreement", "<=", 0.5)
    assert parse("radius>=1e4") == Condition("radius", ">=", 10000.0)
    assert str(parse("radius>=1e4")) == "radius>=10000"
    for bad, message in (
        ("agreement", "quote the condition"),
        ("colour<3", "is not a metric"),
        ("radius<far", "is not a number"),
        ("radius<inf", "is not finite"),
    ):
        with pytest.raises(ValueError, match=message):
            parse(bad)


def test_report_text() -> None:
    code, out, err = run(triage_pool(), "geocode", "-q", "-f", "report", *QUERIES)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == "3 queries, 5 providers"
    assert lines[2].split()[:3] == ["provider", "asked", "answered"]
    stray = next(line for line in lines if line.startswith("Stray "))
    assert "33%" in stray and "1 (100%)" in stray and "region 1" in stray
    broken = next(line for line in lines if line.startswith("Broken "))
    assert broken.split()[1:5] == ["3", "0%", "0%", "100%"]
    assert "median distance between first choices" in out
    assert "5 Broken" not in out  # no first choices, so not in the matrix
    assert "odd one out (at 1000 m)" in out


def test_report_csv() -> None:
    code, out, _ = run(triage_pool(), "geocode", "-q", "-f", "report-csv", *QUERIES)
    assert code == 0
    rows = {row["provider"]: row for row in csv.DictReader(io.StringIO(out))}
    assert list(rows) == ["Alpha", "Beta", "Gamma", "Stray", "Broken"]
    stray, alpha = rows["Stray"], rows["Alpha"]
    assert (stray["asked"], stray["answered"], stray["no_match"]) == ("3", "1", "2")
    assert stray["odd_one_out"] == "1" and stray["odd_one_out_rate"] == "1.0"
    assert int(stray["median_distance"]) > 400_000
    assert alpha["first_choices"] == "3" and alpha["compared"] == "2"
    assert alpha["precision_locality"] == "3" and alpha["precision_point"] == "0"
    assert rows["Broken"]["failure_rate"] == "1.0"
    assert rows["Broken"]["median_distance"] == ""


def test_report_of_flagged_queries_and_views() -> None:
    code, out, _ = run(
        triage_pool(),
        "geocode",
        "-q",
        "-f",
        "report-csv",
        "--flag",
        "contradiction>0",
        *QUERIES,
    )
    assert code == 0
    rows = {row["provider"]: row for row in csv.DictReader(io.StringIO(out))}
    assert rows["Alpha"]["asked"] == "1"  # only "split"
    code, out, _ = run(
        triage_pool(), "geocode", "-q", "-f", "report", "--flag", "providers>9", "a"
    )
    assert code == 0 and out == "0 queries, 0 providers\n"


def test_report_with_confidence(pool: GeocoderPool) -> None:
    code, out, _ = run(pool, "geocode", "-q", "-f", "report-csv", "a", "b")
    rows = {row["provider"]: row for row in csv.DictReader(io.StringIO(out))}
    assert rows["Alpha"]["confidence"] == "0.95"  # its first choice only
    assert rows["Alpha"]["confidences"] == "2"
    assert rows["Beta"]["confidence"] == ""
    code, out, _ = run(pool, "geocode", "-q", "-f", "report", "a")
    assert "0.95 (1)" in out


def test_report_reverse(pool: GeocoderPool) -> None:
    code, out, _ = run(pool, "reverse", "-q", "-f", "report", "--", "-41.21,174.906")
    assert code == 0 and out.startswith("1 query, 2 providers\n")


def test_flag_similarity_is_reverse_only(pool: GeocoderPool) -> None:
    def rows(command: str, query: str, condition: str) -> int:
        argv = [command, "-q", "-f", "summary", "--flag", condition, "--", query]
        code, out, err = run(pool, *argv)
        assert code == 0, err
        return len(list(csv.DictReader(io.StringIO(out))))

    point = "-41.21,174.906"
    assert rows("reverse", point, "similarity>=0") == 1
    assert rows("reverse", point, "similarity>1") == 0
    # A forward result has no address set to compare: never flagged.
    assert rows("geocode", "a", "similarity>=0") == 0
    assert rows("geocode", "a", "similarity<2") == 0
