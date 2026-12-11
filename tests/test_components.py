"""Address component mappings, per provider, against recorded responses
(Nominatim, Photon, ArcGIS) and documented response shapes (the rest, which
are also checked against recorded responses in test_recorded.py)."""

from __future__ import annotations

from typing import Any

import pytest

from errorgeopy import (
    COMPARED_COMPONENTS,
    COMPONENTS,
    Candidate,
    Geocode,
    components_of,
    iso,
    register_components,
)
from errorgeopy.components import registered_services

from .conftest import make_candidate, make_location

NOMINATIM_HOUSE = {
    "address": {
        "house_number": "2A",
        "road": "Tory Street",
        "suburb": "Petone",
        "city": "Lower Hutt",
        "county": "Lower Hutt City",
        "state": "Wellington",
        "ISO3166-2-lvl4": "NZ-WGN",
        "postcode": "5012",
        "country": "New Zealand / Aotearoa",
        "country_code": "nz",
    }
}
NOMINATIM_CITY = {
    "address": {
        "city": "Wellington",
        "county": "Wellington City",
        "state": "Wellington",
        "postcode": "6011",
        "country": "New Zealand / Aotearoa",
    }
}
PHOTON_HOUSE = {
    "properties": {
        "osm_key": "place",
        "osm_value": "house",
        "type": "house",
        "housenumber": "2a",
        "street": "Tory Street",
        "district": "Petone",
        "city": "Lower Hutt",
        "state": "Wellington",
        "country": "New Zealand / Aotearoa",
        "countrycode": "NZ",
        "postcode": "5012",
    }
}
PHOTON_DISTRICT = {
    "properties": {
        "osm_key": "place",
        "osm_value": "suburb",
        "type": "district",
        "name": "Petone",
        "city": "Lower Hutt",
        "state": "Wellington",
        "country": "New Zealand / Aotearoa",
        "countrycode": "NZ",
    }
}
ARCGIS_FORWARD = {
    "address": "10 Aurora Street, Petone, Lower Hutt, Wellington, 5012",
    "attributes": {
        "Addr_type": "PointAddress",
        "AddNum": "10",
        "StPreDir": "",
        "StName": "Aurora",
        "StType": "Street",
        "StAddr": "10 Aurora Street",
        "District": "Petone",
        "City": "Lower Hutt",
        "Region": "Wellington",
        "RegionAbbr": "",
        "Postal": "5012",
        "CntryName": "New Zealand",
        "Country": "NZL",
    },
}
ARCGIS_REVERSE = {  # geopy flattens reverse responses to the top level
    "Match_addr": "2A Tory Street, Petone, Lower Hutt, Wellington, 5012",
    "Addr_type": "PointAddress",
    "AddNum": "2A",
    "Address": "2A Tory Street",
    "District": "Petone",
    "City": "Lower Hutt",
    "Region": "Wellington",
    "Postal": "5012",
    "CntryName": "New Zealand",
}
GOOGLE = {
    "address_components": [
        {"long_name": "10", "types": ["street_number"]},
        {"long_name": "Aurora Street", "types": ["route"]},
        {"long_name": "Petone", "types": ["sublocality_level_1", "sublocality"]},
        {"long_name": "Lower Hutt", "types": ["locality", "political"]},
        {
            "long_name": "Wellington",
            "short_name": "Wellington",
            "types": ["administrative_area_level_1"],
        },
        {
            "long_name": "New Zealand",
            "short_name": "NZ",
            "types": ["country", "political"],
        },
        {"long_name": "5012", "types": ["postal_code"]},
    ]
}
PELIAS = {
    "properties": {
        "housenumber": "10",
        "street": "Aurora Street",
        "neighbourhood": "Petone",
        "locality": "Lower Hutt",
        "region": "Wellington",
        "region_a": "WG",  # as Geocode.earth sends it; not ISO 3166-2
        "postalcode": "5012",
        "country": "New Zealand",
        "country_a": "NZL",
    }
}
OPENCAGE = {
    "components": {
        "house_number": "10",
        "road": "Aurora Street",
        "suburb": "Petone",
        "city": "Lower Hutt",
        "state": "Wellington",
        "state_code": "WGN",
        "postcode": "5012",
        "country": "New Zealand",
        "ISO_3166-1_alpha-2": "NZ",
        "ISO_3166-2": ["NZ-WGN"],
    }
}
HERE = {
    "address": {
        "houseNumber": "10",
        "street": "Aurora Street",
        "district": "Petone",
        "city": "Lower Hutt",
        "state": "Wellington",
        "postalCode": "5012",
        "countryName": "New Zealand",
        "countryCode": "NZL",
    }
}
MAPBOX = {
    "place_type": ["address"],
    "address": "10",
    "text": "Aurora Street",
    "context": [
        {"id": "neighborhood.1", "text": "Petone"},
        {"id": "postcode.2", "text": "5012"},
        {"id": "place.3", "text": "Lower Hutt"},
        {"id": "region.4", "text": "Wellington", "short_code": "NZ-WGN"},
        {"id": "country.5", "text": "New Zealand", "short_code": "nz"},
    ],
}
GEOCODIO = {
    "address_components": {
        "number": "10",
        "street": "Aurora",
        "suffix": "St",
        "city": "Lower Hutt",
        "state": "WGN",
        "zip": "5012",
        "country": "NZ",
    }
}

FULL = {
    "house_number": "10",
    "street": "Aurora Street",
    "locality": "Petone",
    "city": "Lower Hutt",
    "region": "Wellington",
    "postcode": "5012",
    "country": "New Zealand",
    "region_code": "NZ-WGN",
    "country_code": "NZ",
}


@pytest.mark.parametrize(
    ("service", "raw", "expected"),
    [
        (
            "Nominatim",
            NOMINATIM_HOUSE,
            {
                **FULL,
                "house_number": "2A",
                "street": "Tory Street",
                "country": "New Zealand / Aotearoa",
            },
        ),
        (
            "Nominatim",
            NOMINATIM_CITY,
            {
                "house_number": None,
                "street": None,
                "locality": None,
                "city": "Wellington",
                "region": "Wellington",
                "postcode": "6011",
                "country": "New Zealand / Aotearoa",
                # No code sent, and pycountry does not know this name.
                "region_code": None,
                "country_code": None,
            },
        ),
        (
            "Photon",
            PHOTON_HOUSE,
            {
                **FULL,
                "house_number": "2a",
                "street": "Tory Street",
                "country": "New Zealand / Aotearoa",
            },
        ),
        (
            "Photon",
            PHOTON_DISTRICT,
            {
                "house_number": None,
                "street": None,
                "locality": "Petone",
                "city": "Lower Hutt",
                "region": "Wellington",
                "postcode": None,
                "country": "New Zealand / Aotearoa",
                "region_code": "NZ-WGN",
                "country_code": "NZ",
            },
        ),
        ("ArcGIS", ARCGIS_FORWARD, FULL),
        (
            "ArcGIS",
            ARCGIS_REVERSE,
            {**FULL, "house_number": "2A", "street": "Tory Street"},
        ),
        ("GoogleV3", GOOGLE, FULL),
        ("Pelias", PELIAS, FULL),
        ("GeocodeEarth", PELIAS, FULL),
        ("OpenCage", OPENCAGE, FULL),
        ("HereV7", HERE, FULL),
        ("MapBox", MAPBOX, FULL),
        (
            "Geocodio",
            GEOCODIO,
            {
                **FULL,
                "street": "Aurora St",
                "locality": None,
                "region": "WGN",
                "country": "NZ",
            },
        ),
    ],
)
def test_components_mappings(
    service: str, raw: dict[str, Any], expected: dict[str, str | None]
) -> None:
    # Subregions are checked in their own test below. Without pycountry,
    # codes resolve only when sent in a form that needs no lookup ("NZ",
    # "NZ-WGN", not "NZL" or a name); tests/test_iso.py covers that.
    skip: tuple[str, ...] = ("subregion",)
    if not iso.has_pycountry():
        skip = ("subregion", "region_code", "country_code")
    found = components_of(service, raw)
    assert {k: v for k, v in found.items() if not k.startswith(skip)} == {
        k: v for k, v in expected.items() if not k.startswith(skip)
    }


def test_every_result_has_every_key() -> None:
    assert list(components_of("Nominatim", NOMINATIM_CITY)) == list(COMPONENTS)
    assert components_of("Nominatim", {"no": "address"}) == dict.fromkeys(COMPONENTS)
    assert components_of("Nominatim", "not a mapping") == dict.fromkeys(COMPONENTS)
    assert components_of("NoSuchService", NOMINATIM_HOUSE) == dict.fromkeys(COMPONENTS)


def test_empty_strings_become_none() -> None:
    raw = {"attributes": {"City": "Lower Hutt", "Postal": "", "Region": "  "}}
    result = components_of("ArcGIS", raw)
    assert result["city"] == "Lower Hutt"
    assert result["postcode"] is None and result["region"] is None


def test_register_components() -> None:
    register_components("Custom", lambda raw: {"city": raw["town"], "bogus": 1})
    try:
        assert components_of("Custom", {"town": "Petone"}) == {
            **dict.fromkeys(COMPONENTS),
            "city": "Petone",
        }
        assert "Custom" in registered_services()
    finally:
        from errorgeopy import components

        del components._REGISTRY["Custom"]


def test_registered_services() -> None:
    assert {"Nominatim", "ArcGIS", "Photon", "GoogleV3"} <= set(registered_services())


# --------------------------------------------------------------------------- #
# Candidate and collection
# --------------------------------------------------------------------------- #


def test_candidate_components_default_and_validation() -> None:
    c = make_candidate("a", 0, 0)
    assert c.components == dict.fromkeys(COMPONENTS)
    partial = Candidate(make_location("a", 0, 0), "P", components={"city": "Petone"})
    assert partial.components["city"] == "Petone"
    assert partial.components["street"] is None, "missing keys are filled in"
    with pytest.raises(TypeError, match="unknown address components"):
        Candidate(make_location("a", 0, 0), "P", components={"town": "Petone"})
    with pytest.raises(TypeError, match="dict"):
        Candidate(make_location("a", 0, 0), "P", components="Petone")  # type: ignore[arg-type]


def test_from_location_reads_components() -> None:
    location = make_location("2A Tory Street", -41.2, 174.9, NOMINATIM_HOUSE)
    c = Candidate.from_location(location, "osm-local", service="Nominatim")
    assert c.components["street"] == "Tory Street"
    assert c.components["postcode"] == "5012"
    assert hash(c) == hash(Candidate.from_location(location, "osm-local"))


def test_collection_components_and_agreement() -> None:
    from errorgeopy import ReverseGeocode

    def cand(provider: str, **components: str) -> Candidate:
        found: dict[str, str | None] = dict(components)
        return Candidate(make_location("x", 0, 0), provider, components=found)

    result = ReverseGeocode(
        [
            cand(
                "A",
                house_number="2A",
                street="Tory Street",
                locality="Petone",
                postcode="5012",
            ),
            cand("B", house_number="2a", street="Tory St", postcode="5012"),
            cand(
                "C",
                house_number="2A",
                street="Tory Street",
                locality="Petone",
                postcode="5012",
            ),
        ]
    )
    assert result.components["locality"] == ["Petone", None, "Petone"]
    assert result.components["city"] == [None, None, None]
    agreement = result.component_agreement()
    assert agreement["house_number"] == 1.0, "case-insensitive"
    assert agreement["street"] == pytest.approx(2 / 3), "abbreviation differs"
    assert agreement["locality"] == pytest.approx(2 / 3), "missing counts against"
    assert agreement["postcode"] == 1.0
    assert agreement["city"] is None, "nobody reports it"
    assert ReverseGeocode([result[0]]).component_agreement() == dict.fromkeys(
        COMPARED_COMPONENTS
    )
    assert ReverseGeocode().component_agreement() == dict.fromkeys(COMPARED_COMPONENTS)


def test_subregion_is_kept_but_not_compared() -> None:
    def cand(provider: str, subregion: str, region: str) -> Candidate:
        components: dict[str, str | None] = {"subregion": subregion, "region": region}
        return Candidate(make_location("x", 0, 0), provider, components=components)

    # Three providers' names for the level below England, for one address.
    result = Geocode(
        [
            cand("GeocodeEarth", "London", "England"),
            cand("MapBox", "Greater London", "England"),
            cand("OpenCage", "City of Westminster", "England"),
        ]
    )
    assert result.subregions == ["London", "Greater London", "City of Westminster"]
    assert result[0].subregion == "London"
    agreement = result.component_agreement()
    assert "subregion" not in agreement and "subregion_code" not in agreement
    assert agreement["region"] == 1.0
    assert result.agreed_components == {"region": "England"}


def test_agreed_components() -> None:
    from errorgeopy import ReverseGeocode

    def cand(provider: str, **components: str) -> Candidate:
        found: dict[str, str | None] = dict(components)
        address = ", ".join(components.values())
        return Candidate(make_location(address, 0, 0), provider, components=found)

    result = ReverseGeocode(
        [
            cand(
                "A",
                street="Cornwall Road",
                city="Lower Hutt",
                region="Wellington",
                postcode="5010",
            ),
            cand(
                "B",
                street="Queens Road",
                city="LOWER HUTT",
                region="Wellington",
                postcode="5010",
            ),
            cand(
                "C",
                street="Queens Road",
                city="Lower Hutt",
                region="Wellington",
                postcode="5010",
                country="NZ",
            ),
        ]
    )
    assert result.agreed_components == {
        "city": "Lower Hutt",
        "region": "Wellington",
        "postcode": "5010",
    }, "the shared word 'road' is not a shared street; country is missing from two"
    assert result.common_tokens() == ["road", "lower", "hutt", "wellington", "5010"]
    assert ReverseGeocode([result[0]]).agreed_components == {}
    assert ReverseGeocode().agreed_components == {}
    assert ReverseGeocode([cand("A"), cand("B")]).agreed_components == {}


@pytest.mark.parametrize(
    ("service", "raw", "subregion", "code"),
    [
        # As sent in the live survey of December 2026, trimmed.
        (
            "Nominatim",
            {
                "address": {
                    "state": "Toscana",
                    "ISO3166-2-lvl4": "IT-52",
                    "county": "Firenze",
                    "ISO3166-2-lvl6": "IT-FI",
                    "country_code": "it",
                }
            },
            "Firenze",
            "IT-FI",
        ),
        (
            # OSM's admin level 5 is the province in Ireland: first level.
            "Nominatim",
            {
                "address": {
                    "region": "Leinster",
                    "ISO3166-2-lvl5": "IE-L",
                    "county": "County Dublin",
                    "ISO3166-2-lvl6": "IE-D",
                    "country_code": "ie",
                }
            },
            "County Dublin",
            "IE-D",
        ),
        (
            "OpenCage",
            {
                "components": {
                    "state": "Catalonia",
                    "province": "Barcelona",
                    "ISO_3166-2": ["ES-CT", "ES-B"],
                    "ISO_3166-1_alpha-2": "ES",
                }
            },
            "Barcelona",
            "ES-B",
        ),
        (
            "GeocodeEarth",
            {
                "properties": {
                    "macroregion": "Wales",
                    "region": "Cardiff",
                    "region_a": "CRF",
                    "country_code": "GB",
                }
            },
            "Cardiff",
            "GB-CRF",
        ),
        (
            "GeocodeEarth",  # "RH" is not ISO; the Rhône department is FR-69
            {
                "properties": {
                    "macroregion": "Auvergne-Rhone-Alpes",
                    "region": "Rhône",
                    "region_a": "RH",
                    "country_code": "FR",
                }
            },
            "Rhône",
            None,
        ),
        (
            "HereV7",
            {
                "address": {
                    "state": "Toscana",
                    "county": "Firenze",
                    "countyCode": "FI",
                    "countryCode": "ITA",
                }
            },
            "Firenze",
            "IT-FI",
        ),
        (
            # Mapbox's region is the metropolitan city here: its code is the
            # subregion's, and the region is rolled up to IT-52.
            "MapBox",
            {
                "place_type": ["poi"],
                "context": [
                    {"id": "region.1", "text": "Florence", "short_code": "IT-FI"},
                    {"id": "country.2", "text": "Italy", "short_code": "it"},
                ],
            },
            "Florence",
            "IT-FI",
        ),
        (
            "MapBox",
            {
                "place_type": ["poi"],
                "context": [
                    {"id": "district.1", "text": "Greater London"},
                    {"id": "region.2", "text": "England", "short_code": "GB-ENG"},
                    {"id": "country.3", "text": "United Kingdom", "short_code": "gb"},
                ],
            },
            "Greater London",
            None,
        ),
        (
            "Photon",
            {"properties": {"county": "Barcelonès", "countrycode": "ES"}},
            "Barcelonès",
            None,
        ),
        (
            "ArcGIS",
            {
                "attributes": {
                    "Region": "Texas",
                    "Subregion": "Travis County",
                    "Country": "USA",
                }
            },
            "Travis County",
            None,
        ),
        (
            "Geocodio",
            {
                "address_components": {
                    "county": "Travis County",
                    "state": "TX",
                    "country": "US",
                }
            },
            "Travis County",
            None,
        ),
    ],
)
def test_subregion_mappings(
    service: str, raw: dict[str, Any], subregion: str | None, code: str | None
) -> None:
    pytest.importorskip("pycountry")
    found = components_of(service, raw)
    assert (found["subregion"], found["subregion_code"]) == (subregion, code)


# --------------------------------------------------------------------------- #
# BANFrance and DataBC: shapes beyond the recorded responses
# --------------------------------------------------------------------------- #


def test_banfrance_lieu_dit_and_former_commune() -> None:
    lieu_dit = components_of(
        "BANFrance",
        {
            "properties": {
                "type": "locality",
                "name": "Le Bourg",
                "city": "Ambon",
                "context": "56, Morbihan, Bretagne",
            }
        },
    )
    assert (lieu_dit["locality"], lieu_dit["street"]) == ("Le Bourg", None)
    merged = components_of(
        "BANFrance",
        {"properties": {"type": "street", "street": "Rue X", "oldcity": "Y"}},
    )
    assert (merged["locality"], merged["region"], merged["country_code"]) == (
        "Y",
        None,
        "FR",
    )


def test_banfrance_overseas_context() -> None:
    found = components_of(
        "BANFrance",
        {"properties": {"type": "municipality", "context": "971, Guadeloupe"}},
    )
    assert (found["subregion"], found["region"]) == ("Guadeloupe", "Guadeloupe")
    if iso.has_pycountry():
        assert found["region_code"] == "FR-971"


def test_banfrance_without_properties() -> None:
    assert components_of("BANFrance", {"type": "Feature"})["country_code"] is None


@pytest.mark.parametrize(
    ("parts", "street"),
    [
        ({"streetName": "Douglas", "streetType": "St"}, "Douglas St"),
        (
            {
                "streetName": "4th",
                "streetType": "Ave",
                "streetDirection": "W",
                "isStreetDirectionPrefix": "true",
            },
            "W 4th Ave",
        ),
        (
            {
                "streetName": "Main",
                "streetType": "Hwy",
                "isStreetTypePrefix": "true",
                "streetDirection": "N",
                "streetQualifier": "Diversion",
            },
            "Hwy Main N Diversion",
        ),
        ({"streetName": ""}, None),
    ],
)
def test_databc_street(parts: dict[str, str], street: str | None) -> None:
    assert components_of("DataBC", parts)["street"] == street


def test_databc_civic_number_suffix_and_codes() -> None:
    found = components_of(
        "DataBC",
        {"civicNumber": 12, "civicNumberSuffix": "A", "provinceCode": "BC"},
    )
    assert (found["house_number"], found["country_code"]) == ("12A", "CA")
    assert components_of("DataBC", {"score": 1})["country_code"] is None
