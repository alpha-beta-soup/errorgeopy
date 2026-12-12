import json

import pytest
from geopy.point import Point as GeopyPoint
from shapely.geometry import Point

from errorgeopy import (
    Candidate,
    CandidateCollection,
    Geocode,
    Precision,
    ReverseGeocode,
)

from .conftest import make_candidate, make_location


def test_candidate_fields_and_views():
    loc = make_location("a", -41.0, 174.0)
    c = Candidate(loc, "Nominatim", 2)
    assert c.location is loc
    assert c.provider == "Nominatim"
    assert c.rank == 2
    assert c.address == "a"
    assert isinstance(c.point, GeopyPoint)
    assert c.raw == {"address": "a"}
    assert c.geometry.equals(Point(174.0, -41.0, 0))
    assert str(c) == "a"
    assert Candidate(loc, "X").rank == 0


def test_candidate_is_frozen_and_validated():
    loc = make_location("a", -41.0, 174.0)
    with pytest.raises(AttributeError):
        Candidate(loc, "X").provider = "Y"  # type: ignore[misc]
    with pytest.raises(TypeError):
        Candidate("a", "X")
    with pytest.raises(TypeError):
        Candidate(loc, "")
    with pytest.raises(TypeError):
        Candidate(loc, None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Candidate(loc, "X", -1)
    with pytest.raises(TypeError):
        Candidate(loc, "X", 0, "street")  # type: ignore[arg-type]


def test_candidate_equality_and_hash():
    a = make_candidate("a", -41.0, 174.0, "X")
    b = make_candidate("a", -41.0, 174.0, "X")
    assert a == b and hash(a) == hash(b)
    assert a != make_candidate("a", -41.0, 174.0, "Y")
    assert a != make_candidate("a", -41.0, 174.0, "X", rank=1)
    assert len({a, b}) == 1


def test_candidate_geojson():
    c = make_candidate("a", -41.0, 174.0, "X", 1)
    feature = c.__geo_interface__
    assert feature["type"] == "Feature"
    assert feature["geometry"]["type"] == "Point"
    assert feature["geometry"]["coordinates"] == (174.0, -41.0, 0.0)
    assert feature["properties"] == {
        "provider": "X",
        "rank": 1,
        "address": "a",
        "precision": "unknown",
        "confidence": None,
    }
    assert c.feature(cluster=3)["properties"]["cluster"] == 3
    json.dumps(feature)


def test_collection_members(high_street):
    coll = CandidateCollection(high_street)
    assert len(coll) == 7
    assert bool(coll)
    assert coll.candidates == high_street
    assert list(coll) == high_street
    assert coll[0] is high_street[0]
    assert coll.locations == [c.location for c in high_street]
    assert coll.addresses[0] == "High Street, Taita, Lower Hutt"
    assert all(isinstance(p, GeopyPoint) for p in coll.points)
    assert str(coll).splitlines() == coll.addresses
    assert repr(coll).startswith("CandidateCollection([")
    assert not CandidateCollection()


def test_collection_query(high_street):
    assert CandidateCollection(high_street).query is None
    coll = Geocode(high_street, query="High Street")
    assert coll.query == "High Street"
    assert coll.by_provider("ArcGIS").query == "High Street"
    assert coll.first_choices().query == "High Street"
    assert coll.at_least(Precision.UNKNOWN).query == "High Street"
    assert ReverseGeocode(high_street, query=(1, 2)).dedupe().query == (1, 2)
    assert "query='High Street'" in repr(coll)
    assert "query" not in repr(Geocode(high_street))
    assert coll == Geocode(high_street), "equality is about the candidates"
    assert all(f["properties"]["query"] == "High Street" for f in coll.features())
    assert "query" not in Geocode(high_street).features()[0]["properties"]
    assert (
        ReverseGeocode(high_street, query=(1, 2)).features()[0]["properties"]["query"]
        == "(1, 2)"
    )


def test_collection_accepts_none_single_or_iterable(high_street):
    assert len(CandidateCollection()) == 0
    assert len(CandidateCollection(None)) == 0
    assert len(CandidateCollection(high_street[0])) == 1
    assert len(CandidateCollection(tuple(high_street))) == 7
    assert len(CandidateCollection(c for c in high_street)) == 7


def test_collection_rejects_non_candidates(high_street):
    with pytest.raises(TypeError, match="Candidate"):
        CandidateCollection(["not a candidate"])  # type: ignore[list-item]
    with pytest.raises(TypeError, match="wrap geopy locations"):
        CandidateCollection([high_street[0].location])
    with pytest.raises(TypeError):
        CandidateCollection(high_street[0].location)


def test_collection_equality(high_street):
    assert Geocode(high_street) == Geocode(list(high_street))
    assert Geocode(high_street[:3]) != Geocode(high_street[:4])
    assert Geocode(high_street) != ReverseGeocode(high_street), "type matters"
    assert Geocode(high_street) != "something else"


def test_providers(high_street):
    coll = Geocode(high_street)
    assert coll.providers == ["Nominatim", "ArcGIS", "Photon", "GoogleV3"]
    assert [c.provider for c in coll] == ["Nominatim"] * 4 + [
        "ArcGIS",
        "Photon",
        "GoogleV3",
    ]
    assert Geocode().providers == []


def test_by_provider_and_first_choices(high_street):
    coll = Geocode(high_street)
    nominatim = coll.by_provider("Nominatim")
    assert isinstance(nominatim, Geocode)
    assert len(nominatim) == 4
    assert [c.rank for c in nominatim] == [0, 1, 2, 3]
    assert len(coll.by_provider("ArcGIS")) == 1
    assert len(coll.by_provider("Nobody")) == 0
    first = coll.first_choices()
    assert isinstance(first, Geocode)
    assert len(first) == 4
    assert first.providers == coll.providers
    assert all(c.rank == 0 for c in first)
    assert isinstance(ReverseGeocode(high_street).first_choices(), ReverseGeocode)


def test_collection_geojson(high_street):
    coll = Geocode(high_street)
    fc = coll.__geo_interface__
    assert fc["type"] == "FeatureCollection"
    assert len(fc["features"]) == 7
    assert fc["features"] == coll.features()
    assert [f["properties"]["provider"] for f in fc["features"]] == [
        c.provider for c in high_street
    ]
    text = coll.to_geojson(indent=1)
    assert json.loads(text) == json.loads(json.dumps(fc))
    assert json.loads(Geocode().to_geojson()) == {
        "type": "FeatureCollection",
        "features": [],
    }


def test_candidates_is_a_copy() -> None:
    from errorgeopy import Geocode

    from .conftest import make_candidate

    g = Geocode([make_candidate("a", 0, 0, "A"), make_candidate("b", 0, 0.01, "B")])
    radius = g.mbc_radius
    g.candidates.append(make_candidate("c", 1, 1, "C"))
    assert len(g) == 2 and len(g.medoid_distances) == 2 and g.mbc_radius == radius


def test_components_dict_is_copied() -> None:
    from .conftest import make_location

    given: dict[str, str | None] = {"street": "Tory Street"}
    c = Candidate(make_location("a", 0, 0), "A", components=given)
    assert given == {"street": "Tory Street"}
    assert c.components["street"] == "Tory Street" and c.components["city"] is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (3, 3.0),
        ("0.5", 0.5),
        (True, None),
        ("x", None),
        (float("nan"), None),
        ("inf", None),
        (None, None),
    ],
)
def test_finite_number(value: object, expected: float | None) -> None:
    from errorgeopy import _utils

    assert _utils.finite_number(value) == expected


def test_nested() -> None:
    from errorgeopy import _utils

    raw = {"a": {"b": {"c": 1}}, "s": "text"}
    assert _utils.nested(raw, "a", "b", "c") == 1
    assert _utils.nested(raw, "a", "x", "c") is None
    assert _utils.nested(raw, "s", "c") is None
    assert _utils.nested(raw) is raw


# --------------------------------------------------------------------------- #
# Which providers were asked, and how each responded
# --------------------------------------------------------------------------- #


def _silent_providers() -> Geocode:
    """A answered twice (one a street, one a locality), B once, C found no
    match and D failed."""
    from dataclasses import replace

    a0 = replace(make_candidate("a", -41.2, 174.9, "A", 0), precision=Precision.STREET)
    a1 = replace(
        make_candidate("a1", -41.3, 174.9, "A", 1), precision=Precision.LOCALITY
    )
    b0 = replace(
        make_candidate("b", -41.2001, 174.9, "B", 0), precision=Precision.LOCALITY
    )
    return Geocode([a0, a1, b0], query="q", asked=["A", "B", "C", "D"], failed=["D"])


def test_responses_unknown_by_default(high_street):
    for coll in (Geocode(high_street), ReverseGeocode(high_street), Geocode()):
        assert coll.asked is None
        assert coll.answered is None
        assert coll.no_match is None
        assert coll.failed is None
        assert coll.response_rate is None
        assert coll.first_choices().asked is None
        assert "asked" not in coll.__geo_interface__


def test_responses_recorded():
    g = _silent_providers()
    assert g.asked == ["A", "B", "C", "D"]
    assert g.answered == ["A", "B"]
    assert g.no_match == ["C"], "inferred: asked, no candidate, not failed"
    assert g.failed == ["D"]
    assert g.response_rate == 0.5
    assert g.providers == ["A", "B"]
    asked = g.asked
    assert asked is not None
    asked.append("E")
    assert g.asked == ["A", "B", "C", "D"], "a copy"
    # given out of order, kept in the order asked
    again = Geocode(asked=["A", "B", "C"], no_match=["C", "A"], failed=["B"])
    assert again.no_match == ["A", "C"] and again.answered == []
    assert again.response_rate == 0.0
    assert Geocode(asked=[]).response_rate is None


def test_views_keep_the_providers_asked():
    g = _silent_providers()
    views = [
        g.by_provider("B"),
        g.first_choices(),
        g.first_choices(Precision.LOCALITY),
        g.at_least(Precision.STREET),
        g.at_most(Precision.LOCALITY),
        g.exactly(Precision.POINT),
        g.confident(0.9),
        g.clusters().noise,
        *(cluster.members for cluster in g.clusters()),
        *(cluster.members for cluster in g.clusters("hierarchical", distance=1)),
    ]
    for view in views:
        assert view.query == "q"
        assert view.asked == ["A", "B", "C", "D"]
        assert view.answered == ["A", "B"]
        assert view.no_match == ["C"]
        assert view.failed == ["D"]
        assert view.response_rate == 0.5
    # B's only answer is filtered out: B is missing from the view's
    # providers but answered the query; it is not "no match".
    street = g.at_least(Precision.STREET)
    assert street.providers == ["A"]
    assert "B" not in (street.no_match or [])
    assert ReverseGeocode(list(g), asked=["A", "B", "C"]).dedupe().no_match == ["C"]


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"no_match": ["C"]}, ValueError),
        ({"failed": ["C"]}, ValueError),
        ({"asked": ["A"]}, ValueError),  # candidates from B, not asked
        ({"asked": ["A", "B"], "no_match": ["B"]}, ValueError),
        ({"asked": ["A", "B"], "failed": ["A"]}, ValueError),
        ({"asked": ["A", "B", "C"], "no_match": ["C"], "failed": ["C"]}, ValueError),
        ({"asked": ["A", "B"], "no_match": ["Z"]}, ValueError),
        ({"asked": ["A", "B", "A"]}, ValueError),
        ({"asked": "AB"}, TypeError),
        ({"asked": ["A", "B", ""]}, TypeError),
    ],
)
def test_responses_are_checked(kwargs, error):
    candidates = [make_candidate("a", 0, 0, "A"), make_candidate("b", 0, 0, "B")]
    with pytest.raises(error):
        Geocode(candidates, **kwargs)


def test_responses_in_geojson():
    g = _silent_providers()
    members = {
        "asked": ["A", "B", "C", "D"],
        "answered": ["A", "B"],
        "no_match": ["C"],
        "failed": ["D"],
    }
    fc = g.at_least(Precision.STREET).__geo_interface__
    assert {k: fc[k] for k in members} == members
    assert len(fc["features"]) == 1
    clustered = json.loads(g.clusters().to_geojson())
    assert {k: clustered[k] for k in members} == members


def test_repr_and_equality_with_responses() -> None:
    c = [make_candidate("Petone", -41.22, 174.87, "A")]
    full = Geocode(c, query="Petone", asked=["A", "B", "C"], failed=["C"])
    assert repr(full).endswith(
        ", query='Petone', asked=['A', 'B', 'C'], no_match=['B'], failed=['C'])"
    )
    assert repr(full.first_choices()).endswith("no_match=['B'], failed=['C'])")
    bare = Geocode(c)
    assert "asked" not in repr(bare) and "failed" not in repr(bare)
    # Equality is about the candidates only, as the class docstring says.
    assert full == bare and full.response_rate != bare.response_rate
