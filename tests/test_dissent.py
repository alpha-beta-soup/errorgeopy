"""Leaving each provider out: dissent() and odd_one_out()."""

from __future__ import annotations

import pytest

from errorgeopy import (
    Candidate,
    CandidateCollection,
    Dissent,
    Geocode,
    Precision,
    ReverseGeocode,
)

from .conftest import make_candidate, make_location, some

# Seven providers in Petone, New Zealand, and Geocodio in Peotone, Illinois.
PETONE = [
    ("Nominatim", -41.2235, 174.8710),
    ("ArcGIS", -41.2230, 174.8700),
    ("Photon", -41.2240, 174.8705),
    ("GoogleV3", -41.2228, 174.8712),
    ("OpenCage", -41.2233, 174.8698),
    ("HERE", -41.2236, 174.8715),
    ("MapBox", -41.2231, 174.8706),
]
PEOTONE = ("Geocodio", 41.2828, -87.7978)


def locality(provider: str, lat: float, lon: float, rank: int = 0) -> Candidate:
    return Candidate(
        make_location(provider, lat, lon), provider, rank, precision=Precision.LOCALITY
    )


def petone() -> Geocode:
    return Geocode([locality(*p) for p in [*PETONE, PEOTONE]], query="Petone")


def test_outlier_provider_is_the_odd_one_out() -> None:
    g = petone()
    dissent = g.dissent()
    assert list(dissent)[0] == "Geocodio"
    assert set(dissent) == set(g.providers)
    geocodio = dissent["Geocodio"]
    assert isinstance(geocodio, Dissent)
    assert geocodio.provider == "Geocodio"
    assert geocodio.removed == 1
    # Half the distance from Petone to Peotone, about 13,400 km.
    assert some(geocodio.mbc_shrink) > 6_000_000
    assert geocodio.agreement_gain == pytest.approx(1 - 7 / 8)
    # Seven of the 28 pairs contradict, all of them Geocodio's.
    assert g.contradiction() == pytest.approx(7 / 28)
    assert geocodio.contradiction_drop == pytest.approx(7 / 28)
    for d in list(dissent.values())[1:]:
        assert some(d.mbc_shrink) < 100
        # Without an agreeing answer, a larger share of the answers and of
        # the pairs involve Geocodio.
        assert some(d.agreement_gain) < 0
        assert some(d.contradiction_drop) == pytest.approx(7 / 28 - 6 / 21)
    assert g.odd_one_out() == "Geocodio"
    assert g.first_choices().odd_one_out() == "Geocodio"


def test_changes_match_the_collection_without_the_provider() -> None:
    g = petone()
    for provider, d in g.dissent(distance=50).items():
        rest = Geocode(c for c in g if c.provider != provider)
        # The rest have a projection of their own, centred elsewhere, which
        # across half the world changes distances by a few parts in 10,000.
        assert d.mbc_shrink == pytest.approx(
            some(g.mbc_radius) - some(rest.mbc_radius),
            abs=1e-3 * some(g.mbc_radius),
        )
        assert d.agreement_gain == pytest.approx(
            some(rest.agreement(50)) - some(g.agreement(50))
        )
        assert d.contradiction_drop == pytest.approx(
            some(g.contradiction()) - some(rest.contradiction())
        )


def test_two_agreeing_groups_have_no_odd_one_out() -> None:
    # Four answers in Petone, three in central Wellington, 9 km away.
    wellington = [
        ("Photon", -41.2865, 174.7762),
        ("GoogleV3", -41.2870, 174.7770),
        ("OpenCage", -41.2860, 174.7755),
    ]
    g = Geocode(
        make_candidate("x", lat, lon, p)
        for p, lat, lon in PETONE[:2]
        + [
            ("HERE", -41.2236, 174.8715),
            ("MapBox", -41.2231, 174.8706),
        ]
        + wellington
    )
    assert some(g.mbc_radius) > 4000
    dissent = g.dissent()
    # Leaving out any one provider leaves its group to hold the circle open.
    assert all(some(d.mbc_shrink) < 100 for d in dissent.values())
    assert g.odd_one_out() is None
    # ... although each Wellington answer is far from the medoid.
    assert sorted(g.medoid_distances)[-3] > 8000


def test_odd_one_out_needs_a_large_enough_shrink() -> None:
    # One answer 1.5 km from three that coincide: the circle shrinks by
    # about 750 m without it.
    g = Geocode(
        [
            make_candidate("a", -41.2235, 174.8710, "A"),
            make_candidate("b", -41.2235, 174.8710, "B"),
            make_candidate("c", -41.2235, 174.8710, "C"),
            make_candidate("d", -41.2235 + 1500 / 111_000, 174.8710, "D"),
        ]
    )
    assert some(g.dissent()["D"].mbc_shrink) == pytest.approx(750, rel=0.01)
    assert g.odd_one_out() == "D"  # 750 > 1000 / 2
    assert g.odd_one_out(distance=2000) is None
    assert g.odd_one_out(distance=0) == "D"


def test_ties_have_no_odd_one_out() -> None:
    # Three answers evenly spaced along a meridian: leaving out either end
    # shrinks the circle equally, and the middle not at all.
    g = Geocode(
        make_candidate(p, -41.0 + i * 0.05, 174.8, p) for i, p in enumerate("ABC")
    )
    dissent = g.dissent()
    assert set(list(dissent)[:2]) == {"A", "C"}
    assert list(dissent)[2] == "B"
    # Equal to the centimetre: a degree of latitude is not quite the same
    # length in metres across the line.
    assert dissent["A"].mbc_shrink == pytest.approx(
        some(dissent["C"].mbc_shrink), abs=0.1
    )
    assert dissent["B"].mbc_shrink == pytest.approx(0, abs=1e-6)
    assert g.odd_one_out() is None
    # Two strays 10 km either side of a group: neither stands out. Move one
    # in to 6 km and the other does.
    group = [make_candidate(p, -41.0, 174.8, p) for p in "ABC"]
    east = make_candidate("E", -41.0, 174.8 + 10_000 / 84_000, "E")
    for west, odd in ((-10_000, None), (-6_000, "E")):
        stray = make_candidate("W", -41.0, 174.8 + west / 84_000, "W")
        assert Geocode([*group, east, stray]).odd_one_out() == odd
    # All in one place: nothing shrinks, nobody dissents.
    same = Geocode(make_candidate(p, -41.0, 174.8, p) for p in "ABC")
    assert all(d.mbc_shrink == 0 for d in same.dissent().values())
    assert same.odd_one_out() is None


def test_fewer_than_three_providers() -> None:
    assert Geocode().dissent() == {}
    assert Geocode().odd_one_out() is None

    one = Geocode([make_candidate("a", -41.0, 174.8, "A")])
    assert one.dissent() == {"A": Dissent("A", 1, None, None, None)}
    assert one.odd_one_out() is None

    two = Geocode([locality("A", -41.0, 174.8), locality("B", 41.0, -87.8)])
    assert two.dissent() == {
        "A": Dissent("A", 1, None, None, None),
        "B": Dissent("B", 1, None, None, None),
    }
    assert two.odd_one_out() is None


def test_providers_with_several_candidates() -> None:
    # Nominatim's own second and third results are elsewhere in the world.
    g = Geocode(
        [
            *(make_candidate("x", lat, lon, p) for p, lat, lon in PETONE[:4]),
            make_candidate("Petone, Illinois", 41.28, -87.80, "Nominatim", 1),
            make_candidate("Petone, Nebraska", 41.0, -100.0, "Nominatim", 2),
        ]
    )
    dissent = g.dissent()
    assert list(dissent)[0] == "Nominatim"
    assert dissent["Nominatim"].removed == 3
    assert dissent["ArcGIS"].removed == 1
    assert some(dissent["Nominatim"].mbc_shrink) > 6_000_000
    assert g.odd_one_out() == "Nominatim"
    # Among first choices Nominatim agrees with the others.
    first = g.first_choices()
    assert all(d.removed == 1 for d in first.dissent().values())
    assert first.odd_one_out() is None

    # Two providers, one with several answers: leaving out the single
    # answer measures the other provider's own spread.
    two = Geocode(c for c in g if c.provider in ("Nominatim", "ArcGIS"))
    dissent = two.dissent()
    assert dissent["Nominatim"].mbc_shrink is None
    # Not quite 0: ArcGIS's answer is on the circle, just beyond Nominatim's.
    assert some(dissent["ArcGIS"].mbc_shrink) < 100
    assert two.odd_one_out() is None


@pytest.mark.parametrize("cls", [Geocode, ReverseGeocode, CandidateCollection])
def test_any_collection_without_a_query(cls: type[CandidateCollection]) -> None:
    g = cls([locality(*p) for p in [*PETONE, PEOTONE]])
    assert g.query is None
    assert g.odd_one_out() == "Geocodio"
    assert g.dissent() == petone().dissent()


def test_dissent_does_not_change_other_measures() -> None:
    g = petone()
    before = (g.medoid, g.agreement(), g.contradiction(), g.mbc_radius)
    g.dissent()
    assert (g.medoid, g.agreement(), g.contradiction(), g.mbc_radius) == before


def test_negative_distance() -> None:
    with pytest.raises(ValueError):
        petone().dissent(-1)
    with pytest.raises(ValueError):
        petone().odd_one_out(-1)
