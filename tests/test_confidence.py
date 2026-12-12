"""Match confidence mappings, per provider, against a recorded ArcGIS
response and documented response shapes for the rest."""

from __future__ import annotations

import math
from typing import Any

import pytest

from errorgeopy import Candidate, Geocode, confidence_of, register_confidence
from errorgeopy.confidence import registered_services

from .conftest import make_candidate, make_location

ARCGIS_FORWARD = {
    "address": "10 Aurora Street, Petone, Lower Hutt, Wellington, 5012",
    "location": {"x": 174.884985, "y": -41.229604},
    "score": 97.52,
    "attributes": {"Score": 97.52, "Addr_type": "PointAddress"},
}
ARCGIS_REVERSE = {"Match_addr": "2A Tory Street", "Addr_type": "PointAddress"}


@pytest.mark.parametrize(
    ("service", "raw", "expected"),
    [
        ("ArcGIS", ARCGIS_FORWARD, 0.9752),
        ("ArcGIS", {"attributes": {"Score": 100}}, 1.0),
        ("ArcGIS", ARCGIS_REVERSE, None),
        ("Pelias", {"properties": {"confidence": 0.8}}, 0.8),
        ("GeocodeEarth", {"properties": {"confidence": 1}}, 1.0),
        ("Pelias", {"properties": {}}, None),
        ("HereV7", {"scoring": {"queryScore": 0.93}}, 0.93),
        ("MapBox", {"relevance": 0.75}, 0.75),
        ("Geocodio", {"accuracy": "0.9"}, 0.9),
        ("OpenCage", {"confidence": 9}, 0.9),
        ("OpenCage", {"confidence": 0}, None),
        ("BANFrance", {"properties": {"score": 0.96}}, 0.96),
        ("BANFrance", {"properties": {}}, None),
        ("DataBC", {"score": 100, "precisionPoints": 100}, 1.0),
        ("DataBC", {"score": 68, "precisionPoints": 68}, 1.0),
        ("DataBC", {"score": 67, "precisionPoints": 78}, 0.89),
        ("DataBC", {"score": 77}, 0.77),
        ("DataBC", {"precisionPoints": 100}, None),
        ("Nominatim", {"importance": 0.9}, None),
        ("GoogleV3", {"partial_match": True}, None),
        ("NoSuchService", {"score": 100}, None),
    ],
)
def test_confidence_mappings(
    service: str, raw: dict[str, Any], expected: float | None
) -> None:
    value = confidence_of(service, raw)
    if expected is None:
        assert value is None
    else:
        assert value == pytest.approx(expected)


def test_confidence_is_clamped_and_cleaned() -> None:
    assert confidence_of("MapBox", {"relevance": 1.5}) == 1.0
    assert confidence_of("MapBox", {"relevance": -0.1}) == 0.0
    assert confidence_of("MapBox", {"relevance": "high"}) is None
    assert confidence_of("MapBox", {"relevance": True}) is None
    assert confidence_of("MapBox", {"relevance": math.nan}) is None
    assert confidence_of("MapBox", "not a mapping") is None


def test_register_confidence() -> None:
    register_confidence("Custom", lambda raw: raw["sure"] / 5)
    try:
        assert confidence_of("Custom", {"sure": 4}) == pytest.approx(0.8)
        assert "Custom" in registered_services()
    finally:
        from errorgeopy import confidence

        del confidence._REGISTRY["Custom"]


def test_registered_services() -> None:
    assert {
        "ArcGIS",
        "Pelias",
        "HereV7",
        "MapBox",
        "Geocodio",
        "OpenCage",
        "BANFrance",
        "DataBC",
    } <= set(registered_services())
    assert "Nominatim" not in registered_services()


# --------------------------------------------------------------------------- #
# Candidate and collection
# --------------------------------------------------------------------------- #


def test_candidate_confidence_default_and_validation() -> None:
    assert make_candidate("a", 0, 0).confidence is None
    c = Candidate(make_location("a", 0, 0), "P", confidence=0.5)
    assert c.confidence == 0.5
    assert c.properties["confidence"] == 0.5
    assert c.feature()["properties"]["confidence"] == 0.5
    assert make_candidate("a", 0, 0).properties["confidence"] is None
    for bad in (1.5, -0.1, True, "high"):
        with pytest.raises(TypeError, match="confidence"):
            Candidate(make_location("a", 0, 0), "P", confidence=bad)  # type: ignore[arg-type]
    assert hash(c) != hash(Candidate(make_location("a", 0, 0), "P", confidence=0.6))


def test_from_location_reads_confidence() -> None:
    location = make_location("10 Aurora Street", -41.2, 174.9, ARCGIS_FORWARD)
    c = Candidate.from_location(location, "esri", service="ArcGIS")
    assert c.confidence == pytest.approx(0.9752)
    assert Candidate.from_location(location, "Nominatim").confidence is None


def test_collection_confidences_and_confident(high_street: list[Candidate]) -> None:
    def with_confidence(c: Candidate, value: float | None) -> Candidate:
        return Candidate(
            c.location, c.provider, c.rank, c.precision, c.components, value
        )

    scores = [0.99, 0.6, None, 0.4, 1.0, None, 0.9]
    result = Geocode(
        [with_confidence(c, s) for c, s in zip(high_street, scores, strict=True)]
    )
    assert result.confidences == scores
    assert result.confident().providers == ["Nominatim", "ArcGIS", "GoogleV3"]
    assert [c.confidence for c in result.confident(0.9)] == [0.99, 1.0, 0.9]
    assert len(result.confident(0)) == 5, "providers without a score are excluded"
    assert result.confident(1.0).addresses == [high_street[4].address]
    assert isinstance(result.confident(0.9), Geocode)
    with pytest.raises(ValueError):
        result.confident(1.5)
    clusters = result.clusters(epsilon=5000)
    assert clusters[0].confidence == 1.0
    assert Geocode(high_street).clusters()[0].confidence is None
