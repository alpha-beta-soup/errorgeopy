"""Address components: the parts of an address (house number, street,
locality, city, region, postcode, country) as each provider reports them in
its raw response, normalised to one set of keys so that answers can be
compared part by part rather than as whole strings.

Every provider structures this differently (Nominatim's ``address``
dictionary, ArcGIS ``attributes``, Photon ``properties``, Google's typed
``address_components`` list), so a mapping function is registered per geopy
geocoder class, as for :mod:`~errorgeopy.precision`. The mappings for
Nominatim, Photon, ArcGIS, Geocode.earth, OpenCage, HERE, Mapbox, Geocodio,
BANFrance and DataBC are exercised against recorded responses; Google's
follows its documentation. A provider that has no
registered mapping, or a response without the expected structure, yields
every component as None. Use :func:`register_components` to add or replace a
mapping.

A mapping returns ``country_code`` and ``region_code`` as the provider sends
them (``"deu"``, ``"BY"``, ``"NZ-WGN"``); :func:`components_of` resolves them
to ISO 3166 codes with :mod:`errorgeopy.iso`, which may also look them up from
the ``country`` and ``region`` names.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

from errorgeopy import iso
from errorgeopy._utils import nested as _get

COMPONENTS: tuple[str, ...] = (
    "house_number",
    "street",
    "locality",
    "city",
    "subregion",
    "region",
    "postcode",
    "country",
    "subregion_code",
    "region_code",
    "country_code",
)
"""The component keys: the parts of the address in order from most to least
specific, then codes for the region and country. ``locality`` is the suburb,
district or neighbourhood within a city; ``region`` is the state, province or
region within a country, and ``subregion`` the level below it (a county,
province, department or council area), as the provider names it.
``region_code`` is the first-level ISO 3166-2 subdivision (``"DE-BY"``),
``subregion_code`` an ISO 3166-2 subdivision below that (``"IT-FI"``) and
``country_code`` ISO 3166-1 alpha-2 (``"DE"``), resolved by
:mod:`errorgeopy.iso` from the codes or names the provider sent.

``subregion`` and ``subregion_code`` are kept for reading but are not
compared: providers' second levels differ in kind (London, Greater London
and the borough of Westminster; the Rhône department and the Métropole de
Lyon), and there is no common level to roll them into, so comparing them
would count different levels as disagreement. See
:data:`COMPARED_COMPONENTS`."""

UNCOMPARED: frozenset[str] = frozenset({"subregion", "subregion_code"})
"""Components that are read and kept but left out of component agreement."""

COMPARED_COMPONENTS: tuple[str, ...] = tuple(
    key for key in COMPONENTS if key not in UNCOMPARED
)
"""The components that :meth:`~errorgeopy.CandidateCollection.component_agreement`
and :attr:`~errorgeopy.CandidateCollection.agreed_components` compare."""

Components = dict[str, "str | None"]
ComponentsFunction = Callable[[Mapping[str, Any]], Mapping[str, Any]]

_REGISTRY: dict[str, ComponentsFunction] = {}


def empty_components() -> Components:
    """Every component, each None."""
    return dict.fromkeys(COMPONENTS)


def normalise(found: Mapping[str, Any]) -> Components:
    """Every key of :data:`COMPONENTS`, taking non-empty string values from
    ``found`` and None otherwise. Values are stripped; other keys are
    ignored."""
    result = empty_components()
    for key in COMPONENTS:
        value = found.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            result[key] = text
    return result


def register_components(service: str, func: ComponentsFunction) -> None:
    """Registers ``func`` as the components mapping for ``service``, the
    name of a geopy geocoder class (for example ``"Nominatim"``), replacing
    any existing mapping. ``func`` takes the raw response mapping and
    returns a mapping with any of the :data:`COMPONENTS` keys; missing or
    empty values become None.
    """
    _REGISTRY[service] = func


def components_of(service: str, raw: Any) -> Components:
    """The address components of a raw response from ``service``, with
    every component present and None where the provider gave nothing. All
    None if no mapping is registered for ``service`` or ``raw`` is not a
    mapping.
    """
    func = _REGISTRY.get(service)
    if func is None or not isinstance(raw, Mapping):
        return empty_components()
    return resolve_codes(normalise(func(raw)))


def resolve_codes(components: Components) -> Components:
    """``components`` with ``country_code``, ``region_code`` and
    ``subregion_code`` resolved to ISO 3166 codes (see
    :mod:`errorgeopy.iso`), from the codes given or, with pycountry
    installed, from the ``country`` and ``region`` names; None where
    nothing resolves. A region code given for a lower level (Mapbox's
    ``"IT-FI"``, the metropolitan city of Florence) is the subregion's,
    with the region's name, when the provider gave no subregion; the
    region code is rolled up."""
    result = dict(components)
    country = iso.country_code(result.get("country_code"), result.get("country"))
    result["country_code"] = country
    sent_region_code = result.get("region_code")
    result["region_code"] = iso.region_code(
        sent_region_code, result.get("region"), country
    )
    result["subregion_code"] = iso.subregion_code(result.get("subregion_code"), country)
    if iso.has_pycountry() and result["subregion_code"] is None:
        lower = iso.subregion_code(sent_region_code, country)
        if lower is not None:
            # The provider's region is a level down: it is the subregion.
            result["subregion_code"] = lower
            if result.get("subregion") is None:
                result["subregion"] = result.get("region")
    return result


def registered_services() -> list[str]:
    """The geopy class names that have a components mapping."""
    return sorted(_REGISTRY)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _first(mapping: Any, *keys: str) -> Any:
    """The first non-empty value among ``keys`` of ``mapping``."""
    if not isinstance(mapping, Mapping):
        return None
    for key in keys:
        value = mapping.get(key)
        if value not in (None, ""):
            return value
    return None


def _first_iso(mapping: Any, *keys: str) -> Any:
    """The first of ``keys`` whose value is a code below the first level of
    ISO 3166-2, by errorgeopy.iso's rules (Nominatim's ``ISO3166-2-lvl*``
    fields number OSM's admin levels, which map to ISO levels differently
    by country); else the first value."""
    values = [v for v in (_first(mapping, k) for k in keys) if v is not None]
    for value in values:
        if iso.subregion_code(value) is not None:
            return value
    return values[0] if values else None


def _join(*parts: Any) -> str | None:
    words = [str(p).strip() for p in parts if p not in (None, "")]
    return " ".join(words) or None


# --------------------------------------------------------------------------- #
# Mappings
# --------------------------------------------------------------------------- #

_OSM_SUBREGION = ("province", "county", "state_district")
"""OSM keys for the level below the region, in the order that matches the
ISO 3166-2 code Nominatim and OpenCage send with them: the province of
Barcelona (ES-B, not the comarca in ``county``), the Métropole de Lyon
(FR-69M, not the department in ``state_district``), the City of
Westminster (GB-WSM, not Greater London)."""

_OSM_LOCALITY = ("suburb", "neighbourhood", "quarter", "city_district", "borough")
_OSM_CITY = ("city", "town", "village", "municipality", "hamlet")


def nominatim(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """Nominatim: the ``address`` dictionary, present when the request asks
    for ``addressdetails`` (always, for reverse geocoding). Keys vary with
    the kind of place, so several are tried for the locality and city."""
    address = raw.get("address")
    return {
        "house_number": _first(address, "house_number"),
        "street": _first(address, "road", "pedestrian", "footway", "path"),
        "locality": _first(address, *_OSM_LOCALITY),
        "city": _first(address, *_OSM_CITY),
        "subregion": _first(address, *_OSM_SUBREGION),
        "region": _first(address, "state", "region", "province"),
        "postcode": _first(address, "postcode"),
        "country": _first(address, "country"),
        "subregion_code": _first_iso(
            address, "ISO3166-2-lvl5", "ISO3166-2-lvl6", "ISO3166-2-lvl8"
        ),
        "region_code": _first(address, "ISO3166-2-lvl4"),
        "country_code": _first(address, "country_code"),
    }


_PHOTON_LOCALITY_TYPES = frozenset({"district", "locality", "neighbourhood", "suburb"})


def photon(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """Photon: GeoJSON feature ``properties``. A result that *is* a
    district or city carries its name in ``name`` rather than in ``district``
    or ``city``."""
    props = raw.get("properties")
    kind = _get(props, "type")
    name = _get(props, "name")
    return {
        "house_number": _first(props, "housenumber"),
        "street": _first(props, "street"),
        "locality": _first(props, "district", "locality")
        or (name if kind in _PHOTON_LOCALITY_TYPES else None),
        "city": _first(props, "city") or (name if kind == "city" else None),
        "subregion": _first(props, "county"),
        "region": _first(props, "state"),
        "postcode": _first(props, "postcode"),
        "country": _first(props, "country"),
        "country_code": _first(props, "countrycode"),
    }


def arcgis(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """ArcGIS: candidate ``attributes`` for forward geocoding (when
    ``out_fields`` asks for them, as the pool does by default), the
    ``address`` mapping or the top level for reverse geocoding, where geopy
    flattens the response."""
    for source in (raw.get("attributes"), raw.get("address"), raw):
        if isinstance(source, Mapping) and _first(
            source, "City", "Postal", "StName", "Region", "CntryName", "Country"
        ):
            break
    else:
        source = raw
    street = _join(
        _first(source, "StPreDir"),
        _first(source, "StPreType"),
        _first(source, "StName"),
        _first(source, "StType"),
        _first(source, "StDir"),
    )
    if street is None:
        # Reverse responses carry only the full street address line.
        line = _first(source, "StAddr", "Address")
        number = _first(source, "AddNum")
        if isinstance(line, str):
            if number and line.startswith(str(number)):
                line = line[len(str(number)) :]
            street = line.strip() or None
    return {
        "house_number": _first(source, "AddNum"),
        "street": street,
        "locality": _first(source, "District", "Nbrhd", "Neighborhood"),
        "city": _first(source, "City"),
        "subregion": _first(source, "Subregion"),
        "region": _first(source, "Region"),
        "postcode": _first(source, "Postal"),
        "country": _first(source, "CntryName"),
        "region_code": _first(source, "RegionAbbr"),
        "country_code": _first(source, "Country", "CountryCode"),
    }


_GOOGLE_CODES = {
    "administrative_area_level_1": "region_code",
    "administrative_area_level_2": "subregion_code",
    "country": "country_code",
}

_GOOGLE_TYPES = {
    "street_number": "house_number",
    "route": "street",
    "sublocality": "locality",
    "sublocality_level_1": "locality",
    "neighborhood": "locality",
    "locality": "city",
    "postal_town": "city",
    "administrative_area_level_2": "subregion",
    "administrative_area_level_1": "region",
    "postal_code": "postcode",
    "country": "country",
}


def googlev3(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """Google: the typed ``address_components`` list; the first component
    of each type wins. Codes are the ``short_name`` of the country and of
    the first-level administrative area."""
    found: dict[str, Any] = {}
    components = raw.get("address_components")
    if isinstance(components, list):
        for component in components:
            if not isinstance(component, Mapping):
                continue
            for kind in component.get("types") or ():
                key = _GOOGLE_TYPES.get(str(kind))
                if key and key not in found:
                    found[key] = component.get("long_name")
                code = _GOOGLE_CODES.get(str(kind))
                if code and code not in found:
                    found[code] = component.get("short_name")
    return found


def pelias(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """Pelias and Geocode.earth: GeoJSON feature ``properties``.

    Which property holds the suburb and which the city depends on the
    country's Who's On First hierarchy, as recorded from Geocode.earth:

    - Most countries (the United States, Canada, Britain, Ireland, western
      Europe, Japan, Brazil, South Africa, India, Mexico): the suburb is a
      ``neighbourhood`` (or ``borough``) and the city is the ``locality``.
    - New Zealand: the suburb is the ``locality`` and the city, the
      territorial authority, is the ``localadmin`` (Petone in Lower Hutt).
      In a town with no suburbs the two are the same (Blenheim), which is
      read as the city alone.
    - Australia: the suburb is the ``locality`` (repeated as
      ``localadmin``) and the city is the ``macrocounty`` (Newtown in
      Sydney), or failing that the council area in ``county`` (Wendouree in
      Ballarat). A country town outside any city takes its council's name
      (Mudgee in Mid-Western Regional), and Hobart and Canberra suburbs
      carry no city at all.

    The region is the ``macroregion`` where there is one (England,
    Catalonia, Tuscany), since Who's On First's ``region`` there is the
    level below (London, Barcelona, Firenze), which is then the subregion;
    elsewhere the subregion is the ``county``.
    """
    props = raw.get("properties")
    country = _first(props, "country_code")
    if country == "NZ":
        city = _first(props, "localadmin", "county")
        suburb = _first(props, "locality")
        locality = _first(props, "neighbourhood") or (
            suburb if suburb != city else None
        )
    elif country == "AU":
        locality = _first(props, "neighbourhood", "locality")
        city = _first(props, "macrocounty", "county")
    else:
        locality = _first(props, "neighbourhood", "borough", "localadmin")
        city = _first(props, "locality", "county")
    # Who's On First's region is one level below everyone else's where a
    # country has a macroregion (London in England, Rhône in
    # Auvergne-Rhône-Alpes), so the macroregion is the region. Its codes are
    # not ISO at either level, and errorgeopy.iso drops them.
    if _first(props, "macroregion"):
        region = _first(props, "macroregion")
        region_code = _first(props, "macroregion_a")
        subregion = _first(props, "region")
        subregion_code = _first(props, "region_a")
    else:
        region, region_code = _first(props, "region"), _first(props, "region_a")
        subregion, subregion_code = _first(props, "county"), _first(props, "county_a")
    return {
        "house_number": _first(props, "housenumber"),
        "street": _first(props, "street"),
        "locality": locality,
        "city": city,
        "subregion": subregion,
        "region": region,
        "postcode": _first(props, "postalcode"),
        "country": _first(props, "country"),
        "subregion_code": subregion_code,
        "region_code": region_code,
        "country_code": _first(props, "country_code", "country_a"),
    }


def opencage(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """OpenCage: the ``components`` dictionary, with OSM-like keys. Its
    ``ISO_3166-2`` list runs from the largest subdivision down, so the first
    is the region and the second the subregion."""
    comps = raw.get("components")
    subdivisions = _first(comps, "ISO_3166-2")
    return {
        "house_number": _first(comps, "house_number"),
        "street": _first(comps, "road", "pedestrian", "footway", "path"),
        "locality": _first(comps, *_OSM_LOCALITY),
        "city": _first(comps, *_OSM_CITY),
        "subregion": _first(comps, *_OSM_SUBREGION),
        "region": _first(comps, "state", "region", "province"),
        "postcode": _first(comps, "postcode"),
        "country": _first(comps, "country"),
        "subregion_code": (
            subdivisions[1]
            if isinstance(subdivisions, list) and len(subdivisions) > 1
            else None
        ),
        "region_code": (
            subdivisions[0]
            if isinstance(subdivisions, list) and subdivisions
            else _first(comps, "state_code")
        ),
        "country_code": _first(comps, "ISO_3166-1_alpha-2", "country_code"),
    }


def here(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """HERE (v7): the ``address`` object."""
    address = raw.get("address")
    return {
        "house_number": _first(address, "houseNumber"),
        "street": _first(address, "street"),
        "locality": _first(address, "district", "subdistrict"),
        "city": _first(address, "city"),
        "subregion": _first(address, "county") if _first(address, "state") else None,
        "region": _first(address, "state", "county"),
        "postcode": _first(address, "postalCode"),
        "country": _first(address, "countryName"),
        "subregion_code": (
            _first(address, "countyCode") if _first(address, "state") else None
        ),
        "region_code": _first(address, "stateCode"),
        "country_code": _first(address, "countryCode"),
    }


_MAPBOX_CODES = {"region": "region_code", "country": "country_code"}

_MAPBOX_TYPES = {
    "neighborhood": "locality",
    "district": "subregion",
    "locality": "locality",
    "place": "city",
    "region": "region",
    "postcode": "postcode",
    "country": "country",
}


def mapbox(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """Mapbox (v5): the feature's own ``address`` and ``text`` for an
    address result, then its ``context`` list for the larger areas. Codes
    are the ``short_code`` of the region and the country, the feature's own
    when it is one."""
    found: dict[str, Any] = {}
    place_type = raw.get("place_type")
    kinds = [str(k) for k in place_type] if isinstance(place_type, list) else []
    if "address" in kinds:
        found["house_number"] = raw.get("address")
        found["street"] = raw.get("text")
    elif kinds and kinds[0] in _MAPBOX_TYPES:
        found[_MAPBOX_TYPES[kinds[0]]] = raw.get("text")
        if kinds[0] in _MAPBOX_CODES:
            found[_MAPBOX_CODES[kinds[0]]] = _get(raw, "properties", "short_code")
    context = raw.get("context")
    if isinstance(context, list):
        for item in context:
            if not isinstance(item, Mapping):
                continue
            kind = str(item.get("id", "")).split(".")[0]
            key = _MAPBOX_TYPES.get(kind)
            if key and key not in found:
                found[key] = item.get("text")
            code = _MAPBOX_CODES.get(kind)
            if code and code not in found:
                found[code] = item.get("short_code")
    return found


def geocodio(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """Geocodio: the ``address_components`` dictionary."""
    comps = raw.get("address_components")
    return {
        "house_number": _first(comps, "number"),
        "street": _join(
            _first(comps, "predirectional"),
            _first(comps, "street"),
            _first(comps, "suffix"),
            _first(comps, "postdirectional"),
        ),
        "city": _first(comps, "city"),
        "subregion": _first(comps, "county"),
        "region": _first(comps, "state"),
        "postcode": _first(comps, "zip"),
        "country": _first(comps, "country"),
        "region_code": _first(comps, "state"),
        "country_code": _first(comps, "country"),
    }


def banfrance(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """BANFrance (the Base Adresse Nationale): GeoJSON feature
    ``properties``. The ``context`` is ``"department code, department,
    region"`` (``"75, Paris, Île-de-France"``), or two parts where the
    department is its own region overseas (``"971, Guadeloupe"``): the
    department is the subregion and the region the region. The department
    code (``depcode``, or the context's first part) is sent as both the
    subregion and region code, for :mod:`errorgeopy.iso` to check (Paris's
    ``"75"`` is not ISO, which has ``"FR-75C"``) and roll up to the region
    (``"FR-80"``, the Somme, is in ``"FR-HDF"``). The locality is the
    *lieu-dit* when the result is one, else the arrondissement
    (``district``) or the former commune (``oldcity``); a reverse result
    that is a street gives the street only as its ``name``. The BAN covers
    France alone, so the country code is ``"FR"``; it sends no country
    name."""
    props = raw.get("properties")
    context = _first(props, "context")
    parts = [p.strip() for p in context.split(",")] if isinstance(context, str) else []
    department = parts[1] if len(parts) > 1 else None
    region = parts[2] if len(parts) > 2 else department
    code = _first(props, "depcode") or (parts[0] if parts else None)
    kind = _get(props, "type")
    return {
        "house_number": _first(props, "housenumber"),
        "street": _first(props, "street")
        or (_first(props, "name") if kind == "street" else None),
        "locality": (
            _first(props, "locality", "name")
            if kind == "locality"
            else _first(props, "district", "oldcity")
        ),
        "city": _first(props, "city"),
        "subregion": department,
        "region": region,
        "postcode": _first(props, "postcode"),
        "subregion_code": code,
        "region_code": code,
        "country_code": "FR" if isinstance(props, Mapping) else None,
    }


def _databc_street(raw: Mapping[str, Any]) -> str | None:
    """The street from the BC Address Geocoder's parts, in the order its
    ``isStreetTypePrefix`` and ``isStreetDirectionPrefix`` flags give
    ("Hwy 97", "W 4th Ave"), with the ``streetQualifier`` last."""
    direction, kind = _first(raw, "streetDirection"), _first(raw, "streetType")
    direction_first = str(raw.get("isStreetDirectionPrefix")).lower() == "true"
    kind_first = str(raw.get("isStreetTypePrefix")).lower() == "true"
    return _join(
        direction if direction_first else None,
        kind if kind_first else None,
        _first(raw, "streetName"),
        None if kind_first else kind,
        None if direction_first else direction,
        _first(raw, "streetQualifier"),
    )


def databc(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    """DataBC (the BC Address Geocoder): geopy passes the feature's
    ``properties``. The street is put together from its parts (see
    :func:`_databc_street`), as abbreviated as the geocoder sends them; the
    ``localityName`` is the municipality or community, so the city; the
    region is the ``provinceCode`` (only ever ``"BC"``), which is also its
    code. The geocoder covers British Columbia alone, so the country code is
    ``"CA"``; it sends no country name and no postcode."""
    civic = _first(raw, "civicNumber")
    house_number = (
        f"{civic}{_first(raw, 'civicNumberSuffix') or ''}"
        if civic is not None
        else None
    )
    province = _first(raw, "provinceCode")
    return {
        "house_number": house_number,
        "street": _databc_street(raw),
        "city": _first(raw, "localityName"),
        "region": province,
        "region_code": province,
        "country_code": "CA" if _first(raw, "localityName", "provinceCode") else None,
    }


for _service in ("Nominatim", "OpenMapQuest", "PickPoint"):
    register_components(_service, nominatim)
register_components("Photon", photon)
register_components("ArcGIS", arcgis)
register_components("GoogleV3", googlev3)
for _service in ("Pelias", "GeocodeEarth"):
    register_components(_service, pelias)
register_components("OpenCage", opencage)
register_components("HereV7", here)
register_components("MapBox", mapbox)
register_components("Geocodio", geocodio)
register_components("BANFrance", banfrance)
register_components("DataBC", databc)
