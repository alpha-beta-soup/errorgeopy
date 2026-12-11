"""Shapes across the 180° meridian: returned in WGS84 split there, as GeoJSON
(RFC 7946, section 3.1.9) asks, and drawn joined up by explore()."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from typing import Optional

import numpy as np
import pytest
import shapely
from shapely.geometry import (
    LineString,
    MultiLineString,
    MultiPoint,
    MultiPolygon,
    Point,
    Polygon,
    box,
    mapping,
    shape,
)
from shapely.geometry.base import BaseGeometry

from errorgeopy import Geocode, _geometry, _utils
from errorgeopy.candidate import Candidate

from .conftest import make_candidate

FIJI = [(-16.5, 179.99), (-16.5, -179.99), (-16.51, 179.995)]
"""Three answers either side of the 180° meridian, at most 2 km apart."""

FIJI_SPREAD = [
    (-16.4, 179.8),
    (-16.7, -179.7),
    (-16.2, 179.95),
    (-16.9, -179.9),
    (-16.5, 179.7),
    (-16.6, -179.95),
]
"""Six answers up to 60 km apart, either side of the 180° meridian."""


def _geocode(points: list[tuple[float, float]]) -> Geocode:
    return Geocode(
        [make_candidate(str(i), la, lo, str(i)) for i, (la, lo) in enumerate(points)]
    )


def _some(geom: BaseGeometry | None) -> BaseGeometry:
    assert geom is not None
    return geom


def _longitudes(geom: BaseGeometry) -> list[float]:
    return [float(x) for x in shapely.get_coordinates(geom)[:, 0]]


# The shapes, each with how to build it in the local projection, unsplit.
Shape = Callable[[Geocode], Optional[BaseGeometry]]
Local = Callable[[Geocode], BaseGeometry]

SHAPES: list[tuple[str, Shape, Local]] = [
    (
        "mbc",
        lambda g: g.mbc,
        lambda g: shapely.minimum_bounding_circle(MultiPoint(g._projected_points())),
    ),
    (
        "convex_hull",
        lambda g: g.convex_hull,
        lambda g: MultiPoint(g._projected_points()).convex_hull,
    ),
    (
        "ellipse",
        lambda g: g.ellipse(),
        lambda g: _geometry.ellipse_geometry(g._projected_xy(), 0.95),
    ),
    (
        "medoid_circle",
        lambda g: g.medoid_circle(),
        lambda g: g._projected_points()[g._medoid_index()].buffer(
            _some_radius(g), quad_segs=32
        ),
    ),
]


def _some_radius(g: Geocode) -> float:
    radius = g.medoid_radius()
    assert radius is not None
    return radius


@pytest.mark.parametrize("points", [FIJI, FIJI_SPREAD], ids=["fiji", "spread"])
@pytest.mark.parametrize(("name", "make", "local"), SHAPES, ids=[s[0] for s in SHAPES])
def test_shapes_across_the_antimeridian_are_split(
    points: list[tuple[float, float]], name: str, make: Shape, local: Local
) -> None:
    g = _geocode(points)
    geom = _some(make(g))
    assert geom.is_valid
    assert isinstance(geom, MultiPolygon)
    assert all(-180 <= lon <= 180 for lon in _longitudes(geom))
    east = [p for p in geom.geoms if p.bounds[0] > 0]
    west = [p for p in geom.geoms if p.bounds[2] < 0]
    assert east and west and len(east) + len(west) == len(geom.geoms)
    # The parts meet at the meridian: east ends at 180, west starts at -180.
    assert max(p.bounds[2] for p in east) == 180
    assert min(p.bounds[0] for p in west) == -180
    # Taken back into metres, the parts cover the shape as it was built.
    # The cut falls on the edge as drawn in longitude and latitude, not on
    # the straight line in metres, which differ a little over the long edges
    # of a hull; the circles' edges are short.
    area = sum(g._to_local(p).area for p in geom.geoms)
    rel = 1e-3 if name == "convex_hull" else 1e-6
    assert area == pytest.approx(local(g).area, rel=rel)


def test_concave_hull_across_the_antimeridian() -> None:
    g = _geocode(FIJI_SPREAD)
    hull = _some(g.concave_hull())
    assert hull.is_valid and isinstance(hull, MultiPolygon)
    assert all(-180 <= lon <= 180 for lon in _longitudes(hull))
    local = shapely.concave_hull(MultiPoint(g._projected_points()), ratio=0.3)
    area = sum(g._to_local(p).area for p in hull.geoms)
    assert area == pytest.approx(local.area, rel=1e-3)


@pytest.mark.parametrize("latitude", [0, -16.5])
def test_collinear_answers_across_the_antimeridian_make_a_multilinestring(
    latitude: float,
) -> None:
    # On the equator the answers are collinear in metres too; along another
    # parallel the hull is a sliver with no area in longitude and latitude.
    g = _geocode([(latitude, 179.99), (latitude, -179.99), (latitude, 179.995)])
    for geom in (g.convex_hull, g.ellipse()):
        geom = _some(geom)
        assert not geom.is_empty and geom.is_valid
        assert all(-180 <= lon <= 180 for lon in _longitudes(geom))
        assert {round(lon) for lon in _longitudes(geom)} == {180, -180}
    assert isinstance(g.convex_hull, MultiLineString)


def test_points_across_the_antimeridian_stay_in_range() -> None:
    g = _geocode(FIJI)
    centroid = _some(g.centroid)
    assert isinstance(centroid, Point)
    assert -180 <= centroid.x <= 180
    assert centroid.x == pytest.approx(179.998, abs=1e-3)
    multipoint = _some(g.multipoint)
    assert sorted(_longitudes(multipoint)) == sorted(lon for _, lon in FIJI)


def test_geojson_across_the_antimeridian() -> None:
    g = _geocode(FIJI_SPREAD)
    for geom in (g.mbc, g.convex_hull, g.ellipse(), g.medoid_circle()):
        text = json.dumps(mapping(_some(geom)))
        data = json.loads(text)
        assert data["type"] == "MultiPolygon"
        back = shape(data)
        assert back.is_valid
        assert all(-180 <= lon <= 180 for lon in _longitudes(back))
    features = json.loads(g.to_geojson())["features"]
    assert all(-180 <= f["geometry"]["coordinates"][0] <= 180 for f in features)


def test_continental_shapes_across_the_antimeridian_are_valid(
    high_street: list[Candidate],
) -> None:
    # One answer in Texas: the hull spans the Pacific, and turned into
    # longitude and latitude it would cross itself; it is repaired and split.
    texas = make_candidate("High Point Dr, Round Rock, TX", 30.49, -97.62, "Geocodio")
    g = Geocode([*high_street, texas])
    hull = _some(g.convex_hull)
    assert hull.is_valid and isinstance(hull, MultiPolygon)
    assert all(-180 <= lon <= 180 for lon in _longitudes(hull))


def test_shapes_that_do_not_cross_are_unchanged(high_street: list[Candidate]) -> None:
    g = Geocode(high_street)
    inverse = g._projection()[1]
    xy = MultiPoint(g._projected_points())
    radius = _some_radius(g)
    local = {
        "mbc": Polygon(shapely.minimum_bounding_circle(xy)),
        "convex_hull": xy.convex_hull,
        "concave_hull": shapely.concave_hull(xy, ratio=0.3),
        "ellipse": _geometry.ellipse_geometry(g._projected_xy(), 0.95),
        "medoid_circle": g._projected_points()[g._medoid_index()].buffer(
            radius, quad_segs=32
        ),
        "centroid": xy.centroid,
    }
    returned = {
        "mbc": g.mbc,
        "convex_hull": g.convex_hull,
        "concave_hull": g.concave_hull(),
        "ellipse": g.ellipse(),
        "medoid_circle": g.medoid_circle(),
        "centroid": g.centroid,
    }
    for name, geom in local.items():
        expected = _utils.project(geom, inverse)
        assert _some(returned[name]).wkb == expected.wkb, name
        assert _utils.antimeridian_safe(expected, g._centre_longitude()) is expected


# --------------------------------------------------------------------------- #
# The helpers
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("lon", "centre", "expected"),
    [
        (-179.99, 180, 180.01),
        (179.99, -180, -180.01),
        (179.99, 179.9, 179.99),
        (10, 0, 10),
        (-170, 175, 190),
    ],
)
def test_unwrap_longitude(lon: float, centre: float, expected: float) -> None:
    assert _utils.unwrap_longitude(lon, centre) == pytest.approx(expected)


def test_split_and_rejoin_a_box() -> None:
    crossing = box(179, -1, 181, 1)
    split = _utils.split_antimeridian(crossing)
    assert isinstance(split, MultiPolygon)
    assert sorted(p.bounds for p in split.geoms) == [
        (-180, -1, -179, 1),
        (179, -1, 180, 1),
    ]
    joined = _utils.rejoin_antimeridian(split, 180)
    assert joined.equals(crossing)
    line = _utils.split_antimeridian(LineString([(179, 0), (181, 0)]))
    assert isinstance(line, MultiLineString) and len(line.geoms) == 2
    assert _utils.rejoin_antimeridian(line, 180).equals(
        LineString([(179, 0), (181, 0)])
    )
    point = _utils.split_antimeridian(Point(180.5, 0))
    assert isinstance(point, Point) and point.x == pytest.approx(-179.5)
    inside = box(0, 0, 1, 1)
    assert _utils.split_antimeridian(inside) is inside
    assert _utils.rejoin_antimeridian(inside, 0.5) is inside
    assert _utils.split_antimeridian(Polygon()).is_empty


def test_unwrap_longitudes_moves_only_far_vertices() -> None:
    geom = LineString([(179.9, 0), (-179.9, 0)])
    unwrapped = _utils.unwrap_longitudes(geom, 180)
    assert np.allclose(shapely.get_coordinates(unwrapped)[:, 0], [179.9, 180.1])
    assert _utils.unwrap_longitudes(geom, 0) is geom
    assert math.isclose(_utils.mean_longitude([179.9, -179.9]) % 360, 180)
