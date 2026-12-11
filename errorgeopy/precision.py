"""Match precision: how precisely a geocoding provider claims to have located
a query, normalised across providers to the :class:`Precision` scale.

Every provider reports this differently (ArcGIS ``Addr_type``, Google
``location_type``, Nominatim ``place_rank``, Photon ``type``, and so on) and
some only when asked. Here each provider's raw response is reduced to one of
a handful of ordered levels, so that, for example, suburb-level matches can be
dropped before measuring how far apart the providers' answers are::

    result.at_least(Precision.STREET).mbc_radius

Mappings for Nominatim, Photon, ArcGIS, Geocode.earth (and so Pelias),
OpenCage, HERE, MapBox, Geocodio, BANFrance and DataBC are exercised against
responses recorded from the live services; GoogleV3's follows its
documentation.
Any other provider, and any response a mapping cannot read, is
:attr:`Precision.UNKNOWN`. Register your own with :func:`register_precision`.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import IntEnum
from typing import Any, Callable

from errorgeopy._utils import nested as _get


class Precision(IntEnum):
    """How precisely a candidate locates the query, from least to most
    precise. Members compare as integers, so ``candidate.precision >=
    Precision.STREET`` reads as "at least street level".
    """

    UNKNOWN = 0
    """The provider did not say, or errorgeopy cannot read what it said."""
    REGION = 1
    """A county, state, country or similar administrative area."""
    LOCALITY = 2
    """A city, town, suburb, neighbourhood or postcode."""
    STREET = 3
    """A whole street, or a street intersection."""
    INTERPOLATED = 4
    """A street address placed along a street segment by interpolating the
    house number, typically within tens of metres of the true position."""
    POINT = 5
    """A rooftop, parcel, building or point of interest: the provider claims
    the exact position."""

    def __str__(self) -> str:
        return self.name.lower()


TYPICAL_RADII: Mapping[Precision, float] = {
    Precision.POINT: 10.0,
    Precision.INTERPOLATED: 50.0,
    Precision.STREET: 500.0,
    Precision.LOCALITY: 2500.0,
    Precision.REGION: 50000.0,
}
"""A rough radius in metres within which an answer of each precision lies,
used as the least radius an answer claims, and the whole of it when its
provider sent no bounding box: a rooftop to within 10 m,
an interpolated address 50 m, a street 500 m, a suburb or town 2.5 km and a
region 50 km. A rule of thumb, not a measurement; pass your own to
:meth:`~errorgeopy.CandidateCollection.claimed_radii`. ``UNKNOWN`` has
none."""

PrecisionFunction = Callable[[Any], Precision]
"""A function from a provider's raw response (as parsed by geopy) to a
:class:`Precision`. It must not raise for responses it does not understand."""

_REGISTRY: dict[str, PrecisionFunction] = {}


def register_precision(service: str, func: PrecisionFunction) -> None:
    """Registers ``func`` to read the precision of responses from the geopy
    geocoder class named ``service`` (for example ``"Nominatim"``),
    replacing any existing mapping."""
    _REGISTRY[service] = func


def precision_of(service: str, raw: Any) -> Precision:
    """The :class:`Precision` of a raw response from the geopy geocoder
    class named ``service``; :attr:`Precision.UNKNOWN` if no mapping is
    registered for that service or the response is unreadable."""
    func = _REGISTRY.get(service)
    if func is None or not isinstance(raw, Mapping):
        return Precision.UNKNOWN
    return func(raw)


def registered_services() -> list[str]:
    """The geopy geocoder class names with a registered precision mapping."""
    return sorted(_REGISTRY)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _lookup(table: Mapping[str, Precision], value: Any) -> Precision:
    return (
        table.get(str(value), Precision.UNKNOWN)
        if value is not None
        else (Precision.UNKNOWN)
    )


_POINT_OSM_CLASSES = frozenset(
    {
        "building",
        "amenity",
        "shop",
        "tourism",
        "leisure",
        "office",
        "craft",
        "historic",
        "aeroway",
        "railway",
        "emergency",
        "healthcare",
        "man_made",
        "club",
    }
)
_LOCALITY_OSM_TYPES = frozenset(
    {
        "city",
        "town",
        "village",
        "hamlet",
        "suburb",
        "quarter",
        "neighbourhood",
        "city_district",
        "borough",
        "municipality",
        "postcode",
        "locality",
        "isolated_dwelling",
        "farm",
        "island",
    }
)
_REGION_OSM_TYPES = frozenset(
    {
        "country",
        "state",
        "region",
        "province",
        "county",
        "district",
        "state_district",
        "administrative",
        "continent",
        "sea",
        "ocean",
    }
)


def _from_osm_tags(osm_class: Any, osm_type: Any) -> Precision:
    """Precision from an OSM ``class`` (key) and ``type`` (value) pair, as
    reported by Nominatim and Photon."""
    if osm_type in ("house", "houses", "building"):
        return Precision.POINT
    if osm_class == "highway":
        return Precision.STREET
    if osm_class in _POINT_OSM_CLASSES:
        return Precision.POINT
    if osm_type in _LOCALITY_OSM_TYPES:
        return Precision.LOCALITY
    if osm_type in _REGION_OSM_TYPES or osm_class == "boundary":
        return Precision.REGION
    if osm_class == "place":
        return Precision.LOCALITY
    return Precision.UNKNOWN


# --------------------------------------------------------------------------- #
# Providers exercised against recorded responses
# --------------------------------------------------------------------------- #


def nominatim(raw: Any) -> Precision:
    """Nominatim (and the Nominatim-based OpenMapQuest and PickPoint): by
    ``place_rank`` where present (30 is a house or point of interest, 28 an
    interpolated house number, 26 and 27 streets, 14 to 25 localities and
    postcodes, lower ranks administrative areas), else by OSM ``class`` and
    ``type``."""
    rank = _get(raw, "place_rank")
    if isinstance(rank, (int, float, str)):
        try:
            rank = int(rank)
        except ValueError:
            rank = None
    else:
        rank = None
    if rank is not None:
        if rank >= 29:
            return Precision.POINT
        if rank == 28:
            return Precision.INTERPOLATED
        if rank >= 26:
            return Precision.STREET
        if rank >= 14:
            return Precision.LOCALITY
        if rank >= 1:
            return Precision.REGION
    return _from_osm_tags(_get(raw, "class"), _get(raw, "type"))


_PHOTON_TYPES = {
    "house": Precision.POINT,
    "street": Precision.STREET,
    "locality": Precision.LOCALITY,
    "district": Precision.LOCALITY,
    "city": Precision.LOCALITY,
    "postcode": Precision.LOCALITY,
    "county": Precision.REGION,
    "state": Precision.REGION,
    "country": Precision.REGION,
}


def photon(raw: Any) -> Precision:
    """Photon: by the feature's ``type`` (house, street, locality, district,
    city, county, state, country), falling back to its OSM key and value."""
    properties = _get(raw, "properties")
    precision = _lookup(_PHOTON_TYPES, _get(properties, "type"))
    if precision is Precision.UNKNOWN:
        precision = _from_osm_tags(
            _get(properties, "osm_key"), _get(properties, "osm_value")
        )
    return precision


_ARCGIS_ADDR_TYPES = {
    "PointAddress": Precision.POINT,
    "Subaddress": Precision.POINT,
    "POI": Precision.POINT,
    "BuildingName": Precision.POINT,
    "Parcel": Precision.POINT,
    "StreetAddress": Precision.INTERPOLATED,
    "StreetAddressExt": Precision.INTERPOLATED,
    "StreetInt": Precision.STREET,
    "DistanceMarker": Precision.INTERPOLATED,
    "StreetName": Precision.STREET,
    "StreetMidBlock": Precision.STREET,
    "Locality": Precision.LOCALITY,
    "Neighborhood": Precision.LOCALITY,
    "Block": Precision.LOCALITY,
    "Sector": Precision.LOCALITY,
    "Postal": Precision.LOCALITY,
    "PostalExt": Precision.LOCALITY,
    "PostalLoc": Precision.LOCALITY,
    "Zone": Precision.LOCALITY,
}
_ARCGIS_REGION_TYPES = frozenset(
    {"Country", "Territory", "State or Province", "County", "Region"}
)


def arcgis(raw: Any) -> Precision:
    """ArcGIS: by ``Addr_type``, read from ``attributes`` (forward geocoding,
    which only includes it when ``out_fields`` asks for it, as
    :class:`~errorgeopy.GeocoderPool` does by default), from ``address`` or
    from the top level (reverse geocoding, whose response geopy flattens).
    A ``Locality`` whose ``Type`` is a country, state, county or region is
    :attr:`Precision.REGION`."""
    attributes: Any = raw
    for candidate in (_get(raw, "attributes"), _get(raw, "address")):
        if isinstance(candidate, Mapping) and "Addr_type" in candidate:
            attributes = candidate
            break
    addr_type = _get(attributes, "Addr_type")
    if addr_type == "Locality" and _get(attributes, "Type") in _ARCGIS_REGION_TYPES:
        return Precision.REGION
    return _lookup(_ARCGIS_ADDR_TYPES, addr_type)


_GOOGLE_POINT_TYPES = frozenset(
    {
        "street_address",
        "premise",
        "subpremise",
        "establishment",
        "point_of_interest",
        "airport",
        "park",
        "natural_feature",
        "plus_code",
    }
)
_GOOGLE_STREET_TYPES = frozenset({"route", "intersection"})
_GOOGLE_LOCALITY_TYPES = frozenset(
    {
        "locality",
        "sublocality",
        "sublocality_level_1",
        "sublocality_level_2",
        "neighborhood",
        "postal_code",
        "postal_code_prefix",
        "postal_town",
        "colloquial_area",
        "ward",
    }
)
_GOOGLE_REGION_TYPES = frozenset(
    {
        "country",
        "administrative_area_level_1",
        "administrative_area_level_2",
        "administrative_area_level_3",
        "administrative_area_level_4",
        "administrative_area_level_5",
        "continent",
    }
)


def googlev3(raw: Any) -> Precision:
    """Google: ``ROOFTOP`` and ``RANGE_INTERPOLATED`` location types map
    directly; ``GEOMETRIC_CENTER`` and ``APPROXIMATE`` are resolved by the
    result's ``types``."""
    location_type = _get(raw, "geometry", "location_type")
    if location_type == "ROOFTOP":
        return Precision.POINT
    if location_type == "RANGE_INTERPOLATED":
        return Precision.INTERPOLATED
    types = _get(raw, "types")
    types = set(types) if isinstance(types, (list, tuple)) else set()
    if types & _GOOGLE_STREET_TYPES:
        return Precision.STREET
    if types & _GOOGLE_POINT_TYPES:
        return Precision.POINT
    if types & _GOOGLE_LOCALITY_TYPES:
        return Precision.LOCALITY
    if types & _GOOGLE_REGION_TYPES:
        return Precision.REGION
    if location_type == "APPROXIMATE":
        return Precision.LOCALITY
    return Precision.UNKNOWN


# --------------------------------------------------------------------------- #
# Providers mapped from documentation, checked against recorded responses
# --------------------------------------------------------------------------- #

_PELIAS_LAYERS = {
    "venue": Precision.POINT,
    "address": Precision.POINT,
    "street": Precision.STREET,
    "intersection": Precision.STREET,
    "neighbourhood": Precision.LOCALITY,
    "macrohood": Precision.LOCALITY,
    "borough": Precision.LOCALITY,
    "locality": Precision.LOCALITY,
    "localadmin": Precision.LOCALITY,
    "postalcode": Precision.LOCALITY,
    "county": Precision.REGION,
    "macrocounty": Precision.REGION,
    "region": Precision.REGION,
    "macroregion": Precision.REGION,
    "dependency": Precision.REGION,
    "country": Precision.REGION,
    "continent": Precision.REGION,
    "ocean": Precision.REGION,
    "marinearea": Precision.REGION,
}


def pelias(raw: Any) -> Precision:
    """Pelias and Geocode.earth: by the feature's ``layer``; an address whose
    ``match_type`` is ``interpolated`` is :attr:`Precision.INTERPOLATED`."""
    properties = _get(raw, "properties")
    precision = _lookup(_PELIAS_LAYERS, _get(properties, "layer"))
    if precision is Precision.POINT and _get(properties, "match_type") == (
        "interpolated"
    ):
        return Precision.INTERPOLATED
    return precision


_OPENCAGE_TYPES = {
    "building": Precision.POINT,
    "house": Precision.POINT,
    "road": Precision.STREET,
    "street": Precision.STREET,
    "neighbourhood": Precision.LOCALITY,
    "suburb": Precision.LOCALITY,
    "quarter": Precision.LOCALITY,
    "hamlet": Precision.LOCALITY,
    "village": Precision.LOCALITY,
    "town": Precision.LOCALITY,
    "city": Precision.LOCALITY,
    "city_district": Precision.LOCALITY,
    "municipality": Precision.LOCALITY,
    "borough": Precision.LOCALITY,
    "postcode": Precision.LOCALITY,
    "island": Precision.LOCALITY,
    "county": Precision.REGION,
    "state_district": Precision.REGION,
    "state": Precision.REGION,
    "region": Precision.REGION,
    "country": Precision.REGION,
    "continent": Precision.REGION,
}


def opencage(raw: Any) -> Precision:
    """OpenCage: by ``components._type``; a result whose ``_category`` is not
    ``place`` (a shop, say) but whose type is unknown is a point."""
    components = _get(raw, "components")
    precision = _lookup(_OPENCAGE_TYPES, _get(components, "_type"))
    category = _get(components, "_category")
    if precision is Precision.UNKNOWN and category not in (None, "place", "unknown"):
        return Precision.POINT
    return precision


_HERE_RESULT_TYPES = {
    "place": Precision.POINT,
    "houseNumber": Precision.POINT,
    "street": Precision.STREET,
    "intersection": Precision.STREET,
    "addressBlock": Precision.LOCALITY,
    "locality": Precision.LOCALITY,
    "postalCodePoint": Precision.LOCALITY,
    "administrativeArea": Precision.REGION,
}


def here(raw: Any) -> Precision:
    """HERE (v7): by ``resultType``; an interpolated ``houseNumberType`` is
    :attr:`Precision.INTERPOLATED`."""
    precision = _lookup(_HERE_RESULT_TYPES, _get(raw, "resultType"))
    if _get(raw, "resultType") == "houseNumber" and _get(raw, "houseNumberType") == (
        "interpolated"
    ):
        return Precision.INTERPOLATED
    return precision


_MAPBOX_PLACE_TYPES = {
    "poi": Precision.POINT,
    "address": Precision.POINT,
    "neighborhood": Precision.LOCALITY,
    "locality": Precision.LOCALITY,
    "place": Precision.LOCALITY,
    "postcode": Precision.LOCALITY,
    "district": Precision.LOCALITY,
    "region": Precision.REGION,
    "country": Precision.REGION,
}
_MAPBOX_ACCURACY = {
    "rooftop": Precision.POINT,
    "parcel": Precision.POINT,
    "point": Precision.POINT,
    "interpolated": Precision.INTERPOLATED,
    "intersection": Precision.STREET,
    "street": Precision.STREET,
    "approximate": Precision.STREET,
}


def mapbox(raw: Any) -> Precision:
    """MapBox: by the first ``place_type``, refined for addresses by
    ``properties.accuracy``."""
    place_types = _get(raw, "place_type")
    first = (
        place_types[0]
        if isinstance(place_types, (list, tuple)) and place_types
        else None
    )
    precision = _lookup(_MAPBOX_PLACE_TYPES, first)
    if first == "address":
        refined = _lookup(_MAPBOX_ACCURACY, _get(raw, "properties", "accuracy"))
        if refined is not Precision.UNKNOWN:
            return refined
    return precision


_GEOCODIO_ACCURACY_TYPES = {
    "rooftop": Precision.POINT,
    "point": Precision.POINT,
    "range_interpolation": Precision.INTERPOLATED,
    "nearest_rooftop_match": Precision.INTERPOLATED,
    "intersection": Precision.STREET,
    "street_center": Precision.STREET,
    "place": Precision.LOCALITY,
    "county": Precision.REGION,
    "state": Precision.REGION,
}


def geocodio(raw: Any) -> Precision:
    """Geocodio: by ``accuracy_type``."""
    return _lookup(_GEOCODIO_ACCURACY_TYPES, _get(raw, "accuracy_type"))


_BAN_TYPES = {
    "housenumber": Precision.POINT,
    "street": Precision.STREET,
    "locality": Precision.LOCALITY,
    "municipality": Precision.LOCALITY,
}


def banfrance(raw: Any) -> Precision:
    """BANFrance (the Base Adresse Nationale): by the feature's
    ``properties.type``: a ``housenumber`` (an address the BAN positions
    itself, so a point), a ``street``, a ``locality`` (a *lieu-dit*, a named
    place within a commune) or a ``municipality`` (a commune)."""
    return _lookup(_BAN_TYPES, _get(raw, "properties", "type"))


_DATABC_MATCH_PRECISIONS = {
    "OCCUPANT": Precision.POINT,
    "SITE": Precision.POINT,
    "UNIT": Precision.POINT,
    "CIVIC_NUMBER": Precision.POINT,
    "BLOCK": Precision.INTERPOLATED,
    "INTERSECTION": Precision.STREET,
    "STREET": Precision.STREET,
    "LOCALITY": Precision.LOCALITY,
    "PROVINCE": Precision.REGION,
}


def databc(raw: Any) -> Precision:
    """DataBC (the BC Address Geocoder): by ``matchPrecision``. A ``BLOCK``
    match (the civic number falls within a block's known address range) is
    :attr:`Precision.INTERPOLATED`, as is a civic number, unit, site or
    occupant whose ``locationPositionalAccuracy`` is ``low`` ("interpolated
    along a block face address range", in the geocoder's glossary). geopy
    passes the feature's ``properties`` as the raw response."""
    precision = _lookup(_DATABC_MATCH_PRECISIONS, _get(raw, "matchPrecision"))
    if precision is Precision.POINT and _get(raw, "locationPositionalAccuracy") == (
        "low"
    ):
        return Precision.INTERPOLATED
    return precision


for _service, _func in {
    "Nominatim": nominatim,
    "OpenMapQuest": nominatim,
    "PickPoint": nominatim,
    "Photon": photon,
    "ArcGIS": arcgis,
    "GoogleV3": googlev3,
    "Pelias": pelias,
    "GeocodeEarth": pelias,
    "OpenCage": opencage,
    "HereV7": here,
    "MapBox": mapbox,
    "Geocodio": geocodio,
    "BANFrance": banfrance,
    "DataBC": databc,
}.items():
    register_precision(_service, _func)
