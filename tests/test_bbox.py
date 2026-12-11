"""Bounding boxes: the per-provider mappings, Candidate.bbox, and their
union, intersection and coverage on collections.

The raw responses below are trimmed to the box field from responses recorded
from the live services in December 2026 through geopy 2.5 (Google's follows
its documentation): Nominatim, Photon and ArcGIS for "1 Queen Street,
Auckland" and "Petone, Lower Hutt", and the keyed providers for "Petone" and
others.
"""

from __future__ import annotations

from typing import Any

import pytest
from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint
from shapely.geometry import Point, box

from errorgeopy import BBox, Candidate, Geocode, bbox_of, register_bbox
from errorgeopy.bbox import as_bbox, registered_services

from .conftest import make_location, some

# (service, what it is, trimmed raw, expected box)
RAW: list[tuple[str, str, dict[str, Any], BBox | None]] = [
    (
        "Nominatim",
        "NZ address",
        {"boundingbox": ["-36.8435461", "-36.8432068", "174.7661731", "174.7668042"]},
        (174.7661731, -36.8435461, 174.7668042, -36.8432068),
    ),
    (
        "Photon",
        "NZ district",
        {
            "properties": {
                "extent": [174.8607295, -41.2177685, 174.9009705, -41.2389757]
            }
        },
        (174.8607295, -41.2389757, 174.9009705, -41.2177685),
    ),
    ("Photon", "reverse, no extent", {"properties": {"type": "house"}}, None),
    (
        "ArcGIS",
        "NZ address, map view",
        {
            "extent": {
                "xmin": 174.765421213172,
                "ymin": -36.844387357352,
                "xmax": 174.767421213172,
                "ymax": -36.842387357352,
            }
        },
        (174.765421213172, -36.844387357352, 174.767421213172, -36.842387357352),
    ),
    ("ArcGIS", "reverse, no extent", {"Match_addr": "x"}, None),
    (
        "GoogleV3",
        "bounds preferred",
        {
            "geometry": {
                "bounds": {
                    "northeast": {"lat": -41.21, "lng": 174.90},
                    "southwest": {"lat": -41.24, "lng": 174.86},
                },
                "viewport": {
                    "northeast": {"lat": -41.2, "lng": 174.91},
                    "southwest": {"lat": -41.25, "lng": 174.85},
                },
            }
        },
        (174.86, -41.24, 174.90, -41.21),
    ),
    (
        "GoogleV3",
        "viewport otherwise",
        {
            "geometry": {
                "viewport": {
                    "northeast": {"lat": -41.2, "lng": 174.91},
                    "southwest": {"lat": -41.25, "lng": 174.85},
                }
            }
        },
        (174.85, -41.25, 174.91, -41.2),
    ),
    (
        "GeocodeEarth",
        "NZ locality",
        {"bbox": [174.860724, -41.238882, 174.900981, -41.217767]},
        (174.860724, -41.238882, 174.900981, -41.217767),
    ),
    ("GeocodeEarth", "NZ address, no bbox", {"properties": {"layer": "address"}}, None),
    (
        "OpenCage",
        "NZ neighbourhood",
        {
            "bounds": {
                "northeast": {"lat": -41.2177685, "lng": 174.9009705},
                "southwest": {"lat": -41.2389757, "lng": 174.8607295},
            }
        },
        (174.8607295, -41.2389757, 174.9009705, -41.2177685),
    ),
    (
        "HereV7",
        "NZ locality",
        {
            "mapView": {
                "west": 174.86366,
                "south": -41.23547,
                "east": 174.89893,
                "north": -41.21777,
            }
        },
        (174.86366, -41.23547, 174.89893, -41.21777),
    ),
    (
        "MapBox",
        "NZ locality",
        {"bbox": [174.858607, -41.247832, 174.900981, -41.217777]},
        (174.858607, -41.247832, 174.900981, -41.217777),
    ),
    ("MapBox", "NZ address, no bbox", {"place_type": ["address"]}, None),
    ("Geocodio", "never a box", {"accuracy_type": "rooftop"}, None),
    (
        "BANFrance",
        "never a box",
        {"properties": {"type": "housenumber"}, "bbox": [2.29, 49.89, 2.30, 49.90]},
        None,
    ),
    ("DataBC", "never a box", {"matchPrecision": "CIVIC_NUMBER"}, None),
    ("Unregistered", "no mapping", {"bbox": [0, 0, 1, 1]}, None),
]


@pytest.mark.parametrize(
    ("service", "raw", "expected"),
    [pytest.param(s, r, e, id=f"{s}: {label}") for s, label, r, e in RAW],
)
def test_mappings(service: str, raw: dict[str, Any], expected: BBox | None) -> None:
    assert bbox_of(service, raw) == expected


def test_registered_services() -> None:
    assert {"Nominatim", "Photon", "ArcGIS", "GoogleV3", "GeocodeEarth"} <= set(
        registered_services()
    )
    assert "Geocodio" not in registered_services()


@pytest.mark.parametrize(
    "value",
    [
        None,
        "0,0,1,1",
        [0, 0, 1],
        [0, 0, 1, 1, 2],
        [1, 0, 0, 1],  # west > east: crosses the antimeridian, or backwards
        [0, 1, 1, 0],  # south > north
        [0, 0, 0, 1],  # no width
        [0, 0, 1, 0],  # no height
        [-181, 0, 1, 1],
        [0, -91, 1, 1],
        [0, 0, float("nan"), 1],
        [0, 0, float("inf"), 1],
        [0, 0, True, 1],
        [0, 0, "east", 1],
    ],
)
def test_invalid_boxes(value: Any) -> None:
    assert as_bbox(value) is None


def test_bad_raw_is_no_box() -> None:
    assert bbox_of("Nominatim", "not a mapping") is None
    assert bbox_of("Nominatim", {"boundingbox": "-36,-35,174,175"}) is None
    assert bbox_of("Photon", {"properties": {"extent": [1, 2, 3]}}) is None
    assert bbox_of("GoogleV3", {"geometry": {"bounds": {"northeast": 1}}}) is None


def test_register_bbox() -> None:
    register_bbox("Custom", lambda raw: raw.get("box"))
    try:
        assert bbox_of("Custom", {"box": [1, 2, 3, 4]}) == (1.0, 2.0, 3.0, 4.0)
        assert bbox_of("Custom", {"box": [3, 2, 1, 4]}) is None
    finally:
        from errorgeopy import bbox

        bbox._REGISTRY.pop("Custom")


def test_candidate_bbox_field() -> None:
    location = make_location("Petone", -41.2249675, 174.8790351)
    assert Candidate(location, "P").bbox is None
    c = Candidate(location, "P", bbox=(174, -42, 175, -41))
    assert c.bbox == (174.0, -42.0, 175.0, -41.0)
    assert all(isinstance(v, float) for v in some(c.bbox))
    for bad in [(175, -42, 174, -41), ("174", "-42", "175", "-41"), (0, 0, 1)]:
        with pytest.raises(TypeError):
            Candidate(location, "P", bbox=bad)  # type: ignore[arg-type]
    assert hash(c) != hash(Candidate(location, "P"))


def test_from_location_reads_bbox() -> None:
    raw = {"boundingbox": ["-41.2389757", "-41.2177685", "174.8607295", "174.9009705"]}
    location = GeopyLocation("Petone", GeopyPoint(-41.2249675, 174.8790351), raw)
    c = Candidate.from_location(location, "OSM", service="Nominatim")
    assert c.bbox == (174.8607295, -41.2389757, 174.9009705, -41.2177685)
    assert Candidate.from_location(location, "Nominatim").bbox == c.bbox


def candidate(provider: str, lat: float, lon: float, bbox: BBox | None) -> Candidate:
    return Candidate(make_location(provider, lat, lon), provider, bbox=bbox)


# "Petone" from each provider: the recorded boxes from RAW above (points are
# approximate), plus ArcGIS's recorded map view
# of its Petone answer and a provider with no box.
PETONE = [
    candidate("Nominatim", -41.2249675, 174.8790351, RAW[1][3]),
    candidate("GeocodeEarth", -41.2275, 174.88, RAW[7][3]),
    candidate("OpenCage", -41.2249675, 174.8790351, RAW[9][3]),
    candidate("HereV7", -41.22662, 174.88132, RAW[10][3]),
    candidate("MapBox", -41.2278, 174.8815, RAW[11][3]),
    candidate(
        "ArcGIS",
        -41.225461861,
        174.883388201,
        (174.866388201, -41.242461861, 174.900388201, -41.208461861),
    ),
    candidate("Geocodio", -41.2249, 174.879, None),
]


def test_bboxes_and_union() -> None:
    g = Geocode(PETONE)
    assert g.bboxes[-1] is None and sum(b is not None for b in g.bboxes) == 6
    union = some(g.bbox_union)
    assert union.bounds == pytest.approx(
        (174.858607, -41.247832, 174.900981, -41.208461861)
    )
    for c in PETONE:
        assert union.covers(Point(c.point.longitude, c.point.latitude))


def test_intersection_is_inside_every_box() -> None:
    g = Geocode(PETONE)
    inter = some(g.bbox_intersection)
    boxes = [box(*b) for b in g.bboxes if b is not None]
    assert not inter.is_empty
    assert all(b.covers(inter) for b in boxes)
    expected = boxes[0]
    for b in boxes[1:]:
        expected = expected.intersection(b)
    assert inter.symmetric_difference(expected).area == pytest.approx(0, abs=1e-12)


def test_coverage_shrinks_as_more_boxes_must_agree() -> None:
    g = Geocode(PETONE)
    areas = [some(g.bbox_coverage(k)).area for k in range(1, 7)]
    assert areas == sorted(areas, reverse=True)
    assert areas[0] == pytest.approx(some(g.bbox_union).area)
    assert areas[-1] == pytest.approx(some(g.bbox_intersection).area)
    assert some(g.bbox_coverage(7)).is_empty  # only six boxes


def test_coverage_counts_overlaps() -> None:
    # Three unit boxes in a row, each overlapping the next by half.
    g = Geocode(
        [
            candidate("A", 0.5, 0.5, (0, 0, 1, 1)),
            candidate("B", 0.5, 1.0, (0.5, 0, 1.5, 1)),
            candidate("C", 0.5, 1.5, (1, 0, 2, 1)),
        ]
    )
    assert some(g.bbox_coverage(1)).area == pytest.approx(2.0)
    two = some(g.bbox_coverage(2))
    assert two.area == pytest.approx(1.0)
    assert two.bounds == pytest.approx((0.5, 0, 1.5, 1))
    assert some(g.bbox_coverage(3)).area == pytest.approx(0, abs=1e-12)
    assert some(g.bbox_intersection).is_empty


def test_no_boxes_and_bad_arguments() -> None:
    g = Geocode([candidate("A", 0, 0, None), candidate("B", 1, 1, None)])
    assert g.bbox_union is None and g.bbox_intersection is None
    assert g.bbox_coverage(2) is None
    assert Geocode([]).bbox_union is None
    for bad in (0, -1, 1.5, True):
        with pytest.raises(ValueError):
            Geocode(PETONE).bbox_coverage(bad)  # type: ignore[arg-type]
