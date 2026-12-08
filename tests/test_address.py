import pytest
from geopy.location import Location as GeopyLocation
from rapidfuzz import fuzz

from errorgeopy import Address


def test_construction(petone):
    addr = Address(petone)
    assert len(addr) == 4
    assert bool(addr)
    assert addr.addresses == petone
    assert list(addr) == petone
    assert addr[0] is petone[0]
    assert str(addr).splitlines() == [str(a) for a in petone]
    assert "Address(" in repr(addr)
    assert len(Address()) == 0
    assert len(Address(petone[0])) == 1
    with pytest.raises(TypeError):
        Address(["x"])


def test_empty_address_methods_return_none():
    addr = Address()
    assert addr.dedupe() is None
    assert addr.longest_common_substring() is None
    assert addr.extract("anything") is None
    assert str(addr) == ""


def test_dedupe_returns_locations_in_order(petone):
    addr = Address(petone)
    deduped = addr.dedupe()
    assert all(isinstance(a, GeopyLocation) for a in deduped)
    assert len(deduped) <= len(addr)
    assert addr.addresses == petone, "dedupe must not mutate the address set"
    indices = [petone.index(a) for a in deduped]
    assert indices == sorted(indices)


def test_dedupe_threshold(petone):
    addr = Address(petone)
    assert len(addr.dedupe(threshold=101)) == 4, "nothing is a duplicate"
    loose = addr.dedupe(threshold=50)
    assert len(loose) < 4
    assert len(addr.dedupe(threshold=0)) == 1


def test_dedupe_keeps_longest_of_group():
    a = GeopyLocation("10 Aurora Street, Petone", (-41.23, 174.88), {})
    b = GeopyLocation("10 Aurora Street, Petone, Lower Hutt", (-41.23, 174.88), {})
    deduped = Address([a, b]).dedupe(threshold=90)
    assert deduped == [b]


def test_longest_common_substring(petone):
    addr = Address(petone)
    lcs = addr.longest_common_substring()
    assert isinstance(lcs, str)
    assert "Petone, Lower Hutt" in lcs
    assert all(lcs in str(a) for a in petone)
    assert isinstance(addr.longest_common_substring(dedupe=True), str)
    assert Address([petone[0]]).longest_common_substring() == str(petone[0])


def test_longest_common_substring_none_in_common():
    locs = [GeopyLocation("abc", (0, 0), {}), GeopyLocation("xyz", (0, 0), {})]
    assert Address(locs).longest_common_substring() == ""


def test_extract(petone):
    addr = Address(petone)
    result = addr.extract("Jackson Street Petone")
    assert isinstance(result, list)
    assert all(isinstance(a, GeopyLocation) for a, _ in result)
    assert all(isinstance(s, float) and 0 <= s <= 100 for _, s in result)
    scores = [s for _, s in result]
    assert scores == sorted(scores, reverse=True)
    assert result[0][0] is petone[3]


def test_extract_limit_and_duplicates(petone):
    addr = Address(petone + [petone[0]])
    result = addr.extract("10 Aurora Street Petone", limit=1)
    # one distinct string, but two identical candidates carry it
    assert len(result) == 2
    assert {id(a) for a, _ in result} == {id(petone[0])}
    assert len(addr.extract("Aurora", limit=10)) == 5


def test_extract_custom_scorer(petone):
    addr = Address(petone)
    result = addr.extract("petone", scorer=fuzz.partial_ratio)
    assert result[0][1] == 100
