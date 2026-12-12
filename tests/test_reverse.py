from typing import Any

import pytest
from rapidfuzz import fuzz

from errorgeopy import Candidate, ReverseGeocode

from .conftest import make_candidate, make_location, some


def test_construction(petone):
    addr = ReverseGeocode(petone)
    assert len(addr) == 4
    assert addr.candidates == petone
    assert list(addr) == petone
    assert addr.providers == ["Nominatim", "ArcGIS", "Photon", "GoogleV3"]
    assert str(addr).splitlines() == [str(a) for a in petone]
    assert "ReverseGeocode(" in repr(addr)
    assert addr.__geo_interface__["type"] == "FeatureCollection"


def test_empty_methods_return_empty():
    addr = ReverseGeocode()
    assert addr.dedupe() == ReverseGeocode()
    assert addr.common_tokens() == []
    assert addr.extract("anything") == []
    assert str(addr) == ""


def test_dedupe_returns_candidates_in_order(petone):
    addr = ReverseGeocode(petone)
    deduped = addr.dedupe()
    assert isinstance(deduped, ReverseGeocode)
    assert all(isinstance(a, Candidate) for a in deduped)
    assert len(deduped) <= len(addr)
    assert addr.candidates == petone, "dedupe must not mutate the collection"
    indices = [petone.index(a) for a in deduped]
    assert indices == sorted(indices)


def test_dedupe_threshold(petone):
    addr = ReverseGeocode(petone)
    assert len(addr.dedupe(threshold=101)) == 4, "nothing is a duplicate"
    loose = addr.dedupe(threshold=50)
    assert len(loose) < 4
    assert len(addr.dedupe(threshold=0)) == 1


def test_dedupe_keeps_longest_of_group():
    a = make_candidate("10 Aurora Street, Petone", -41.23, 174.88, "A")
    b = make_candidate("10 Aurora Street, Petone, Lower Hutt", -41.23, 174.88, "B")
    deduped = ReverseGeocode([a, b]).dedupe(threshold=90, scorer=fuzz.token_set_ratio)
    assert deduped.candidates == [b]
    assert deduped.providers == ["B"]


def test_dedupe_keeps_wordings_with_more_detail():
    """By default only order, case and punctuation are forgiven: a shorter
    address contained in a longer one is a different wording, kept."""
    a = make_candidate("10 Aurora Street, Petone", -41.23, 174.88, "A")
    b = make_candidate("10 Aurora Street, Petone, Lower Hutt", -41.23, 174.88, "B")
    c = make_candidate("Petone; 10 aurora street", -41.23, 174.88, "C")
    deduped = ReverseGeocode([a, b, c]).dedupe()
    assert deduped.providers == ["A", "B"]


def test_common_tokens(petone):
    """Tokens every address shares, in first-address order: "Street" is
    not among them because ArcGIS abbreviates it, and "10" because Photon
    and GoogleV3 omit the house number."""
    addr = ReverseGeocode(petone)
    assert addr.common_tokens() == ["petone", "lower", "hutt", "5012"]
    only = ReverseGeocode([petone[0]])
    assert (
        only.common_tokens()
        == "10 aurora street petone lower hutt 5012 new zealand".split()
    )


def test_common_tokens_ignores_formatting():
    addresses = [
        "355, High Street, Lower Hutt Central, Lower Hutt, Wellington, 5010",
        "355 High Street, Lower Hutt, Wellington 5010, NZL",
        "355, HIGH STREET, 5010, High Street, Lower Hutt, Wellington",
    ]
    addr = ReverseGeocode([make_candidate(a, 0, 0) for a in addresses])
    assert addr.common_tokens() == [
        "355",
        "high",
        "street",
        "lower",
        "hutt",
        "wellington",
        "5010",
    ]


def test_common_tokens_keeps_diacritics():
    addr = ReverseGeocode(
        [make_candidate("High Street, Taitā", 0, 0), make_candidate("Taita", 0, 0)]
    )
    assert addr.common_tokens() == []
    same = ReverseGeocode(
        [make_candidate("High Street, Taitā", 0, 0), make_candidate("TAITĀ", 0, 0)]
    )
    assert same.common_tokens() == ["taitā"]


def test_common_tokens_matches_either_unicode_encoding():
    composed, decomposed = "Taitā", "Taita\u0304"
    assert composed != decomposed
    addr = ReverseGeocode(
        [make_candidate(composed, 0, 0), make_candidate(decomposed, 0, 0)]
    )
    assert addr.common_tokens() == ["taitā"]


def test_common_tokens_none_in_common():
    locs = [make_candidate("abc", 0, 0), make_candidate("xyz", 0, 0)]
    assert ReverseGeocode(locs).common_tokens() == []


def test_extract(petone):
    addr = ReverseGeocode(petone)
    result = addr.extract("Jackson Street Petone")
    assert isinstance(result, list)
    assert all(isinstance(a, Candidate) for a, _ in result)
    assert all(isinstance(s, float) and 0 <= s <= 100 for _, s in result)
    scores = [s for _, s in result]
    assert scores == sorted(scores, reverse=True)
    assert result[0][0] is petone[3]
    assert result[0][0].provider == "GoogleV3"


def test_extract_limit_and_duplicates(petone):
    twin = make_candidate(petone[0].address, -41.2296258, 174.8828724, "Twin")
    addr = ReverseGeocode(petone + [twin])
    result = addr.extract("10 Aurora Street Petone", limit=1)
    # one distinct string, but two candidates (from two providers) carry it
    assert len(result) == 2
    assert [a.provider for a, _ in result] == ["Nominatim", "Twin"]
    assert len(addr.extract("Aurora", limit=10)) == 5


def test_extract_limit_counts_distinct_addresses():
    same = [make_candidate("1 High St", 0, 0, p) for p in "ABC"]
    addr = ReverseGeocode([*same, make_candidate("2 Low Rd", 0, 0, "D")])
    result = addr.extract("High", limit=2)
    assert [c.provider for c, _ in result] == ["A", "B", "C", "D"]


# What providers sent, reverse geocoding (-41.2296258, 174.8828724), Dec 2026.
TORY_STREET = [
    "2A, Tory Street, Petone, Lower Hutt, Lower Hutt City, Wellington, 5012, "
    "New Zealand / Aotearoa",
    "2A Tory Street, Lower Hutt, Wellington 5012, NZL",
    "2A Tory St, Petone, Lower Hutt 5012, New Zealand",
    "2A Tory Street",
]


@pytest.mark.parametrize(
    ("expectation", "lowest", "highest"),
    [
        ("2A Tory Street, Petone", 75, 100),
        # 53 against HERE's "2A Tory St": abbreviations are deliberately kept
        ("Tory Street", 50, 100),
        ("Jackson Street, Petone", 0, 80),
        ("10 Aurora Street, Petone", 0, 75),
    ],
)
def test_extract_tells_streets_apart(
    expectation: str, lowest: float, highest: float
) -> None:
    addr = ReverseGeocode(
        [make_candidate(a, 0, 0, str(i)) for i, a in enumerate(TORY_STREET)]
    )
    scores = [s for _, s in addr.extract(expectation)]
    assert lowest <= min(scores) and max(scores) <= highest, scores


def test_extract_prefers_the_right_street_for_every_provider() -> None:
    addr = ReverseGeocode(
        [make_candidate(a, 0, 0, str(i)) for i, a in enumerate(TORY_STREET)]
    )
    right = {c.provider: s for c, s in addr.extract("2A Tory Street, Petone")}
    for wrong in ("Jackson Street, Petone", "10 Aurora Street, Petone"):
        for c, s in addr.extract(wrong):
            assert s < right[c.provider], (wrong, c.address, s)


def test_extract_processor():
    addr = ReverseGeocode(
        [
            make_candidate("2A, Tory Street", 0, 0, "A"),
            make_candidate("2A Tory Street", 0, 0, "B"),
        ]
    )
    processed = dict((c.provider, s) for c, s in addr.extract("2A Tory Street"))
    assert processed == {"A": 100, "B": 100}
    raw = dict(
        (c.provider, s) for c, s in addr.extract("2A Tory Street", processor=None)
    )
    assert raw["B"] == 100 and raw["A"] < 100
    upper = dict(
        (c.provider, s) for c, s in addr.extract("2A TORY STREET", processor=str.lower)
    )
    assert upper["B"] == 100


def test_extract_custom_scorer(petone):
    addr = ReverseGeocode(petone)
    result = addr.extract("petone", scorer=fuzz.partial_ratio)
    assert result[0][1] == 100


# --------------------------------------------------------------------------- #
# Consensus and similarity
# --------------------------------------------------------------------------- #


def test_consensus_and_similarities(petone):
    addr = ReverseGeocode(petone)
    consensus = addr.consensus
    assert consensus is not None
    assert consensus in petone[:3], "Jackson Street is the odd one out"
    sims = addr.similarities
    assert len(sims) == len(petone)
    assert sims[petone.index(consensus)] == 1.0
    assert all(0 <= s <= 1 for s in sims)
    # Similarity is of wording: Jackson Street, written as the consensus is,
    # is more like it than ArcGIS's "10 Aurora St, ..." without the country,
    # but less like it than Photon's Aurora Street.
    assert sims[1] < sims[3] < sims[2] < 1
    overall = addr.similarity()
    assert overall is not None and 0.5 < overall < 1


# What providers sent, reverse geocoding these points, Dec 2026 (first choices).
TYPICAL = {
    "Petone": [
        "2A, Tory Street, Petone, Lower Hutt, Lower Hutt City, Wellington, 5012, "
        "New Zealand / Aotearoa",
        "2A Tory Street, Lower Hutt, Wellington 5012, NZL",
        "2a, Tory Street, 5012, Tory Street, Lower Hutt, Wellington, "
        "New Zealand / Aotearoa",
        "2A Tory Street",
        "2A Tory Street, Petone, Lower Hutt 5012, New Zealand",
        "2A Tory St, Petone, Lower Hutt 5012, New Zealand",
        "2a Tory Street, Petone, Lower Hutt 5012, New Zealand",
        "2A Tory St, Lower Hutt 5012",
    ],
    "Taitā": [
        "7, Peterkin Street, Wingate, Taitā, Lower Hutt, Lower Hutt City, "
        "Wellington, 5011, New Zealand / Aotearoa",
        "7A Peterkin Street, Lower Hutt, Wellington 5019, NZL",
        "7a, Peterkin Street, 5011, Peterkin Street, Lower Hutt, Wellington, "
        "New Zealand / Aotearoa",
        "7A Peterkin Street",
        "7 Peterkin Street, Taitā, Lower Hutt 5011, New Zealand",
        "Hart It",
        "7a Peterkin Street, Taitā, Lower Hutt 5019, New Zealand",
        "7A Peterkin St, Lower Hutt 5019",
    ],
}


@pytest.mark.parametrize("place", list(TYPICAL))
def test_consensus_is_neither_the_longest_nor_the_shortest(place: str) -> None:
    addresses = TYPICAL[place]
    addr = ReverseGeocode(
        [make_candidate(a, 0, 0, str(i)) for i, a in enumerate(addresses)]
    )
    consensus = some(addr.consensus).address
    assert consensus not in (max(addresses, key=len), min(addresses, key=len))
    assert consensus.endswith("Lower Hutt 5012, New Zealand") or consensus.endswith(
        "Lower Hutt 5019, New Zealand"
    )
    # token_set_ratio rewards containing, or being contained in, the rest
    by_set = some(addr.consensus_by(fuzz.token_set_ratio)).address
    assert by_set in (addresses[0], addresses[3])


def test_consensus_edge_cases(petone):
    assert ReverseGeocode().consensus is None
    assert ReverseGeocode().similarities == []
    assert ReverseGeocode().similarity() is None
    one = ReverseGeocode([petone[0]])
    assert one.consensus == petone[0]
    assert one.similarities == [1.0]
    assert one.similarity() is None
    same = ReverseGeocode([petone[0], make_candidate(str(petone[0]), 0, 0, "B")])
    assert same.similarity() == 1.0


# --------------------------------------------------------------------------- #
# Displacement from the query point
# --------------------------------------------------------------------------- #


def test_displacements(petone):
    addr = ReverseGeocode(petone, query=(-41.2296258, 174.8828724))
    d = addr.displacements
    assert len(d) == len(petone)
    assert d[0] == pytest.approx(0, abs=0.01), "Nominatim's answer is the query"
    assert all(0 <= x < 50 for x in d[:3]), "the others are within metres"
    assert d[3] > 100, "Jackson Street is elsewhere"
    assert addr.nearest == petone[0]
    assert addr.by_provider("GoogleV3").displacements == [pytest.approx(d[3])]


def test_displacements_query_forms(petone):
    from geopy.point import Point as GeopyPoint

    for query in ("-41.2296258, 174.8828724", GeopyPoint(-41.2296258, 174.8828724)):
        assert ReverseGeocode(petone, query=query).displacements[0] == pytest.approx(
            0, abs=0.01
        )


def test_displacements_edge_cases(petone):
    assert ReverseGeocode(petone).displacements == [], "no query"
    assert ReverseGeocode(petone).nearest is None
    assert ReverseGeocode(query=(0, 0)).displacements == []
    assert ReverseGeocode(query=(0, 0)).nearest is None
    with pytest.raises(ValueError, match="not a point"):
        _ = ReverseGeocode(petone, query="Petone").displacements


# Trimmed from ArcGIS reverseGeocode responses (Dec 2026), parsed by geopy's
# own ArcGIS parser. On a matched address ArcGIS sends the point asked about
# back as the answer's position (X, Y equal InputX, InputY); a point of
# interest keeps its own position.
_ARCGIS_DOWNING = {
    "location": {"x": -0.1276, "y": 51.5034},
    "address": {
        "Match_addr": "11 Downing Street, Saint James's, Westminster, London, "
        "England, SW1A 2AB",
        "Address": "11 Downing Street",
        "City": "London",
        "Region": "England",
        "Postal": "SW1A 2AB",
        "CountryCode": "GBR",
        "Addr_type": "PointAddress",
        "X": -0.1276,
        "Y": 51.5034,
        "InputX": -0.1276,
        "InputY": 51.5034,
    },
}
_ARCGIS_CHOPT = {
    "location": {"x": -73.98571, "y": 40.748414},
    "address": {
        "Match_addr": "Chopt Creative Salad",
        "Address": "17 W 33rd St",
        "City": "New York",
        "Region": "New York",
        "Postal": "10001",
        "CountryCode": "USA",
        "Addr_type": "POI",
        "X": -73.98571,
        "Y": 40.748414,
        "InputX": -73.9857,
        "InputY": 40.7484,
    },
}


def _arcgis(response: dict[str, Any]) -> Candidate:
    from geopy.geocoders import ArcGIS

    location = ArcGIS()._parse_reverse(response, exactly_one=True)
    return Candidate.from_location(location, "ArcGIS")


def test_nearest_passes_over_an_answer_that_echoes_the_query():
    arcgis = _arcgis(_ARCGIS_DOWNING)
    other = make_candidate("10 Downing Street, London", 51.50341, -0.12772, "Other")
    result = ReverseGeocode([arcgis, other], query=(51.5034, -0.1276))
    d = result.displacements
    assert d[0] == 0, "the echoed answer is still reported at 0 m"
    assert 5 < d[1] < 15
    assert result.nearest is other
    assert ReverseGeocode([arcgis], query=(51.5034, -0.1276)).nearest is None


def test_nearest_keeps_an_arcgis_answer_with_its_own_position():
    arcgis = _arcgis(_ARCGIS_CHOPT)
    other = make_candidate("Empire State Building", 40.74844, -73.98566, "Other")
    result = ReverseGeocode([other, arcgis], query=(40.7484, -73.9857))
    assert result.displacements[1] == pytest.approx(1.7, abs=0.2)
    assert result.nearest is arcgis


def test_an_answer_without_input_coordinates_is_not_an_echo():
    """Only the raw response says whether a position is an echo: an answer
    exactly at the query is nearest when nothing says otherwise."""
    exact = make_candidate("Here", 51.5034, -0.1276, "Test")
    bare = Candidate(
        make_location("x", 51.5034, -0.1276, {"X": "a", "Y": 1, "InputX": "a"}), "B"
    )
    other = make_candidate("There", 51.50341, -0.12772, "Other")
    assert ReverseGeocode([other, exact], query=(51.5034, -0.1276)).nearest is exact
    assert ReverseGeocode([other, bare], query=(51.5034, -0.1276)).nearest is bare


# --------------------------------------------------------------------------- #
# Geometry shared with Geocode
# --------------------------------------------------------------------------- #


def test_reverse_has_geometry(petone):
    addr = ReverseGeocode(petone, query=(-41.2296258, 174.8828724))
    assert addr.medoid in petone[:3]
    assert addr.mbc_radius is not None and 100 < addr.mbc_radius < 2000
    assert addr.centroid is not None
    assert addr.convex_hull is not None
    assert addr.agreement(50) == pytest.approx(3 / 4)
    clusters = addr.clusters(epsilon=100)
    assert len(clusters) == 2
    assert all(isinstance(c.members, ReverseGeocode) for c in clusters)
    assert clusters[0].members.query == addr.query
    assert clusters[0].members.consensus is not None
    assert clusters[1].members.addresses == [str(petone[3])]


def test_component_agreement_keeps_diacritics():
    taita = [make_candidate("a", 0, 0, "A"), make_candidate("b", 0, 0, "B")]
    taita[0].components["locality"] = "Taitā"
    taita[1].components["locality"] = "Taita"
    assert ReverseGeocode(taita).component_agreement()["locality"] == 0.5
    taita[1].components["locality"] = "TAITĀ"
    assert ReverseGeocode(taita).component_agreement()["locality"] == 1.0
