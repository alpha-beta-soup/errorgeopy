from rapidfuzz import fuzz

from errorgeopy import Candidate, ReverseGeocode

from .conftest import make_candidate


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
    assert addr.longest_common_substring() == ""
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
    deduped = ReverseGeocode([a, b]).dedupe(threshold=90)
    assert deduped.candidates == [b]
    assert deduped.providers == ["B"]


def test_longest_common_substring(petone):
    addr = ReverseGeocode(petone)
    lcs = addr.longest_common_substring()
    assert isinstance(lcs, str)
    assert "Petone, Lower Hutt" in lcs
    assert all(lcs in str(a) for a in petone)
    assert isinstance(addr.longest_common_substring(dedupe=True), str)
    assert ReverseGeocode([petone[0]]).longest_common_substring() == str(petone[0])


def test_longest_common_substring_none_in_common():
    locs = [make_candidate("abc", 0, 0), make_candidate("xyz", 0, 0)]
    assert ReverseGeocode(locs).longest_common_substring() == ""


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


def test_extract_custom_scorer(petone):
    addr = ReverseGeocode(petone)
    result = addr.extract("petone", scorer=fuzz.partial_ratio)
    assert result[0][1] == 100
