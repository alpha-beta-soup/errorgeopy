"""The precision mappings. Raw responses for Nominatim, Photon and ArcGIS
were recorded from the live services; Google's follow its documentation
closely enough to be representative; the rest follow the documentation
here, and are checked against recorded responses in test_recorded.py."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from errorgeopy import Candidate, Geocode, Precision, precision_of, register_precision
from errorgeopy import precision as precision_module
from errorgeopy.precision import registered_services

from .conftest import make_candidate, make_location

U, R, L, S, N, P = (
    Precision.UNKNOWN,
    Precision.REGION,
    Precision.LOCALITY,
    Precision.STREET,
    Precision.INTERPOLATED,
    Precision.POINT,
)


def test_scale_is_ordered():
    assert U < R < L < S < N < P
    assert Precision.STREET >= Precision.STREET
    assert str(Precision.STREET) == "street"
    assert max([L, P, U]) is P
    assert Precision(3) is S


def test_unknown_service_or_unreadable_raw():
    assert precision_of("NoSuchService", {"place_rank": 30}) is U
    assert precision_of("Nominatim", None) is U
    assert precision_of("Nominatim", "not a mapping") is U
    assert precision_of("Nominatim", {}) is U
    assert precision_of("Photon", {"properties": None}) is U
    assert precision_of("ArcGIS", {"attributes": "x"}) is U
    assert precision_of("GoogleV3", {"types": "route"}) is U


def test_register_precision():
    assert "Nominatim" in registered_services()
    assert "MyGeocoder" not in registered_services()
    register_precision("MyGeocoder", lambda raw: P if raw.get("exact") else L)
    try:
        assert precision_of("MyGeocoder", {"exact": True}) is P
        assert precision_of("MyGeocoder", {}) is L
        c = Candidate.from_location(
            make_location("a", 0, 0, {"exact": 1}), "MyGeocoder"
        )
        assert c.precision is P
    finally:
        del precision_module._REGISTRY["MyGeocoder"]
    assert precision_of("MyGeocoder", {"exact": True}) is U


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # recorded
        (
            {
                "class": "place",
                "type": "house",
                "addresstype": "place",
                "place_rank": 30,
            },
            P,
        ),
        ({"class": "highway", "type": "residential", "place_rank": 26}, S),
        (
            {"class": "place", "type": "city", "addresstype": "city", "place_rank": 16},
            L,
        ),
        # by rank
        ({"place_rank": "30"}, P),
        ({"place_rank": 29}, P),
        ({"place_rank": 28}, N),
        ({"place_rank": 27}, S),
        ({"place_rank": 25}, L),
        ({"place_rank": 20}, L),
        ({"place_rank": 14}, L),
        ({"place_rank": 13}, R),
        ({"place_rank": 4}, R),
        ({"place_rank": 0, "class": "highway"}, S),
        ({"place_rank": "x", "class": "place", "type": "suburb"}, L),
        # by class/type when there is no rank
        ({"class": "building", "type": "yes"}, P),
        ({"class": "amenity", "type": "cafe"}, P),
        ({"class": "shop", "type": "supermarket"}, P),
        ({"class": "highway", "type": "primary"}, S),
        ({"class": "place", "type": "suburb"}, L),
        ({"class": "place", "type": "postcode"}, L),
        ({"class": "boundary", "type": "administrative"}, R),
        ({"class": "place", "type": "state"}, R),
        ({"class": "place", "type": "somethingnew"}, L),
        ({"class": "natural", "type": "peak"}, U),
    ],
)
def test_nominatim(raw: dict[str, Any], expected: Precision) -> None:
    assert precision_of("Nominatim", raw) is expected
    assert precision_of("OpenMapQuest", raw) is expected
    assert precision_of("PickPoint", raw) is expected


@pytest.mark.parametrize(
    ("properties", "expected"),
    [
        # recorded
        ({"type": "house", "osm_key": "place", "osm_value": "house"}, P),
        ({"type": "street", "osm_key": "highway", "osm_value": "secondary"}, S),
        ({"type": "city", "osm_key": "place", "osm_value": "city"}, L),
        # documented
        ({"type": "locality"}, L),
        ({"type": "district"}, L),
        ({"type": "county"}, R),
        ({"type": "state"}, R),
        ({"type": "country"}, R),
        ({"type": "other", "osm_key": "amenity", "osm_value": "cafe"}, P),
        ({"type": "other", "osm_key": "highway", "osm_value": "bus_stop"}, S),
        ({"type": "other", "osm_key": "natural", "osm_value": "peak"}, U),
        ({}, U),
    ],
)
def test_photon(properties: dict[str, Any], expected: Precision) -> None:
    raw = {"type": "Feature", "geometry": {}, "properties": properties}
    assert precision_of("Photon", raw) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # recorded (forward, with out_fields)
        (
            {
                "score": 100,
                "attributes": {"Score": 100, "Addr_type": "PointAddress", "Type": ""},
            },
            P,
        ),
        (
            {
                "score": 100,
                "attributes": {"Score": 100, "Addr_type": "StreetName", "Type": ""},
            },
            S,
        ),
        (
            {
                "score": 100,
                "attributes": {"Score": 100, "Addr_type": "Locality", "Type": "City"},
            },
            L,
        ),
        # forward without out_fields: nothing to go on
        ({"score": 100, "attributes": {}}, U),
        ({"score": 100}, U),
        # reverse, as recorded: geopy flattens the response, so Addr_type is
        # at the top level
        (
            {
                "Match_addr": "2A Tory Street, Petone, Lower Hutt, Wellington, 5012",
                "Addr_type": "PointAddress",
                "Type": "",
                "City": "Lower Hutt",
                "X": 174.8828724,
                "Y": -41.2296258,
            },
            P,
        ),
        ({"Addr_type": "Locality", "Type": "County"}, R),
        # ... or under "address" in an unflattened response
        (
            {
                "address": {"Addr_type": "PointAddress", "Match_addr": "x"},
                "location": {},
            },
            P,
        ),
        ({"address": {"Addr_type": "StreetAddress"}}, N),
        # documented
        ({"attributes": {"Addr_type": "Subaddress"}}, P),
        ({"attributes": {"Addr_type": "POI"}}, P),
        ({"attributes": {"Addr_type": "Parcel"}}, P),
        ({"attributes": {"Addr_type": "StreetAddress"}}, N),
        ({"attributes": {"Addr_type": "DistanceMarker"}}, N),
        ({"attributes": {"Addr_type": "StreetInt"}}, S),
        ({"attributes": {"Addr_type": "Postal"}}, L),
        ({"attributes": {"Addr_type": "Neighborhood"}}, L),
        ({"attributes": {"Addr_type": "Locality", "Type": "Neighborhood"}}, L),
        ({"attributes": {"Addr_type": "Locality", "Type": "County"}}, R),
        ({"attributes": {"Addr_type": "Locality", "Type": "State or Province"}}, R),
        ({"attributes": {"Addr_type": "Locality", "Type": "Country"}}, R),
        ({"attributes": {"Addr_type": "Coordinate"}}, U),
    ],
)
def test_arcgis(raw: dict[str, Any], expected: Precision) -> None:
    assert precision_of("ArcGIS", raw) is expected


@pytest.mark.parametrize(
    ("location_type", "types", "expected"),
    [
        ("ROOFTOP", ["street_address"], P),
        ("ROOFTOP", ["locality"], P),
        ("RANGE_INTERPOLATED", ["street_address"], N),
        ("GEOMETRIC_CENTER", ["route"], S),
        ("GEOMETRIC_CENTER", ["intersection"], S),
        ("GEOMETRIC_CENTER", ["premise"], P),
        ("GEOMETRIC_CENTER", ["establishment", "point_of_interest"], P),
        ("GEOMETRIC_CENTER", ["park", "establishment"], P),
        ("GEOMETRIC_CENTER", ["locality", "political"], L),
        ("GEOMETRIC_CENTER", ["political"], U),
        ("APPROXIMATE", ["locality", "political"], L),
        ("APPROXIMATE", ["sublocality", "sublocality_level_1", "political"], L),
        ("APPROXIMATE", ["postal_code"], L),
        ("APPROXIMATE", ["administrative_area_level_1", "political"], R),
        ("APPROXIMATE", ["country", "political"], R),
        ("APPROXIMATE", ["political"], L),
        ("APPROXIMATE", None, L),
        (None, None, U),
    ],
)
def test_googlev3(
    location_type: str | None, types: list[str] | None, expected: Precision
) -> None:
    raw: dict[str, Any] = {"geometry": {"location_type": location_type}}
    if types is not None:
        raw["types"] = types
    assert precision_of("GoogleV3", raw) is expected


@pytest.mark.parametrize(
    ("properties", "expected"),
    [
        ({"layer": "venue"}, P),
        ({"layer": "address", "match_type": "exact"}, P),
        ({"layer": "address", "match_type": "interpolated"}, N),
        ({"layer": "street"}, S),
        ({"layer": "neighbourhood"}, L),
        ({"layer": "locality"}, L),
        ({"layer": "postalcode"}, L),
        ({"layer": "county"}, R),
        ({"layer": "region"}, R),
        ({"layer": "country"}, R),
        ({"layer": "something"}, U),
    ],
)
def test_pelias(properties: dict[str, Any], expected: Precision) -> None:
    raw = {"type": "Feature", "properties": properties}
    assert precision_of("Pelias", raw) is expected
    assert precision_of("GeocodeEarth", raw) is expected


@pytest.mark.parametrize(
    ("components", "expected"),
    [
        ({"_type": "building", "_category": "building"}, P),
        ({"_type": "road", "_category": "road"}, S),
        ({"_type": "neighbourhood", "_category": "place"}, L),
        ({"_type": "city", "_category": "place"}, L),
        ({"_type": "postcode", "_category": "postcode"}, L),
        ({"_type": "state", "_category": "place"}, R),
        ({"_type": "country", "_category": "place"}, R),
        ({"_type": "cafe", "_category": "commerce"}, P),
        ({"_type": "peak", "_category": "place"}, U),
        ({}, U),
    ],
)
def test_opencage(components: dict[str, Any], expected: Precision) -> None:
    assert precision_of("OpenCage", {"components": components}) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"resultType": "place"}, P),
        ({"resultType": "houseNumber", "houseNumberType": "PA"}, P),
        ({"resultType": "houseNumber", "houseNumberType": "interpolated"}, N),
        ({"resultType": "street"}, S),
        ({"resultType": "intersection"}, S),
        ({"resultType": "addressBlock"}, L),
        ({"resultType": "locality", "localityType": "city"}, L),
        ({"resultType": "postalCodePoint"}, L),
        ({"resultType": "administrativeArea"}, R),
        ({"resultType": "other"}, U),
    ],
)
def test_here(raw: dict[str, Any], expected: Precision) -> None:
    assert precision_of("HereV7", raw) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"place_type": ["poi"]}, P),
        ({"place_type": ["address"]}, P),
        ({"place_type": ["address"], "properties": {"accuracy": "rooftop"}}, P),
        ({"place_type": ["address"], "properties": {"accuracy": "interpolated"}}, N),
        ({"place_type": ["address"], "properties": {"accuracy": "street"}}, S),
        ({"place_type": ["neighborhood"]}, L),
        ({"place_type": ["place"]}, L),
        ({"place_type": ["postcode"]}, L),
        ({"place_type": ["region"]}, R),
        ({"place_type": ["country"]}, R),
        ({"place_type": []}, U),
        ({}, U),
    ],
)
def test_mapbox(raw: dict[str, Any], expected: Precision) -> None:
    assert precision_of("MapBox", raw) is expected


@pytest.mark.parametrize(
    ("accuracy_type", "expected"),
    [
        ("rooftop", P),
        ("point", P),
        ("range_interpolation", N),
        ("nearest_rooftop_match", N),
        ("intersection", S),
        ("street_center", S),
        ("place", L),
        ("county", R),
        ("state", R),
        ("nonsense", U),
        (None, U),
    ],
)
def test_geocodio(accuracy_type: str | None, expected: Precision) -> None:
    assert precision_of("Geocodio", {"accuracy_type": accuracy_type}) is expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("housenumber", P),
        ("street", S),
        ("locality", L),
        ("municipality", L),
        ("nonsense", U),
        (None, U),
    ],
)
def test_banfrance(kind: str | None, expected: Precision) -> None:
    assert precision_of("BANFrance", {"properties": {"type": kind}}) is expected
    assert precision_of("BANFrance", {"type": "housenumber"}) is U


@pytest.mark.parametrize(
    ("match_precision", "accuracy", "expected"),
    [
        ("OCCUPANT", "high", P),
        ("SITE", "medium", P),
        ("UNIT", "high", P),
        ("CIVIC_NUMBER", "high", P),
        ("CIVIC_NUMBER", None, P),
        ("CIVIC_NUMBER", "low", N),
        ("BLOCK", "low", N),
        ("INTERSECTION", "coarse", S),
        ("STREET", "coarse", S),
        ("LOCALITY", "coarse", L),
        ("PROVINCE", "coarse", R),
        ("nonsense", "high", U),
        (None, None, U),
    ],
)
def test_databc(
    match_precision: str | None, accuracy: str | None, expected: Precision
) -> None:
    raw = {
        "matchPrecision": match_precision,
        "locationPositionalAccuracy": accuracy,
    }
    assert precision_of("DataBC", raw) is expected


# --------------------------------------------------------------------------- #
# Precision on candidates and collections
# --------------------------------------------------------------------------- #


def test_candidate_precision_field_and_geojson():
    c = make_candidate("a", -41.0, 174.0)
    assert c.precision is U
    c = replace(c, precision=Precision.STREET)
    assert c.precision is S
    assert c.properties["precision"] == "street"
    assert c.feature()["properties"]["precision"] == "street"
    assert c != replace(c, precision=P)
    assert hash(c) != hash(replace(c, precision=P))


def test_from_location_uses_service_name():
    loc = make_location("a", 0, 0, {"place_rank": 26})
    assert Candidate.from_location(loc, "Nominatim").precision is S
    assert Candidate.from_location(loc, "osm", service="Nominatim").precision is S
    assert Candidate.from_location(loc, "osm").precision is U
    assert Candidate.from_location(loc, "Nominatim", rank=2).rank == 2


def test_at_least_and_precisions(high_street):
    levels = [P, N, S, L, R, U, P]
    candidates = [
        replace(c, precision=p) for c, p in zip(high_street, levels, strict=True)
    ]
    g = Geocode(candidates)
    assert g.precisions == levels
    assert len(g.at_least(Precision.UNKNOWN)) == 7, "unknown admits everything"
    assert len(g.at_least(Precision.REGION)) == 6, "... and is otherwise excluded"
    assert len(g.at_least(Precision.STREET)) == 4
    assert [c.precision for c in g.at_least(Precision.POINT)] == [P, P]
    assert isinstance(g.at_least(Precision.STREET), Geocode)
    assert g.at_least(Precision.STREET).first_choices().providers == [
        "Nominatim",
        "GoogleV3",
    ]
    assert some_radius(g.at_least(S)) < some_radius(g)


def some_radius(g: Geocode) -> float:
    radius = g.mbc_radius
    assert radius is not None
    return radius


def test_cluster_precision(high_street):
    levels = [S, L, U, P, N, L, R]
    g = Geocode(
        replace(c, precision=p) for c, p in zip(high_street, levels, strict=True)
    )
    clusters = g.clusters(epsilon=2000)
    for cluster in clusters:
        assert cluster.precision == max(cluster.members.precisions)
    # Taita and Manor Park form a cluster: street and point, so point.
    taita = next(
        c for c in clusters if "High Street, Taita, Lower Hutt" in c.members.addresses
    )
    assert taita.precision is P
    feature = clusters.features()[0]
    assert feature["properties"]["precision"] == "street"
    assert "cluster" in feature["properties"]


def petone() -> Geocode:
    """Photon ranks Petone railway station above the suburb; Nominatim
    answers with the suburb; ArcGIS with a street."""
    rows = [
        ("Photon", 0, P, "Petone railway station"),
        ("Photon", 1, L, "Petone (suburb)"),
        ("Photon", 2, P, "Petone ticket office"),
        ("Nominatim", 0, L, "Petone (suburb)"),
        ("ArcGIS", 0, S, "Petone Esplanade"),
        ("ArcGIS", 1, U, "somewhere"),
    ]
    return Geocode(
        [
            replace(make_candidate(name, -41.22, 174.87, provider, rank), precision=p)
            for provider, rank, p, name in rows
        ]
    )


def test_first_choices_by_precision():
    g = petone()
    assert g.first_choices().addresses == [
        "Petone railway station",
        "Petone (suburb)",
        "Petone Esplanade",
    ]
    suburbs = g.first_choices(Precision.LOCALITY)
    assert suburbs.providers == ["Photon", "Nominatim"], "ArcGIS has no locality"
    assert suburbs.addresses == ["Petone (suburb)", "Petone (suburb)"]
    assert [c.rank for c in suburbs] == [1, 0]
    assert g.first_choices(Precision.POINT).addresses == ["Petone railway station"]
    assert len(g.first_choices(Precision.REGION)) == 0
    assert isinstance(suburbs, Geocode)


def test_first_choices_after_a_filter_takes_the_best_survivor():
    # Photon's top answer is a point; filtering it out leaves the suburb as
    # Photon's first choice rather than dropping Photon.
    g = petone().at_most(Precision.LOCALITY).first_choices()
    assert g.providers == ["Photon", "Nominatim"]
    assert [c.rank for c in g] == [1, 0]


def test_at_most():
    g = petone()
    assert len(g.at_most(Precision.POINT)) == 5, "everything but unknown"
    assert g.at_most(Precision.STREET).addresses == [
        "Petone (suburb)",
        "Petone (suburb)",
        "Petone Esplanade",
    ]
    assert len(g.at_most(Precision.UNKNOWN)) == 0
    assert isinstance(g.at_most(Precision.STREET), Geocode)


def test_exactly():
    g = petone()
    assert g.exactly(Precision.LOCALITY).addresses == [
        "Petone (suburb)",
        "Petone (suburb)",
    ]
    assert isinstance(g.exactly(Precision.STREET), Geocode)
    for p in Precision:
        assert g.exactly(p).first_choices().candidates == g.first_choices(p).candidates
