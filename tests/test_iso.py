"""ISO 3166 codes for countries and regions (errorgeopy.iso), and agreement
compared by code. The provider fields are trimmed from live responses for
"Marienplatz, München", "Springfield, USA", "Petone" and "10 Downing Street,
London" (December 2026), keeping only the country and region."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from errorgeopy import Candidate, iso
from errorgeopy.candidate import CandidateCollection
from errorgeopy.components import components_of

from .conftest import make_location

pytest.importorskip("pycountry")


@pytest.fixture
def no_pycountry(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """errorgeopy as it behaves without pycountry installed."""
    iso._region_by_name.cache_clear()
    monkeypatch.setattr(iso, "_pycountry", lambda: None)
    yield
    iso._region_by_name.cache_clear()


# --------------------------------------------------------------------------- #
# Codes
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("code", "name", "expected"),
    [
        ("de", None, "DE"),  # Nominatim, Mapbox
        ("DEU", None, "DE"),  # HERE, ArcGIS, Pelias country_a
        (" nz ", None, "NZ"),
        ("XX", None, None),  # not a country
        ("XXX", "Germany", "DE"),  # bad code, good name
        (None, "United States of America", "US"),  # OpenCage's name
        (None, "Germany", "DE"),
        (None, "Deutschland", None),  # pycountry knows English names only
        (None, "New Zealand / Aotearoa", None),  # Nominatim's name
        (None, None, None),
        (42, None, None),
    ],
)
def test_country_code(code: Any, name: Any, expected: str | None) -> None:
    assert iso.country_code(code, name) == expected


@pytest.mark.parametrize(
    ("code", "name", "country", "expected"),
    [
        ("DE-BY", None, "DE", "DE-BY"),  # Nominatim, Mapbox, OpenCage
        ("de-by", None, None, "DE-BY"),
        ("BY", None, "DE", "DE-BY"),  # HERE, ArcGIS, Geocode.earth, OpenCage
        ("BY", None, None, None),  # short code, country unknown
        ("US-IL", None, "DE", None),  # another country's region
        ("WG", "Wellington Region", "NZ", "NZ-WGN"),  # Geocode.earth's WG
        ("WG", None, "NZ", None),
        (None, "Bayern", "DE", "DE-BY"),  # Photon sends no region code
        (None, "Bavaria", "DE", None),  # pycountry has the German name only
        (None, "Wellington", "NZ", "NZ-WGN"),  # ISO: "Greater Wellington"
        (None, "England", "GB", "GB-ENG"),
        (None, "Wales", "GB", "GB-WLS"),  # ISO: "Wales [Cymru GB-CYM]"
        (None, "London", "GB", None),  # Geocode.earth: not a top-level region
        (None, "Virginia", "US", "US-VA"),  # not West Virginia
        (None, "Carolina", "US", None),  # North or South: ambiguous
        (None, "Region", "NZ", None),  # nothing distinctive
        (None, "Illinois", None, None),
    ],
)
def test_region_code(
    code: str | None, name: str | None, country: str | None, expected: str | None
) -> None:
    assert iso.region_code(code, name, country) == expected


@pytest.mark.parametrize(
    ("code", "name", "expected"),
    [
        ("de", None, "DE"),
        ("NZ", "New Zealand", "NZ"),
        ("DEU", None, None),  # three letters need pycountry
        ("XX", None, "XX"),  # unchecked
        (None, "Germany", None),  # no name lookup
    ],
)
def test_country_code_without_pycountry(
    no_pycountry: None, code: str | None, name: str | None, expected: str | None
) -> None:
    assert not iso.has_pycountry()
    assert iso.country_code(code, name) == expected


@pytest.mark.parametrize(
    ("code", "name", "country", "expected"),
    [
        ("NZ-WGN", None, "NZ", "NZ-WGN"),  # sent in full: kept
        ("US-IL", None, "NZ", None),
        ("BY", None, "DE", None),  # short: cannot be checked, so dropped
        (None, "Bayern", "DE", None),  # no name lookup
    ],
)
def test_region_code_without_pycountry(
    no_pycountry: None,
    code: str | None,
    name: str | None,
    country: str | None,
    expected: str | None,
) -> None:
    assert iso.region_code(code, name, country) == expected


# --------------------------------------------------------------------------- #
# Munich, by provider
# --------------------------------------------------------------------------- #

MUNICH: list[tuple[str, dict[str, Any]]] = [
    (
        "Nominatim",
        {
            "address": {
                "state": "Bayern",
                "ISO3166-2-lvl4": "DE-BY",
                "country": "Deutschland",
                "country_code": "de",
            }
        },
    ),
    (
        "ArcGIS",
        {
            "attributes": {
                "Region": "Bayern",
                "RegionAbbr": "BY",
                "CntryName": "Deutschland",
                "Country": "DEU",
            }
        },
    ),
    (
        "Photon",
        {
            "properties": {
                "state": "Bayern",
                "country": "Deutschland",
                "countrycode": "DE",
            }
        },
    ),
    (
        "GeocodeEarth",
        {
            "properties": {
                "region": "Bavaria",
                "region_a": "BY",
                "country": "Germany",
                "country_code": "DE",
                "country_a": "DEU",
            }
        },
    ),
    (
        "OpenCage",
        {
            "components": {
                "state": "Bavaria",
                "state_code": "BY",
                "ISO_3166-2": ["DE-BY"],
                "country": "Germany",
                "ISO_3166-1_alpha-2": "DE",
            }
        },
    ),
    (
        "HereV7",
        {
            "address": {
                "state": "Bayern",
                "stateCode": "BY",
                "countryName": "Deutschland",
                "countryCode": "DEU",
            }
        },
    ),
    (
        "MapBox",
        {
            "place_type": ["poi"],
            "context": [
                {"id": "region.1", "text": "Bavaria", "short_code": "DE-BY"},
                {"id": "country.2", "text": "Germany", "short_code": "de"},
            ],
        },
    ),
]


def collection(answers: list[tuple[str, dict[str, Any]]]) -> CandidateCollection:
    return CandidateCollection(
        [
            Candidate.from_location(
                make_location(f"{service} answer", 48.1, 11.6, raw), service
            )
            for service, raw in answers
        ]
    )


@pytest.mark.parametrize(("service", "raw"), MUNICH, ids=[s for s, _ in MUNICH])
def test_munich_codes(service: str, raw: dict[str, Any]) -> None:
    found = components_of(service, raw)
    assert (found["region_code"], found["country_code"]) == ("DE-BY", "DE")


def test_munich_agreement() -> None:
    result = collection(MUNICH)
    agreement = result.component_agreement()
    assert agreement["country"] == agreement["region"] == 1.0
    agreed = result.agreed_components
    # The value is the first candidate's name, as it wrote it.
    assert agreed["country"] == "Deutschland" and agreed["region"] == "Bayern"
    assert agreed["country_code"] == "DE" and agreed["region_code"] == "DE-BY"


def test_munich_agreement_without_pycountry(no_pycountry: None) -> None:
    # HERE's DEU and the short region codes cannot be checked, so those
    # answers have no code; each joins DE or DE-BY through a name that an
    # answer with that code also uses ("Deutschland", "Bayern", "Bavaria").
    result = collection(MUNICH)
    assert result.candidates[5].components["country_code"] is None
    assert result.candidates[3].components["region_code"] is None
    agreement = result.component_agreement()
    assert agreement["country"] == agreement["region"] == 1.0


def test_names_alone_disagree() -> None:
    result = collection(MUNICH)
    for c in result.candidates:
        c.components["country_code"] = c.components["region_code"] = None
    agreement = result.component_agreement()
    assert agreement["country"] == pytest.approx(4 / 7)  # Deutschland
    assert agreement["region"] == pytest.approx(4 / 7)  # Bayern


# --------------------------------------------------------------------------- #
# Agreement edge cases
# --------------------------------------------------------------------------- #


def coded(*rows: tuple[str | None, str | None]) -> CandidateCollection:
    """Candidates with these (region, region_code) pairs."""
    return CandidateCollection(
        [
            Candidate(
                make_location(f"answer {i}", 0, 0),
                f"P{i}",
                components={"region": name, "region_code": code},
            )
            for i, (name, code) in enumerate(rows)
        ]
    )


def test_codeless_name_joins_its_code() -> None:
    result = coded(
        ("Wellington", "NZ-WGN"), ("Wellington Region", None), ("Wellington", None)
    )
    # "Wellington" without a code joins NZ-WGN; "Wellington Region" is a
    # name no coded answer uses, so it stays apart.
    assert result.component_agreement()["region"] == pytest.approx(2 / 3)


def test_name_shared_by_two_codes_joins_neither() -> None:
    # "Distrito Federal" was a region of both Mexico and Brazil.
    result = coded(
        ("Distrito Federal", "MX-CMX"),
        ("Distrito Federal", "BR-DF"),
        ("Distrito Federal", None),
    )
    assert result.component_agreement()["region"] == pytest.approx(1 / 3)
    assert "region" not in result.agreed_components


def test_codes_decide_over_matching_names() -> None:
    # Names can coincide (Washington state, and Washington the city of
    # the District of Columbia); different codes disagree whatever the names.
    result = coded(("Washington", "US-WA"), ("Washington", "US-DC"))
    assert result.component_agreement()["region"] == 0.5


# --------------------------------------------------------------------------- #
# ArcGIS place names
# --------------------------------------------------------------------------- #


def test_arcgis_locality_keeps_region_and_country() -> None:
    # ArcGIS's top answer for "Petone" has no City, Postal or StName; the
    # region and country were lost before they were also looked for.
    raw = {
        "attributes": {
            "Addr_type": "Locality",
            "City": "",
            "Postal": "",
            "StName": "",
            "Region": "Wellington",
            "RegionAbbr": "",
            "CntryName": "New Zealand",
            "Country": "NZL",
        }
    }
    found = components_of("ArcGIS", raw)
    assert found["region"] == "Wellington" and found["country"] == "New Zealand"
    assert (found["region_code"], found["country_code"]) == ("NZ-WGN", "NZ")
