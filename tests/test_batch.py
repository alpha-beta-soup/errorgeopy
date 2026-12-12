"""Providers across a batch of results: batch_report()."""

from __future__ import annotations

import dataclasses

import geopy.exc
import pytest

from errorgeopy import (
    BatchReport,
    Candidate,
    Geocode,
    Geocoder,
    GeocoderPool,
    Precision,
    ProviderPair,
    ProviderReport,
    ReverseGeocode,
    batch_report,
)

from .conftest import make_location, some
from .test_geocoders import FakeGeocoder

# Four providers that agree in Petone, and one far away in Auckland.
PETONE = {
    "Nominatim": (-41.2235, 174.8710),
    "ArcGIS": (-41.2230, 174.8700),
    "Photon": (-41.2240, 174.8705),
    "OpenCage": (-41.2233, 174.8698),
}
AUCKLAND = (-36.8485, 174.7633)


def answer(
    provider: str,
    lat: float,
    lon: float,
    rank: int = 0,
    precision: Precision = Precision.LOCALITY,
    confidence: float | None = None,
) -> Candidate:
    return Candidate(
        make_location(provider, lat, lon),
        provider,
        rank,
        precision=precision,
        confidence=confidence,
    )


def stray_batch(n: int = 4) -> list[Geocode]:
    """``n`` queries in which "Stray" always answers in Auckland, "Silent"
    never answers and "Broken" always fails."""
    asked = [*PETONE, "Stray", "Silent", "Broken"]
    results = []
    for i in range(n):
        candidates = [answer(p, *xy) for p, xy in PETONE.items()]
        candidates.append(answer("Stray", *AUCKLAND))
        results.append(
            Geocode(
                candidates,
                query=f"q{i}",
                asked=asked,
                failed=["Broken"],
            )
        )
    return results


def test_odd_one_out_silent_and_failing_providers() -> None:
    report = batch_report(stray_batch())
    assert isinstance(report, BatchReport)
    assert report.results == 4
    assert list(report.providers) == [*PETONE, "Stray", "Silent", "Broken"]

    stray = report.providers["Stray"]
    assert isinstance(stray, ProviderReport)
    assert (stray.asked, stray.answered, stray.no_match, stray.failed) == (4, 4, 0, 0)
    assert stray.answer_rate == 1.0
    assert stray.odd_one_out == 4 and stray.odd_one_out_rate == 1.0
    assert stray.compared == 4
    assert some(stray.median_distance) > 400_000  # Petone to Auckland
    assert stray.p90_distance == pytest.approx(stray.median_distance)

    for name in PETONE:
        p = report.providers[name]
        assert p.odd_one_out == 0 and p.odd_one_out_rate == 0.0
        assert some(p.median_distance) < 200

    silent = report.providers["Silent"]
    assert (silent.asked, silent.answered, silent.no_match) == (4, 0, 4)
    assert silent.no_match_rate == 1.0 and silent.answer_rate == 0.0
    assert silent.first_choices == 0 and silent.compared == 0
    assert silent.median_distance is None and silent.p90_distance is None
    assert silent.odd_one_out_rate is None
    assert silent.confidence is None

    broken = report.providers["Broken"]
    assert (broken.failed, broken.no_match, broken.answered) == (4, 0, 0)
    assert broken.failure_rate == 1.0

    # Pairs: only between providers with first choices.
    assert all("Silent" not in k and "Broken" not in k for k in report.pairs)
    pair = some(report.pair("Stray", "Nominatim"))
    assert isinstance(pair, ProviderPair)
    assert (pair.first, pair.second, pair.shared) == ("Nominatim", "Stray", 4)
    assert pair.median_distance > 400_000
    assert report.median_distance("Nominatim", "Stray") == pair.median_distance
    assert some(report.median_distance("Nominatim", "ArcGIS")) < 200
    assert report.median_distance("Nominatim", "Nominatim") == 0.0
    assert report.median_distance("Nominatim", "Silent") is None
    assert report.median_distance("Nobody", "Nobody") is None


def test_each_provider_counts_once_per_query() -> None:
    # Nominatim's second answer is in Auckland; its first choice is in Petone.
    candidates = [answer(p, *xy) for p, xy in PETONE.items()]
    candidates.append(answer("Nominatim", *AUCKLAND, rank=1))
    report = batch_report([Geocode(candidates)])
    nominatim = report.providers["Nominatim"]
    assert nominatim.first_choices == 1 and nominatim.compared == 1
    assert some(nominatim.median_distance) < 200
    assert nominatim.odd_one_out == 0


def test_precision_mix_and_confidence() -> None:
    results = [
        Geocode(
            [
                answer("A", -41.2235, 174.871, precision=Precision.POINT, confidence=1),
                answer("A", -41.2235, 174.871, 1, Precision.LOCALITY),
                answer("B", -41.2235, 174.871, precision=Precision.STREET),
            ]
        ),
        Geocode(
            [
                answer("A", -41.2235, 174.871, precision=Precision.LOCALITY),
                answer("B", -41.2235, 174.871, precision=Precision.STREET),
            ]
        ),
        Geocode([answer("A", -41.2235, 174.871, confidence=0.5)]),
    ]
    report = batch_report(results)
    a, b = report.providers["A"], report.providers["B"]
    assert list(a.precisions) == [
        Precision.POINT,
        Precision.INTERPOLATED,
        Precision.STREET,
        Precision.LOCALITY,
        Precision.REGION,
        Precision.UNKNOWN,
    ]
    # First choices only: A's rank-1 locality in the first query is not counted.
    assert a.precisions[Precision.POINT] == 1
    assert a.precisions[Precision.LOCALITY] == 2
    assert sum(a.precisions.values()) == a.first_choices == 3
    assert b.precisions[Precision.STREET] == 2 and b.precisions[Precision.POINT] == 0
    assert a.confidence == pytest.approx(0.75) and a.confidences == 2
    assert b.confidence is None and b.confidences == 0
    # Two providers are too few to compare against a medoid, but not to pair.
    assert a.compared == 0 and a.median_distance is None
    assert some(report.pair("A", "B")).shared == 2


def test_hand_built_results_without_asked() -> None:
    results = [Geocode([answer(p, *xy) for p, xy in PETONE.items()])]
    report = batch_report(results)
    for p in report.providers.values():
        assert p.results == 1 and p.first_choices == 1 and p.compared == 1
        assert (p.asked, p.answered, p.no_match, p.failed) == (0, 0, 0, 0)
        assert p.answer_rate is None and p.no_match_rate is None
        assert p.failure_rate is None
        assert p.median_distance is not None


def test_mixed_known_and_unknown_asked() -> None:
    known = Geocode(
        [answer("A", -41.2, 174.9)], asked=["A", "B"], no_match=["B"], query="k"
    )
    unknown = Geocode([answer("A", -41.2, 174.9), answer("B", -41.2, 174.9)])
    report = batch_report([known, unknown])
    a, b = report.providers["A"], report.providers["B"]
    assert (a.results, a.asked, a.answered, a.first_choices) == (2, 1, 1, 2)
    assert (b.results, b.asked, b.no_match, b.first_choices) == (2, 1, 1, 1)
    assert b.no_match_rate == 1.0


def test_empty_batch_and_empty_results() -> None:
    report = batch_report([])
    assert report.results == 0 and report.providers == {} and report.pairs == {}
    report = batch_report(iter([Geocode(), Geocode(asked=["A"])]))
    assert report.results == 2
    assert list(report.providers) == ["A"]
    assert report.providers["A"].no_match == 1


def test_views_are_measured_as_given() -> None:
    results = stray_batch(2)
    report = batch_report(r.by_provider("Stray") for r in results)
    # The record of who was asked survives the view; candidates do not.
    nominatim = report.providers["Nominatim"]
    assert nominatim.answered == 2 and nominatim.first_choices == 0
    assert report.providers["Stray"].compared == 0


def test_percentiles_interpolate() -> None:
    # Stray at increasing distances: 90th percentile above the median.
    results = []
    for k in range(1, 11):
        candidates = [answer(p, *xy) for p, xy in PETONE.items()]
        candidates.append(answer("Stray", -41.2235 + 0.01 * k, 174.8710))
        results.append(Geocode(candidates))
    stray = batch_report(results).providers["Stray"]
    assert stray.compared == 10
    assert some(stray.p90_distance) > some(stray.median_distance) > 0


def test_reverse_results_and_distance_argument() -> None:
    candidates = [answer(p, *xy) for p, xy in PETONE.items()]
    candidates.append(answer("Stray", -41.2235 + 0.05, 174.8710))  # about 5.5 km
    result = ReverseGeocode(candidates)
    assert batch_report([result]).providers["Stray"].odd_one_out == 1
    report = batch_report([result], distance=20_000)
    assert report.distance == 20_000
    assert report.providers["Stray"].odd_one_out == 0
    with pytest.raises(ValueError):
        batch_report([result], distance=-1)


def test_reports_are_frozen() -> None:
    report = batch_report(stray_batch(1))
    with pytest.raises(dataclasses.FrozenInstanceError):
        report.providers["Stray"].odd_one_out = 0  # type: ignore[misc]


def test_from_a_pool() -> None:
    near = FakeGeocoder([make_location("Petone", -41.2235, 174.8710)])
    nearby = FakeGeocoder([make_location("Petone", -41.2230, 174.8700)])
    also = FakeGeocoder([make_location("Petone", -41.2240, 174.8705)])
    far = FakeGeocoder([make_location("Auckland", *AUCKLAND)])
    empty = FakeGeocoder([])
    broken = FakeGeocoder(error=geopy.exc.GeocoderUnavailable("down"))
    limits = {"limits": {"max_retries": 0}}
    pool = GeocoderPool(
        geocoders=[
            Geocoder.from_instance(g, limits, name=n)
            for g, n in [
                (near, "Near"),
                (nearby, "Nearby"),
                (also, "Also"),
                (far, "Far"),
                (empty, "Empty"),
                (broken, "Broken"),
            ]
        ]
    )
    with pytest.warns(UserWarning):
        report = batch_report(pool.geocode_many(["a", "b", "c"]))
    assert report.results == 3
    assert report.providers["Far"].odd_one_out == 3
    assert report.providers["Empty"].no_match == 3
    assert report.providers["Broken"].failed == 3
    assert report.providers["Near"].answer_rate == 1.0
