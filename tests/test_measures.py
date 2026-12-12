"""Unitless measures of disagreement: claimed radii, displacement ratios,
contradiction and cluster entropy."""

from __future__ import annotations

import math

import numpy as np
import pytest

from errorgeopy import TYPICAL_RADII, BBox, Candidate, Geocode, Precision

from .conftest import make_location, some

LAT_M = 110_574.0  # metres per degree of latitude near the equator
LON_M = 111_320.0  # ... and of longitude


def answer(
    east: float,
    north: float,
    precision: Precision = Precision.UNKNOWN,
    bbox: BBox | None = None,
    provider: str = "P",
) -> Candidate:
    """A candidate at (east, north) metres from (0, 0)."""
    location = make_location(provider, north / LAT_M, east / LON_M)
    return Candidate(location, provider, precision=precision, bbox=bbox)


def square(east: float, north: float, half: float) -> BBox:
    """A box ``half`` metres either side of (east, north)."""
    return (
        (east - half) / LON_M,
        (north - half) / LAT_M,
        (east + half) / LON_M,
        (north + half) / LAT_M,
    )


def test_claimed_radii_from_boxes_and_precision() -> None:
    g = Geocode(
        [
            answer(0, 0, Precision.POINT, square(0, 0, 100)),
            answer(10, 0, Precision.STREET),
            answer(20, 0, Precision.UNKNOWN),
        ]
    )
    box, street, unknown = g.claimed_radii()
    assert some(box) == pytest.approx(100 * math.sqrt(2), rel=0.01)
    assert street == TYPICAL_RADII[Precision.STREET]
    assert unknown is None
    assert g.claimed_radii(typical=None)[1:] == [None, None]
    assert g.claimed_radii(typical={Precision.UNKNOWN: 7})[2] == 7.0


def test_typical_radius_is_a_floor_for_boxes() -> None:
    # A street matched as one short OpenStreetMap segment: its 30 m box
    # claims the typical street radius, and a wide box keeps its own.
    g = Geocode(
        [
            answer(0, 0, Precision.STREET, square(0, 0, 30)),
            answer(10, 0, Precision.STREET, square(10, 0, 1000)),
            answer(20, 0, Precision.UNKNOWN, square(20, 0, 30)),
        ]
    )
    segment, wide, unknown = g.claimed_radii()
    assert segment == TYPICAL_RADII[Precision.STREET]
    assert some(wide) == pytest.approx(1000 * math.sqrt(2), rel=0.01)
    assert some(unknown) == pytest.approx(30 * math.sqrt(2), rel=0.01)
    assert some(g.claimed_radii(typical=None)[0]) == pytest.approx(
        30 * math.sqrt(2), rel=0.01
    )


def test_street_segments_1_km_apart_do_not_contradict() -> None:
    segments = Geocode(
        [
            answer(0, 0, Precision.STREET, square(0, 0, 20)),
            answer(900, 0, Precision.STREET, square(900, 0, 20)),
        ]
    )
    assert segments.contradiction() == 0.0
    assert segments.contradiction(typical=None) == 1.0


def test_typical_radii_grow_as_precision_falls() -> None:
    ordered = [TYPICAL_RADII[p] for p in sorted(TYPICAL_RADII, reverse=True)]
    assert ordered == sorted(ordered)
    assert Precision.UNKNOWN not in TYPICAL_RADII


def test_two_km_apart_as_suburbs_and_as_rooftops() -> None:
    suburbs = Geocode(
        [answer(0, 0, Precision.LOCALITY), answer(2000, 0, Precision.LOCALITY)]
    )
    rooftops = Geocode(
        [answer(0, 0, Precision.POINT), answer(2000, 0, Precision.POINT)]
    )
    assert suburbs.displacement_ratios()[0, 1] == pytest.approx(0.4, rel=0.01)
    assert rooftops.displacement_ratios()[0, 1] == pytest.approx(100, rel=0.01)
    assert suburbs.contradiction() == 0.0
    assert rooftops.contradiction() == 1.0


def test_displacement_ratios_matrix() -> None:
    g = Geocode(
        [
            answer(0, 0, Precision.POINT),
            answer(15, 0, Precision.POINT),
            answer(0, 400, Precision.STREET),
            answer(0, 0, Precision.UNKNOWN),
        ]
    )
    r = g.displacement_ratios()
    assert r.shape == (4, 4)
    assert np.allclose(np.diag(r), 0)
    assert r[0, 1] == pytest.approx(15 / 20, rel=0.01)
    assert r[0, 2] == pytest.approx(400 / 510, rel=0.01)
    assert np.isnan(r[0, 3]) and np.isnan(r[3, 0])
    assert np.allclose(r[:3, :3], r[:3, :3].T)
    # Pairs with an unknown radius take no part: 3 pairs, none over 1.
    assert g.contradiction() == 0.0


def test_contradiction_share() -> None:
    g = Geocode(
        [
            answer(0, 0, Precision.POINT),
            answer(5, 0, Precision.POINT),
            answer(1000, 0, Precision.POINT),
        ]
    )
    # (0,1) compatible; (0,2) and (1,2) contradict.
    assert g.contradiction() == pytest.approx(2 / 3)


def test_zero_radii() -> None:
    zero = {Precision.POINT: 0.0}
    apart = Geocode([answer(0, 0, Precision.POINT), answer(10, 0, Precision.POINT)])
    assert apart.displacement_ratios(zero)[0, 1] == math.inf
    assert apart.contradiction(zero) == 1.0
    same = Geocode([answer(0, 0, Precision.POINT), answer(0, 0, Precision.POINT)])
    assert same.displacement_ratios(zero)[0, 1] == 0.0


def test_contradiction_needs_pairs() -> None:
    assert Geocode([]).displacement_ratios().shape == (0, 0)
    assert Geocode([]).contradiction() is None
    assert Geocode([answer(0, 0, Precision.POINT)]).contradiction() is None
    unknown = Geocode([answer(0, 0), answer(10, 0)])
    assert unknown.contradiction() is None


def test_cluster_entropy(high_street: list[Candidate]) -> None:
    g = Geocode(high_street)
    # Split four and three at the natural distance.
    expected = -(4 / 7 * math.log(4 / 7) + 3 / 7 * math.log(3 / 7)) / math.log(7)
    assert g.cluster_entropy() == pytest.approx(expected)
    assert g.cluster_entropy(distance=100_000) == 0.0
    assert g.cluster_entropy(distance=1) == pytest.approx(1.0)
    assert some(g.cluster_entropy(distance=2000)) > some(g.cluster_entropy())


def test_cluster_entropy_small() -> None:
    assert Geocode([answer(0, 0)]).cluster_entropy() is None
    two = Geocode([answer(0, 0), answer(5000, 0)])
    assert two.cluster_entropy() is None  # no natural distance for two
    assert two.cluster_entropy(distance=1000) == pytest.approx(1.0)
    assert two.cluster_entropy(distance=10_000) == 0.0


FIJI = [(-16.5, 179.99), (-16.5, -179.99), (-16.51, 179.995)]
"""Three answers either side of the 180° meridian, at most 2 km apart."""


def test_distances_across_the_antimeridian() -> None:
    from geopy.distance import geodesic

    from .conftest import make_candidate

    g = Geocode(
        [make_candidate(str(i), la, lo, str(i)) for i, (la, lo) in enumerate(FIJI)]
    )
    assert g.medoid is not None and g.mbc_radius is not None
    medoid = (g.medoid.point.latitude, g.medoid.point.longitude)
    for point, metres in zip(FIJI, g.medoid_distances, strict=True):
        assert metres == pytest.approx(geodesic(point, medoid).m, abs=1)
    assert 1000 < g.mbc_radius < 1100
    assert g.agreement(2000) == 1.0
    assert len(g.clusters(epsilon=2500)) == 1


@pytest.mark.parametrize(
    ("longitudes", "expected"),
    [
        ([179.9, -179.9], 180),
        ([10, 20], 15),
        ([-170, 170], 180),
        ([0], 0),
        ([-90, 90, 0], 0),
    ],
)
def test_mean_longitude(longitudes: list[float], expected: float) -> None:
    from errorgeopy import _utils

    assert abs(_utils.mean_longitude(longitudes)) == pytest.approx(abs(expected))


def test_medoid_is_the_least_total_distance_and_central_the_nearest_centroid() -> None:
    from .conftest import make_candidate

    # Along the equator, in km: five answers at 0, one at 4, three at 10.
    # The centroid is at 3.8 km, nearest the stray answer at 4; the answers
    # at 0 have the least total distance to the rest (34 km against 38).
    km = 1 / 111.32
    spots = [0.0] * 5 + [4.0] + [10.0] * 3
    g = Geocode(
        [make_candidate(f"{x} km", 0, x * km, f"P{i}") for i, x in enumerate(spots)]
    )
    assert some(g.medoid).provider == "P0"
    assert some(g.central).provider == "P5"
    assert g.medoid_distances[0] == 0 and g.medoid_distances[5] == pytest.approx(
        4000, rel=0.01
    )
    assert g.agreement(1000) == pytest.approx(5 / 9)


def test_medoid_and_central_empty() -> None:
    assert Geocode([]).medoid is None and Geocode([]).central is None


def test_cluster_entropy_noise_floor() -> None:
    """Rooftop answers a metre or two apart are one place: entropy 0, not
    the 0.58 of splitting them at the largest of their tiny gaps."""
    roofs = Geocode(
        [
            answer(0, 0, Precision.POINT),
            answer(1, 0, Precision.POINT),
            answer(0, 2, Precision.POINT),
        ]
    )
    assert roofs.noise_floor() == 20.0
    assert roofs.cluster_entropy() == 0.0
    assert some(roofs.cluster_entropy(min_distance=0)) > 0.5, "every merge counts"
    # Unknown precision claims no radius, so no floor.
    bare = Geocode([answer(0, 0), answer(1, 0), answer(0, 2)])
    assert bare.noise_floor() == 0.0
    assert some(bare.cluster_entropy()) > 0.5
