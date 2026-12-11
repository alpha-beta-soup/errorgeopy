"""Precision, match confidence and address components for Geocode.earth,
OpenCage, HERE, Mapbox, Geocodio, the Base Adresse Nationale (BANFrance) and
the BC Address Geocoder (DataBC), against responses recorded from the live
services in December 2026 through geopy 2.5.

Each response is trimmed to the fields the mappings read, so that no
provider's full result is stored here: several providers' terms restrict
storing their results. The queries were New Zealand and United States
addresses, streets, suburbs, regions and points of interest, forward and
reverse, and for the two regional geocoders French and British Columbian
addresses, streets and towns (DataBC, through geopy, has no reverse).
"""

from __future__ import annotations

from typing import Any

import pytest

from errorgeopy import Precision
from errorgeopy.components import components_of
from errorgeopy.confidence import confidence_of
from errorgeopy.precision import precision_of

# (service, what it is, trimmed raw response, precision, confidence, components)
RECORDED: list[tuple[str, str, dict[str, Any], str, float | None, dict[str, str]]] = [
    (
        "GeocodeEarth",
        "NZ address",
        {
            "properties": {
                "layer": "address",
                "match_type": "exact",
                "accuracy": "point",
                "confidence": 1,
                "housenumber": "1",
                "street": "Queen Street",
                "locality": "Auckland Central",
                "localadmin": "Auckland",
                "county": "Auckland",
                "region": "Auckland Region",
                "postalcode": "1010",
                "country": "New Zealand",
                "country_code": "NZ",
            }
        },
        "POINT",
        1.0,
        {
            "house_number": "1",
            "street": "Queen Street",
            "locality": "Auckland Central",
            "city": "Auckland",
            "region": "Auckland Region",
            "postcode": "1010",
            "country": "New Zealand",
        },
    ),
    (
        "GeocodeEarth",
        "NZ street",
        {
            "properties": {
                "layer": "street",
                "match_type": "exact",
                "accuracy": "centroid",
                "confidence": 1,
                "street": "High Street",
                "locality": "Hutt Central",
                "localadmin": "Lower Hutt",
                "county": "Lower Hutt",
                "region": "Wellington Region",
                "country": "New Zealand",
                "country_code": "NZ",
            }
        },
        "STREET",
        1.0,
        {
            "street": "High Street",
            "locality": "Hutt Central",
            "city": "Lower Hutt",
            "region": "Wellington Region",
            "country": "New Zealand",
        },
    ),
    (
        "GeocodeEarth",
        "NZ suburb",
        {
            "properties": {
                "layer": "locality",
                "match_type": "exact",
                "accuracy": "centroid",
                "confidence": 1,
                "locality": "Petone",
                "localadmin": "Lower Hutt",
                "county": "Lower Hutt",
                "region": "Wellington Region",
                "country": "New Zealand",
                "country_code": "NZ",
            }
        },
        "LOCALITY",
        1.0,
        {
            "locality": "Petone",
            "city": "Lower Hutt",
            "region": "Wellington Region",
            "country": "New Zealand",
        },
    ),
    (
        "GeocodeEarth",
        "NZ region",
        {
            "properties": {
                "layer": "region",
                "match_type": "exact",
                "accuracy": "centroid",
                "confidence": 1,
                "region": "Wellington Region",
                "country": "New Zealand",
                "country_code": "NZ",
            }
        },
        "REGION",
        1.0,
        {"region": "Wellington Region", "country": "New Zealand"},
    ),
    (
        "GeocodeEarth",
        "US address",
        {
            "properties": {
                "layer": "address",
                "match_type": "exact",
                "accuracy": "point",
                "confidence": 1,
                "housenumber": "1600",
                "street": "Pennsylvania Avenue NW",
                "neighbourhood": "White House Grounds",
                "locality": "Washington",
                "county": "District of Columbia",
                "region": "District of Columbia",
                "postalcode": "20500",
                "country": "United States",
                "country_code": "US",
            }
        },
        "POINT",
        1.0,
        {
            "house_number": "1600",
            "street": "Pennsylvania Avenue NW",
            "locality": "White House Grounds",
            "city": "Washington",
            "region": "District of Columbia",
            "postcode": "20500",
            "country": "United States",
        },
    ),
    (
        "GeocodeEarth",
        "US neighbourhood, fallback",
        {
            "properties": {
                "layer": "neighbourhood",
                "match_type": "fallback",
                "accuracy": "centroid",
                "confidence": 0.6,
                "neighbourhood": "Old Dominion",
                "locality": "Arlington",
                "county": "Arlington County",
                "region": "Virginia",
                "country": "United States",
                "country_code": "US",
            }
        },
        "LOCALITY",
        0.6,
        {
            "locality": "Old Dominion",
            "city": "Arlington",
            "region": "Virginia",
            "country": "United States",
        },
    ),
    (
        "GeocodeEarth",
        "US venue",
        {
            "properties": {
                "layer": "venue",
                "match_type": "exact",
                "accuracy": "point",
                "confidence": 1,
                "housenumber": "1912",
                "street": "Pike Place",
                "neighbourhood": "Pike Place Market",
                "locality": "Seattle",
                "county": "King County",
                "region": "Washington",
                "postalcode": "98101",
                "country": "United States",
                "country_code": "US",
            }
        },
        "POINT",
        1.0,
        {
            "house_number": "1912",
            "street": "Pike Place",
            "locality": "Pike Place Market",
            "city": "Seattle",
            "region": "Washington",
            "postcode": "98101",
            "country": "United States",
        },
    ),
    (
        "GeocodeEarth",
        "NZ reverse",
        {
            "properties": {
                "layer": "address",
                "accuracy": "point",
                "confidence": 0.9,
                "housenumber": "2A",
                "street": "Tory Street",
                "locality": "Petone",
                "localadmin": "Lower Hutt",
                "county": "Lower Hutt",
                "region": "Wellington Region",
                "country": "New Zealand",
                "country_code": "NZ",
            }
        },
        "POINT",
        0.9,
        {
            "house_number": "2A",
            "street": "Tory Street",
            "locality": "Petone",
            "city": "Lower Hutt",
            "region": "Wellington Region",
            "country": "New Zealand",
        },
    ),
    (
        "OpenCage",
        "NZ building",
        {
            "confidence": 10,
            "components": {
                "_type": "building",
                "_category": "building",
                "house_number": "1",
                "road": "Queen Street",
                "suburb": "City Centre",
                "neighbourhood": "Downtown",
                "quarter": "Wynyard Quarter",
                "city": "Auckland",
                "state": "Auckland",
                "postcode": "1010",
                "country": "New Zealand",
            },
        },
        "POINT",
        1.0,
        {
            "house_number": "1",
            "street": "Queen Street",
            "locality": "City Centre",
            "city": "Auckland",
            "region": "Auckland",
            "postcode": "1010",
            "country": "New Zealand",
        },
    ),
    (
        "OpenCage",
        "NZ shop",
        {
            "confidence": 9,
            "components": {
                "_type": "shop",
                "_category": "commerce",
                "house_number": "1",
                "road": "Queen Street",
                "city": "Rodney",
                "town": "Warkworth",
                "state": "Auckland",
                "postcode": "0910",
                "country": "New Zealand",
            },
        },
        "POINT",
        0.9,
        {
            "house_number": "1",
            "street": "Queen Street",
            "city": "Rodney",
            "region": "Auckland",
            "postcode": "0910",
            "country": "New Zealand",
        },
    ),
    (
        "OpenCage",
        "NZ road",
        {
            "confidence": 9,
            "components": {
                "_type": "road",
                "_category": "road",
                "road": "High Street",
                "suburb": "Avalon",
                "quarter": "Wingate",
                "city": "Lower Hutt",
                "state": "Wellington",
                "postcode": "5011",
                "country": "New Zealand",
            },
        },
        "STREET",
        0.9,
        {
            "street": "High Street",
            "locality": "Avalon",
            "city": "Lower Hutt",
            "region": "Wellington",
            "postcode": "5011",
            "country": "New Zealand",
        },
    ),
    (
        "OpenCage",
        "NZ neighbourhood",
        {
            "confidence": 7,
            "components": {
                "_type": "neighbourhood",
                "_category": "place",
                "suburb": "Petone",
                "city": "Lower Hutt",
                "state": "Wellington",
                "country": "New Zealand",
            },
        },
        "LOCALITY",
        0.7,
        {
            "locality": "Petone",
            "city": "Lower Hutt",
            "region": "Wellington",
            "country": "New Zealand",
        },
    ),
    (
        "OpenCage",
        "NZ state",
        {
            "confidence": 1,
            "components": {
                "_type": "state",
                "_category": "place",
                "state": "Wellington",
                "country": "New Zealand",
            },
        },
        "REGION",
        0.1,
        {"region": "Wellington", "country": "New Zealand"},
    ),
    (
        "OpenCage",
        "US postcode",
        {
            "confidence": 7,
            "components": {
                "_type": "postcode",
                "_category": "postcode",
                "state": "District of Columbia",
                "postcode": "20500",
                "country": "United States of America",
            },
        },
        "LOCALITY",
        0.7,
        {
            "region": "District of Columbia",
            "postcode": "20500",
            "country": "United States of America",
        },
    ),
    (
        "OpenCage",
        "US county",
        {
            "confidence": 6,
            "components": {
                "_type": "county",
                "_category": "place",
                "state": "Virginia",
                "country": "United States of America",
            },
        },
        "REGION",
        0.6,
        {"region": "Virginia", "country": "United States of America"},
    ),
    (
        "OpenCage",
        "NZ reverse",
        {
            "confidence": 10,
            "components": {
                "_type": "building",
                "_category": "building",
                "house_number": "2A",
                "road": "Tory Street",
                "suburb": "Petone",
                "city": "Lower Hutt",
                "state": "Wellington",
                "postcode": "5012",
                "country": "New Zealand",
            },
        },
        "POINT",
        1.0,
        {
            "house_number": "2A",
            "street": "Tory Street",
            "locality": "Petone",
            "city": "Lower Hutt",
            "region": "Wellington",
            "postcode": "5012",
            "country": "New Zealand",
        },
    ),
    (
        "HereV7",
        "NZ house number",
        {
            "resultType": "houseNumber",
            "houseNumberType": "PA",
            "scoring": {"queryScore": 1.0},
            "address": {
                "houseNumber": "1",
                "street": "Queen St",
                "district": "Auckland Central",
                "city": "Auckland",
                "state": "Auckland",
                "county": "Auckland City",
                "postalCode": "1010",
                "countryName": "New Zealand",
            },
        },
        "POINT",
        1.0,
        {
            "house_number": "1",
            "street": "Queen St",
            "locality": "Auckland Central",
            "city": "Auckland",
            "region": "Auckland",
            "postcode": "1010",
            "country": "New Zealand",
        },
    ),
    (
        "HereV7",
        "NZ street",
        {
            "resultType": "street",
            "scoring": {"queryScore": 1.0},
            "address": {
                "street": "High St",
                "district": "Hutt Central",
                "city": "Lower Hutt",
                "state": "Wellington",
                "county": "Lower Hutt City",
                "postalCode": "5010",
                "countryName": "New Zealand",
            },
        },
        "STREET",
        1.0,
        {
            "street": "High St",
            "locality": "Hutt Central",
            "city": "Lower Hutt",
            "region": "Wellington",
            "postcode": "5010",
            "country": "New Zealand",
        },
    ),
    (
        "HereV7",
        "NZ locality",
        {
            "resultType": "locality",
            "scoring": {"queryScore": 1.0},
            "address": {
                "district": "Petone",
                "city": "Lower Hutt",
                "state": "Wellington",
                "county": "Lower Hutt City",
                "postalCode": "5012",
                "countryName": "New Zealand",
            },
        },
        "LOCALITY",
        1.0,
        {
            "locality": "Petone",
            "city": "Lower Hutt",
            "region": "Wellington",
            "postcode": "5012",
            "country": "New Zealand",
        },
    ),
    (
        "HereV7",
        "US place",
        {
            "resultType": "place",
            "scoring": {"queryScore": 1.0},
            "address": {
                "houseNumber": "2622",
                "street": "California Ave SW",
                "district": "North Admiral",
                "city": "Seattle",
                "state": "Washington",
                "county": "King",
                "postalCode": "98116-2459",
                "countryName": "United States",
            },
        },
        "POINT",
        1.0,
        {
            "house_number": "2622",
            "street": "California Ave SW",
            "locality": "North Admiral",
            "city": "Seattle",
            "region": "Washington",
            "postcode": "98116-2459",
            "country": "United States",
        },
    ),
    (
        "HereV7",
        "NZ reverse, unscored",
        {
            "resultType": "houseNumber",
            "houseNumberType": "PA",
            "address": {
                "houseNumber": "2A",
                "street": "Tory St",
                "district": "Petone",
                "city": "Lower Hutt",
                "state": "Wellington",
                "county": "Lower Hutt City",
                "postalCode": "5012",
                "countryName": "New Zealand",
            },
        },
        "POINT",
        None,
        {
            "house_number": "2A",
            "street": "Tory St",
            "locality": "Petone",
            "city": "Lower Hutt",
            "region": "Wellington",
            "postcode": "5012",
            "country": "New Zealand",
        },
    ),
    (
        "MapBox",
        "NZ rooftop",
        {
            "place_type": ["address"],
            "relevance": 1,
            "address": "1",
            "text": "Queen Street",
            "properties": {"accuracy": "rooftop"},
            "context": [
                {"id": "postcode.741037", "text": "0627"},
                {"id": "locality.22276781", "text": "Northcote Point"},
                {"id": "place.92333", "text": "Auckland"},
                {"id": "region.124077", "text": "Auckland"},
                {"id": "country.8877", "text": "New Zealand"},
            ],
        },
        "POINT",
        1.0,
        {
            "house_number": "1",
            "street": "Queen Street",
            "locality": "Northcote Point",
            "city": "Auckland",
            "region": "Auckland",
            "postcode": "0627",
            "country": "New Zealand",
        },
    ),
    (
        "MapBox",
        "NZ interpolated",
        {
            "place_type": ["address"],
            "relevance": 0.7683359555037059,
            "address": "1",
            "text": "Queen Street",
            "properties": {"accuracy": "interpolated"},
            "context": [
                {"id": "postcode.1248941", "text": "1062"},
                {"id": "locality.24341165", "text": "Ōtāhuhu"},
                {"id": "place.92333", "text": "Auckland"},
                {"id": "region.124077", "text": "Auckland"},
                {"id": "country.8877", "text": "New Zealand"},
            ],
        },
        "INTERPOLATED",
        0.7683359555037059,
        {
            "house_number": "1",
            "street": "Queen Street",
            "locality": "Ōtāhuhu",
            "city": "Auckland",
            "region": "Auckland",
            "postcode": "1062",
            "country": "New Zealand",
        },
    ),
    (
        "MapBox",
        "NZ street",
        {
            "place_type": ["address"],
            "relevance": 1,
            "text": "High Street",
            "properties": {"accuracy": "street"},
            "context": [
                {"id": "postcode.5443245", "text": "5011"},
                {"id": "locality.1559213", "text": "Avalon"},
                {"id": "place.944301", "text": "Lower Hutt"},
                {"id": "region.132269", "text": "Wellington"},
                {"id": "country.8877", "text": "New Zealand"},
            ],
        },
        "STREET",
        1.0,
        {
            "street": "High Street",
            "locality": "Avalon",
            "city": "Lower Hutt",
            "region": "Wellington",
            "postcode": "5011",
            "country": "New Zealand",
        },
    ),
    (
        "MapBox",
        "NZ locality",
        {
            "place_type": ["locality"],
            "relevance": 1,
            "text": "Petone",
            "context": [
                {"id": "place.944301", "text": "Lower Hutt"},
                {"id": "region.132269", "text": "Wellington"},
                {"id": "country.8877", "text": "New Zealand"},
            ],
        },
        "LOCALITY",
        1.0,
        {
            "locality": "Petone",
            "city": "Lower Hutt",
            "region": "Wellington",
            "country": "New Zealand",
        },
    ),
    (
        "MapBox",
        "NZ region",
        {
            "place_type": ["region"],
            "relevance": 0.98,
            "text": "Wellington",
            "context": [{"id": "country.8877", "text": "New Zealand"}],
        },
        "REGION",
        0.98,
        {"region": "Wellington", "country": "New Zealand"},
    ),
    (
        "MapBox",
        "NZ place",
        {
            "place_type": ["place"],
            "relevance": 1,
            "text": "Lower Hutt",
            "context": [
                {"id": "region.132269", "text": "Wellington"},
                {"id": "country.8877", "text": "New Zealand"},
            ],
        },
        "LOCALITY",
        1.0,
        {"city": "Lower Hutt", "region": "Wellington", "country": "New Zealand"},
    ),
    (
        "MapBox",
        "NZ postcode",
        {
            "place_type": ["postcode"],
            "relevance": 1,
            "text": "5012",
            "context": [
                {"id": "locality.26765997", "text": "Petone"},
                {"id": "place.944301", "text": "Lower Hutt"},
                {"id": "region.132269", "text": "Wellington"},
                {"id": "country.8877", "text": "New Zealand"},
            ],
        },
        "LOCALITY",
        1.0,
        {
            "locality": "Petone",
            "city": "Lower Hutt",
            "region": "Wellington",
            "postcode": "5012",
            "country": "New Zealand",
        },
    ),
    (
        "MapBox",
        "US rooftop",
        {
            "place_type": ["address"],
            "relevance": 1,
            "address": "1600",
            "text": "Pennsylvania Avenue Northwest",
            "properties": {"accuracy": "rooftop"},
            "context": [
                {"id": "neighborhood.429993196", "text": "National Mall"},
                {"id": "postcode.425365228", "text": "20500"},
                {"id": "locality.748268268", "text": "Northwest"},
                {"id": "place.345549036", "text": "Washington"},
                {"id": "region.328940", "text": "District of Columbia"},
                {"id": "country.8940", "text": "United States"},
            ],
        },
        "POINT",
        1.0,
        {
            "house_number": "1600",
            "street": "Pennsylvania Avenue Northwest",
            "locality": "National Mall",
            "city": "Washington",
            "region": "District of Columbia",
            "postcode": "20500",
            "country": "United States",
        },
    ),
    (
        "Geocodio",
        "NZ rooftop",
        {
            "accuracy_type": "rooftop",
            "accuracy": 1,
            "address_components": {
                "number": "2A",
                "street": "Tory",
                "suffix": "St",
                "city": "Lower Hutt",
                "state": "WGN",
                "zip": "5012",
                "country": "NZ",
            },
        },
        "POINT",
        1.0,
        {
            "house_number": "2A",
            "street": "Tory St",
            "city": "Lower Hutt",
            "region": "WGN",
            "postcode": "5012",
            "country": "NZ",
        },
    ),
    (
        "Geocodio",
        "NZ place",
        {
            "accuracy_type": "place",
            "accuracy": 1,
            "address_components": {
                "city": "Wellington",
                "state": "WGN",
                "zip": "6011",
                "country": "NZ",
            },
        },
        "LOCALITY",
        1.0,
        {"city": "Wellington", "region": "WGN", "postcode": "6011", "country": "NZ"},
    ),
    (
        "Geocodio",
        "US rooftop",
        {
            "accuracy_type": "rooftop",
            "accuracy": 1,
            "address_components": {
                "number": "1600",
                "street": "Pennsylvania",
                "suffix": "Ave",
                "postdirectional": "NW",
                "city": "Washington",
                "state": "DC",
                "zip": "20500",
                "country": "US",
            },
        },
        "POINT",
        1.0,
        {
            "house_number": "1600",
            "street": "Pennsylvania Ave NW",
            "city": "Washington",
            "region": "DC",
            "postcode": "20500",
            "country": "US",
        },
    ),
    (
        "Geocodio",
        "US street centre",
        {
            "accuracy_type": "street_center",
            "accuracy": 1,
            "address_components": {
                "street": "Pennsylvania",
                "suffix": "Ave",
                "postdirectional": "NW",
                "city": "Washington",
                "state": "DC",
                "zip": "20004",
                "country": "US",
            },
        },
        "STREET",
        1.0,
        {
            "street": "Pennsylvania Ave NW",
            "city": "Washington",
            "region": "DC",
            "postcode": "20004",
            "country": "US",
        },
    ),
    (
        "Geocodio",
        "US place, weak match",
        {
            "accuracy_type": "place",
            "accuracy": 0.25,
            "address_components": {
                "city": "Keene",
                "state": "NH",
                "zip": "03431",
                "country": "US",
            },
        },
        "LOCALITY",
        0.25,
        {"city": "Keene", "region": "NH", "postcode": "03431", "country": "US"},
    ),
    (
        "BANFrance",
        "FR house number",
        {
            "properties": {
                "type": "housenumber",
                "score": 0.5963186713286713,
                "housenumber": "8",
                "street": "Boulevard du Port",
                "postcode": "80000",
                "city": "Amiens",
                "context": "80, Somme, Hauts-de-France",
                "depcode": "80",
            }
        },
        "POINT",
        0.5963186713286713,
        {
            "house_number": "8",
            "street": "Boulevard du Port",
            "city": "Amiens",
            "region": "Hauts-de-France",
            "postcode": "80000",
        },
    ),
    (
        "BANFrance",
        "FR street in an arrondissement",
        {
            "properties": {
                "type": "street",
                "score": 0.9605436363636363,
                "name": "Place de la Concorde",
                "street": "Place de la Concorde",
                "postcode": "75008",
                "city": "Paris",
                "district": "Paris 8e Arrondissement",
                "context": "75, Paris, Île-de-France",
                "depcode": "75",
            }
        },
        "STREET",
        0.9605436363636363,
        {
            "street": "Place de la Concorde",
            "locality": "Paris 8e Arrondissement",
            "city": "Paris",
            "region": "Île-de-France",
            "postcode": "75008",
        },
    ),
    (
        "BANFrance",
        "FR municipality",
        {
            "properties": {
                "type": "municipality",
                "score": 0.9639145454545454,
                "name": "Lyon",
                "postcode": "69001",
                "city": "Lyon",
                "municipality": "Lyon",
                "context": "69, Rhône, Auvergne-Rhône-Alpes",
                "depcode": "69",
            }
        },
        "LOCALITY",
        0.9639145454545454,
        {
            "city": "Lyon",
            "region": "Auvergne-Rhône-Alpes",
            "postcode": "69001",
        },
    ),
    (
        "BANFrance",
        "FR reverse, house number",
        {
            "properties": {
                "type": "housenumber",
                "score": 0.9888,
                "distance": 112,
                "housenumber": "9",
                "street": "Place de la Concorde",
                "postcode": "75001",
                "city": "Paris",
                "district": "Paris 1er Arrondissement",
                "context": "75, Paris, Île-de-France",
            }
        },
        "POINT",
        0.9888,
        {
            "house_number": "9",
            "street": "Place de la Concorde",
            "locality": "Paris 1er Arrondissement",
            "city": "Paris",
            "region": "Île-de-France",
            "postcode": "75001",
        },
    ),
    (
        "BANFrance",
        "FR reverse, street named only",
        {
            "properties": {
                "type": "street",
                "score": 0.9888,
                "distance": 112,
                "name": "Place de la Concorde",
                "postcode": "75001",
                "city": "Paris",
                "district": "Paris 1er Arrondissement",
                "context": "75, Paris, Île-de-France",
            }
        },
        "STREET",
        0.9888,
        {
            "street": "Place de la Concorde",
            "locality": "Paris 1er Arrondissement",
            "city": "Paris",
            "region": "Île-de-France",
            "postcode": "75001",
        },
    ),
    (
        "DataBC",
        "BC civic number",
        {
            "score": 100,
            "matchPrecision": "CIVIC_NUMBER",
            "precisionPoints": 100,
            "civicNumber": 1175,
            "civicNumberSuffix": "",
            "streetName": "Douglas",
            "streetType": "St",
            "isStreetTypePrefix": "false",
            "streetDirection": "",
            "isStreetDirectionPrefix": "false",
            "streetQualifier": "",
            "localityName": "Victoria",
            "provinceCode": "BC",
            "locationPositionalAccuracy": "high",
        },
        "POINT",
        1.0,
        {
            "house_number": "1175",
            "street": "Douglas St",
            "city": "Victoria",
            "region": "BC",
        },
    ),
    (
        "DataBC",
        "BC street, civic number not found",
        {
            "score": 77,
            "matchPrecision": "STREET",
            "precisionPoints": 78,
            "civicNumber": "",
            "streetName": "Douglas",
            "streetType": "St",
            "isStreetTypePrefix": "false",
            "streetDirection": "",
            "isStreetDirectionPrefix": "false",
            "streetQualifier": "",
            "localityName": "Victoria",
            "provinceCode": "BC",
            "locationPositionalAccuracy": "coarse",
        },
        "STREET",
        0.99,
        {"street": "Douglas St", "city": "Victoria", "region": "BC"},
    ),
    (
        "DataBC",
        "BC locality",
        {
            "score": 68,
            "matchPrecision": "LOCALITY",
            "precisionPoints": 68,
            "civicNumber": "",
            "streetName": "",
            "streetType": "",
            "localityName": "Victoria",
            "provinceCode": "BC",
            "locationPositionalAccuracy": "coarse",
        },
        "LOCALITY",
        1.0,
        {"city": "Victoria", "region": "BC"},
    ),
    (
        "DataBC",
        "BC street, locality missing",
        {
            "score": 67,
            "matchPrecision": "STREET",
            "precisionPoints": 78,
            "civicNumber": "",
            "streetName": "Victoria International Airport - YYJ",
            "streetType": "",
            "isStreetTypePrefix": "false",
            "streetDirection": "",
            "isStreetDirectionPrefix": "false",
            "streetQualifier": "",
            "localityName": "North Saanich",
            "provinceCode": "BC",
            "locationPositionalAccuracy": "coarse",
        },
        "STREET",
        0.89,
        {
            "street": "Victoria International Airport - YYJ",
            "city": "North Saanich",
            "region": "BC",
        },
    ),
]


@pytest.mark.parametrize(
    ("service", "raw", "precision", "confidence", "components"),
    [
        pytest.param(s, r, p, c, k, id=f"{s}: {label}")
        for s, label, r, p, c, k in RECORDED
    ],
)
def test_recorded(
    service: str,
    raw: dict[str, Any],
    precision: str,
    confidence: float | None,
    components: dict[str, str],
) -> None:
    assert precision_of(service, raw) is Precision[precision]
    assert confidence_of(service, raw) == (
        None if confidence is None else pytest.approx(confidence)
    )
    found = {
        k: v
        for k, v in components_of(service, raw).items()
        if v is not None and k not in CODES
    }
    assert found == components


CODES = ("region_code", "country_code", "subregion", "subregion_code")
"""Components checked in their own tables below rather than in RECORDED."""

# The subregion of each recorded response that has one: New Zealand
# territorial authorities, US counties and French departments.
RECORDED_SUBREGIONS: dict[str, str] = {
    "GeocodeEarth: NZ address": "Auckland",
    "GeocodeEarth: NZ street": "Lower Hutt",
    "GeocodeEarth: NZ suburb": "Lower Hutt",
    "GeocodeEarth: US address": "District of Columbia",
    "GeocodeEarth: US neighbourhood, fallback": "Arlington County",
    "GeocodeEarth: US venue": "King County",
    "GeocodeEarth: NZ reverse": "Lower Hutt",
    "HereV7: NZ house number": "Auckland City",
    "HereV7: NZ street": "Lower Hutt City",
    "HereV7: NZ locality": "Lower Hutt City",
    "HereV7: US place": "King",
    "HereV7: NZ reverse, unscored": "Lower Hutt City",
    "BANFrance: FR house number": "Somme",
    "BANFrance: FR street in an arrondissement": "Paris",
    "BANFrance: FR municipality": "Rhône",
    "BANFrance: FR reverse, house number": "Paris",
    "BANFrance: FR reverse, street named only": "Paris",
}

# The ISO subregion codes resolved (with pycountry) for those that have one:
# French departments, from the BAN's department code. Paris's "75" is not
# ISO (which has "FR-75C"), so it resolves to none.
RECORDED_SUBREGION_CODES: dict[str, str] = {
    "BANFrance: FR house number": "FR-80",
    "BANFrance: FR municipality": "FR-69",
}


@pytest.mark.parametrize(
    ("service", "raw", "subregion", "code"),
    [
        pytest.param(
            s,
            r,
            RECORDED_SUBREGIONS.get(f"{s}: {label}"),
            RECORDED_SUBREGION_CODES.get(f"{s}: {label}"),
            id=f"{s}: {label}",
        )
        for s, label, r, _p, _c, _k in RECORDED
    ],
)
def test_recorded_subregions(
    service: str, raw: dict[str, Any], subregion: str | None, code: str | None
) -> None:
    found = components_of(service, raw)
    assert found["subregion"] == subregion
    if code is not None:
        pytest.importorskip("pycountry")
    assert found["subregion_code"] == code


# ISO codes resolved for each recorded response (with pycountry), from the
# codes the provider sent or, where the trimmed response kept none, from the
# region and country names.
RECORDED_CODES: dict[str, tuple[str, str]] = {
    "GeocodeEarth: NZ address": ("NZ-AUK", "NZ"),
    "GeocodeEarth: NZ street": ("NZ-WGN", "NZ"),
    "GeocodeEarth: NZ suburb": ("NZ-WGN", "NZ"),
    "GeocodeEarth: NZ region": ("NZ-WGN", "NZ"),
    "GeocodeEarth: US address": ("US-DC", "US"),
    "GeocodeEarth: US neighbourhood, fallback": ("US-VA", "US"),
    "GeocodeEarth: US venue": ("US-WA", "US"),
    "GeocodeEarth: NZ reverse": ("NZ-WGN", "NZ"),
    "OpenCage: NZ building": ("NZ-AUK", "NZ"),
    "OpenCage: NZ shop": ("NZ-AUK", "NZ"),
    "OpenCage: NZ road": ("NZ-WGN", "NZ"),
    "OpenCage: NZ neighbourhood": ("NZ-WGN", "NZ"),
    "OpenCage: NZ state": ("NZ-WGN", "NZ"),
    "OpenCage: US postcode": ("US-DC", "US"),
    "OpenCage: US county": ("US-VA", "US"),
    "OpenCage: NZ reverse": ("NZ-WGN", "NZ"),
    "HereV7: NZ house number": ("NZ-AUK", "NZ"),
    "HereV7: NZ street": ("NZ-WGN", "NZ"),
    "HereV7: NZ locality": ("NZ-WGN", "NZ"),
    "HereV7: US place": ("US-WA", "US"),
    "HereV7: NZ reverse, unscored": ("NZ-WGN", "NZ"),
    "MapBox: NZ rooftop": ("NZ-AUK", "NZ"),
    "MapBox: NZ interpolated": ("NZ-AUK", "NZ"),
    "MapBox: NZ street": ("NZ-WGN", "NZ"),
    "MapBox: NZ locality": ("NZ-WGN", "NZ"),
    "MapBox: NZ region": ("NZ-WGN", "NZ"),
    "MapBox: NZ place": ("NZ-WGN", "NZ"),
    "MapBox: NZ postcode": ("NZ-WGN", "NZ"),
    "MapBox: US rooftop": ("US-DC", "US"),
    "Geocodio: NZ rooftop": ("NZ-WGN", "NZ"),
    "Geocodio: NZ place": ("NZ-WGN", "NZ"),
    "Geocodio: US rooftop": ("US-DC", "US"),
    "Geocodio: US street centre": ("US-DC", "US"),
    "Geocodio: US place, weak match": ("US-NH", "US"),
    "BANFrance: FR house number": ("FR-HDF", "FR"),
    "BANFrance: FR street in an arrondissement": ("FR-IDF", "FR"),
    "BANFrance: FR municipality": ("FR-ARA", "FR"),
    "BANFrance: FR reverse, house number": ("FR-IDF", "FR"),
    "BANFrance: FR reverse, street named only": ("FR-IDF", "FR"),
    "DataBC: BC civic number": ("CA-BC", "CA"),
    "DataBC: BC street, civic number not found": ("CA-BC", "CA"),
    "DataBC: BC locality": ("CA-BC", "CA"),
    "DataBC: BC street, locality missing": ("CA-BC", "CA"),
}


@pytest.mark.parametrize(
    ("service", "raw", "codes"),
    [
        pytest.param(s, r, RECORDED_CODES[f"{s}: {label}"], id=f"{s}: {label}")
        for s, label, r, _p, _c, _k in RECORDED
    ],
)
def test_recorded_codes(
    service: str, raw: dict[str, Any], codes: tuple[str, str]
) -> None:
    pytest.importorskip("pycountry")
    found = components_of(service, raw)
    assert (found["region_code"], found["country_code"]) == codes


def test_every_recorded_provider() -> None:
    assert {s for s, *_ in RECORDED} == {
        "GeocodeEarth",
        "OpenCage",
        "HereV7",
        "MapBox",
        "Geocodio",
        "BANFrance",
        "DataBC",
    }


# Geocode.earth's suburb and city across countries: reverse geocodes of a
# known suburb in each, trimmed to the hierarchy properties.
PELIAS_PLACES: list[tuple[str, dict[str, str], str | None, str | None]] = [
    (
        "NZ suburb",
        {
            "country_code": "NZ",
            "locality": "Petone",
            "localadmin": "Lower Hutt",
            "county": "Lower Hutt",
        },
        "Petone",
        "Lower Hutt",
    ),
    (
        "NZ town",
        {
            "country_code": "NZ",
            "locality": "Blenheim",
            "localadmin": "Blenheim",
            "county": "Marlborough",
        },
        None,
        "Blenheim",
    ),
    (
        "AU metro suburb",
        {
            "country_code": "AU",
            "locality": "Newtown",
            "localadmin": "Newtown",
            "county": "Marrickville",
            "macrocounty": "Sydney",
        },
        "Newtown",
        "Sydney",
    ),
    (
        "AU regional suburb",
        {
            "country_code": "AU",
            "locality": "Wendouree",
            "localadmin": "Wendouree",
            "county": "Ballarat",
        },
        "Wendouree",
        "Ballarat",
    ),
    (
        "AU suburb without a city",
        {"country_code": "AU", "locality": "Sandy Bay"},
        "Sandy Bay",
        None,
    ),
    (
        "US neighbourhood",
        {
            "country_code": "US",
            "neighbourhood": "Capitol Hill",
            "locality": "Seattle",
            "county": "King County",
        },
        "Capitol Hill",
        "Seattle",
    ),
    (
        "US borough",
        {
            "country_code": "US",
            "neighbourhood": "Park Slope",
            "borough": "Brooklyn",
            "locality": "New York",
            "county": "Kings County",
        },
        "Park Slope",
        "New York",
    ),
    (
        "US township",
        {
            "country_code": "US",
            "locality": "Arlington",
            "localadmin": "Arlington Township",
        },
        "Arlington Township",
        "Arlington",
    ),
    (
        "GB",
        {
            "country_code": "GB",
            "neighbourhood": "Camden Town",
            "borough": "Camden",
            "locality": "London",
            "county": "Lambeth",
            "macrocounty": "Greater London",
        },
        "Camden Town",
        "London",
    ),
    (
        "DE",
        {
            "country_code": "DE",
            "neighbourhood": "Kreuzberg",
            "borough": "Friedrichshain-Kreuzberg",
            "locality": "Berlin",
            "localadmin": "Berlin",
        },
        "Kreuzberg",
        "Berlin",
    ),
    (
        "JP",
        {
            "country_code": "JP",
            "borough": "Shibuya",
            "locality": "Tokyo",
            "county": "Shibuya",
        },
        "Shibuya",
        "Tokyo",
    ),
    (
        "ZA",
        {
            "country_code": "ZA",
            "neighbourhood": "Sea Point",
            "locality": "Cape Town",
            "localadmin": "City of Cape Town",
            "county": "City of Cape Town",
        },
        "Sea Point",
        "Cape Town",
    ),
]


@pytest.mark.parametrize(
    ("properties", "suburb", "city"),
    [pytest.param(p, s, c, id=label) for label, p, s, c in PELIAS_PLACES],
)
def test_geocode_earth_suburb_and_city_by_country(
    properties: dict[str, str], suburb: str | None, city: str | None
) -> None:
    found = components_of("GeocodeEarth", {"properties": properties})
    assert (found["locality"], found["city"]) == (suburb, city)
