"""Bounding boxes: the box many providers send with each answer, giving the
extent of the matched place, or a map view suited to showing it. A rooftop
match comes with a box a few metres across and a match on "Lower Hutt" with
one the size of the city, so the boxes carry each provider's own sense of how
vague its answer is, which the answer's point alone does not.

A box is a ``(west, south, east, north)`` tuple of WGS84 degrees, the order
of shapely's ``bounds``. What the box means differs by provider:

- the extent of the matched feature: Nominatim (``boundingbox``), Photon
  (``properties.extent``), Pelias and Geocode.earth (``bbox``), OpenCage
  (``bounds``), Mapbox (``bbox``, only for areas, not addresses), and Google
  (``geometry.bounds``, when it gives one);
- a suggested map view around the answer: ArcGIS (``extent``, a fixed box
  about 0.002 degrees across for an address), HERE (``mapView``) and Google
  (``geometry.viewport``, when it gives no ``bounds``).

Geocodio sends no box. Boxes that are not four finite numbers, have no
area, run backwards or cross the antimeridian are read as no box. The
Nominatim, Photon and ArcGIS mappings are exercised against recorded
responses, as are those for Geocode.earth, OpenCage, HERE and Mapbox; Google
follows its documentation. Use :func:`register_bbox` to add or replace a
mapping.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Callable

BBox = tuple[float, float, float, float]
"""``(west, south, east, north)`` in WGS84 degrees."""

BBoxFunction = Callable[[Mapping[str, Any]], Any]

_REGISTRY: dict[str, BBoxFunction] = {}


def register_bbox(service: str, func: BBoxFunction) -> None:
    """Registers ``func`` as the bounding box mapping for ``service``, the
    name of a geopy geocoder class (for example ``"Nominatim"``), replacing
    any existing mapping. ``func`` takes the raw response mapping and
    returns ``(west, south, east, north)`` in degrees, or None; anything
    that is not a valid box (see :func:`as_bbox`) is treated as None.
    """
    _REGISTRY[service] = func


def bbox_of(service: str, raw: Any) -> BBox | None:
    """The bounding box of a raw response from ``service`` as ``(west,
    south, east, north)``, or None if no mapping is registered, ``raw`` is
    not a mapping, or the response carries no valid box.
    """
    func = _REGISTRY.get(service)
    if func is None or not isinstance(raw, Mapping):
        return None
    return as_bbox(func(raw))


def registered_services() -> list[str]:
    """The geopy class names that have a bounding box mapping."""
    return sorted(_REGISTRY)


def as_bbox(value: Any) -> BBox | None:
    """``value`` as a ``(west, south, east, north)`` tuple of floats if it is
    a valid box: four finite numbers (or numeric strings) with ``-180 <=
    west < east <= 180`` and ``-90 <= south < north <= 90``. None
    otherwise, including boxes that cross the antimeridian."""
    if not isinstance(value, Sequence) or isinstance(value, str) or len(value) != 4:
        return None
    numbers = [_number(v) for v in value]
    if any(n is None for n in numbers):
        return None
    west, south, east, north = (float(n) for n in numbers if n is not None)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        return None
    return (west, south, east, north)


def _number(value: Any) -> float | None:
    """A finite number, parsed from a string if need be, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _get(raw: Any, *keys: str) -> Any:
    """``raw[k1][k2]...``, or None if any step is missing or not a mapping."""
    value = raw
    for key in keys:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _corners(value: Any) -> list[Any] | None:
    """A box from ``{"southwest": {"lat", "lng"}, "northeast": {...}}``."""
    sw, ne = _get(value, "southwest"), _get(value, "northeast")
    if not isinstance(sw, Mapping) or not isinstance(ne, Mapping):
        return None
    return [sw.get("lng"), sw.get("lat"), ne.get("lng"), ne.get("lat")]


# --------------------------------------------------------------------------- #
# Mappings
# --------------------------------------------------------------------------- #


def nominatim(raw: Mapping[str, Any]) -> list[Any] | None:
    """Nominatim: ``boundingbox``, ``[south, north, west, east]`` as
    strings."""
    box = raw.get("boundingbox")
    if not isinstance(box, Sequence) or isinstance(box, str) or len(box) != 4:
        return None
    south, north, west, east = box
    return [west, south, east, north]


def photon(raw: Mapping[str, Any]) -> list[Any] | None:
    """Photon: ``properties.extent``, ``[west, north, east, south]``, for
    forward results."""
    box = _get(raw, "properties", "extent")
    if not isinstance(box, Sequence) or isinstance(box, str) or len(box) != 4:
        return None
    west, north, east, south = box
    return [west, south, east, north]


def arcgis(raw: Mapping[str, Any]) -> list[Any] | None:
    """ArcGIS: ``extent``, ``{xmin, ymin, xmax, ymax}``, on forward
    results: a map view about the answer, not the place's own extent."""
    box = raw.get("extent")
    if not isinstance(box, Mapping):
        return None
    return [box.get("xmin"), box.get("ymin"), box.get("xmax"), box.get("ymax")]


def googlev3(raw: Mapping[str, Any]) -> list[Any] | None:
    """Google: ``geometry.bounds`` when the place has an extent, else the
    ``geometry.viewport`` suggested for showing it."""
    return _corners(_get(raw, "geometry", "bounds")) or _corners(
        _get(raw, "geometry", "viewport")
    )


def west_south_east_north(raw: Mapping[str, Any]) -> Any:
    """Pelias, Geocode.earth and Mapbox: ``bbox``, ``[west, south, east,
    north]`` as in GeoJSON. Mapbox gives one only for areas."""
    return raw.get("bbox")


def opencage(raw: Mapping[str, Any]) -> list[Any] | None:
    """OpenCage: ``bounds``, ``{southwest, northeast}`` corners."""
    return _corners(raw.get("bounds"))


def here(raw: Mapping[str, Any]) -> list[Any] | None:
    """HERE (v7): ``mapView``, ``{west, south, east, north}``: a map view
    about the answer."""
    box = raw.get("mapView")
    if not isinstance(box, Mapping):
        return None
    return [box.get("west"), box.get("south"), box.get("east"), box.get("north")]


for _service in ("Nominatim", "OpenMapQuest", "PickPoint"):
    register_bbox(_service, nominatim)
register_bbox("Photon", photon)
register_bbox("ArcGIS", arcgis)
register_bbox("GoogleV3", googlev3)
for _service in ("Pelias", "GeocodeEarth", "MapBox"):
    register_bbox(_service, west_south_east_north)
register_bbox("OpenCage", opencage)
register_bbox("HereV7", here)
