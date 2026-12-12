"""The covariance ellipse and the medoid circle."""

from __future__ import annotations

import math

import pytest
from shapely.geometry import LineString, Point, Polygon

from errorgeopy import Candidate, Ellipse, Geocode
from errorgeopy._geometry import ellipse_scale, share_radius

from .conftest import make_candidate, some

# Metres per degree near the equator, close enough for 1% tolerances.
LAT_M = 110_574.0
LON_M = 111_320.0


def at(points: list[tuple[float, float]]) -> Geocode:
    """Candidates at (east, north) offsets in metres from (0, 0)."""
    return Geocode(
        [
            make_candidate(f"answer {i}", north / LAT_M, east / LON_M, f"P{i}")
            for i, (east, north) in enumerate(points)
        ]
    )


def test_ellipse_scale() -> None:
    assert ellipse_scale(1 - math.exp(-0.5)) == pytest.approx(1.0)
    assert ellipse_scale(0.95) == pytest.approx(2.4477, abs=1e-4)
    for bad in (0, 1, -0.1, 1.5, True):
        with pytest.raises(ValueError):
            ellipse_scale(bad)


def test_ellipse_axes_of_a_cross() -> None:
    # Sample variances: east 2 * 300^2 / 3, north 2 * 100^2 / 3.
    g = at([(-300, 0), (300, 0), (0, -100), (0, 100)])
    axes = some(g.ellipse_axes(0.95))
    assert isinstance(axes, Ellipse)
    k = ellipse_scale(0.95)
    assert axes.semi_major == pytest.approx(k * 300 * math.sqrt(2 / 3), rel=0.01)
    assert axes.semi_minor == pytest.approx(k * 100 * math.sqrt(2 / 3), rel=0.01)
    assert axes.bearing == pytest.approx(90, abs=0.5)


@pytest.mark.parametrize(
    ("points", "bearing"),
    [
        ([(0, -500), (10, 0), (0, 500), (-10, 100)], 0),
        ([(-500, -500), (0, 10), (500, 500), (10, 0)], 45),
        ([(-500, 500), (0, 10), (500, -500), (10, 0)], 135),
    ],
)
def test_ellipse_bearing(points: list[tuple[float, float]], bearing: float) -> None:
    axes = some(at(points).ellipse_axes())
    assert min(abs(axes.bearing - bearing), 180 - abs(axes.bearing - bearing)) < 1
    assert 0 <= axes.bearing < 180
    assert axes.semi_major > 10 * axes.semi_minor


def test_ellipse_scales_with_p() -> None:
    g = at([(-300, 0), (300, 0), (0, -100), (0, 100), (50, 40)])
    big, small = some(g.ellipse_axes(0.95)), some(g.ellipse_axes(0.5))
    ratio = math.sqrt(math.log(20) / math.log(2))
    assert big.semi_major / small.semi_major == pytest.approx(ratio)
    assert big.bearing == pytest.approx(small.bearing)


def test_ellipse_geometry(high_street: list[Candidate]) -> None:
    g = Geocode(high_street)
    shape = some(g.ellipse())
    assert isinstance(shape, Polygon) and shape.is_valid
    assert shape.contains(some(g.centroid))
    axes = some(g.ellipse_axes())
    # Area in the local projection matches pi * a * b.
    local = g._to_local(shape)
    assert local.area == pytest.approx(
        math.pi * axes.semi_major * axes.semi_minor, rel=0.01
    )
    # The 95% ellipse takes in most of the answers, a 10% one few.
    inside = sum(shape.contains(Point(c.point.longitude, c.point.latitude)) for c in g)
    assert inside >= 5
    assert some(g.ellipse(0.1)).area < shape.area


def test_ellipse_degenerate_and_small() -> None:
    assert isinstance(at([(0, 0), (0, 100), (0, 300)]).ellipse(), LineString)
    assert some(at([(0, 0), (0, 0), (0, 0)]).ellipse()).is_empty
    assert some(at([(0, 0), (0, 0), (0, 0)]).ellipse_axes()).semi_major == 0
    two = at([(0, 0), (100, 0)])
    assert two.ellipse() is None and two.ellipse_axes() is None
    with pytest.raises(ValueError):
        two.ellipse(1.0)
    with pytest.raises(ValueError):
        at([(0, 0), (100, 0), (0, 50)]).ellipse_axes(0)


def test_share_radius() -> None:
    d = [0.0, 10.0, 20.0, 30.0, 4000.0]
    assert share_radius(d, 0.75) == 30.0  # 4 of 5
    assert share_radius(d, 0.6) == 20.0  # exactly 3 of 5, despite rounding
    assert share_radius(d, 1) == 4000.0
    assert share_radius(d, 0.01) == 0.0
    for bad in (0, -1, 1.01, True):
        with pytest.raises(ValueError):
            share_radius(d, bad)


def test_medoid_radius_ignores_an_outlier() -> None:
    g = at([(0, 0), (40, 0), (0, 60), (-30, -30), (20000, 0)])
    assert some(g.mbc_radius) > 9000
    # The outlier drags the centroid east, but not the medoid, which stays at
    # (0, 0); four of the five answers lie within 60 m of it. (The answer
    # nearest the centroid, (40, 0), would need hypot(70, 30).)
    radius = some(g.medoid_radius())
    assert radius == pytest.approx(60, rel=0.01)
    assert some(g.central) is not some(g.medoid)
    assert some(g.medoid_radius(1.0)) == pytest.approx(20000, rel=0.01)
    assert radius == sorted(g.medoid_distances)[3]


def test_medoid_circle(high_street: list[Candidate]) -> None:
    g = Geocode(high_street)
    circle = some(g.medoid_circle())
    radius = some(g.medoid_radius())
    assert g._to_local(circle).area == pytest.approx(math.pi * radius**2, rel=0.01)
    medoid = some(g.medoid)
    assert circle.contains(Point(medoid.point.longitude, medoid.point.latitude))
    assert some(g.medoid_circle(0.4)).area < circle.area


def test_medoid_circle_small_and_coincident() -> None:
    one = at([(0, 0)])
    assert one.medoid_radius() is None and one.medoid_circle() is None
    with pytest.raises(ValueError):
        one.medoid_radius(0)
    same = at([(0, 0), (0, 0)])
    assert same.medoid_radius() == 0
    assert some(same.medoid_circle()).is_empty
