"""Match confidence: how sure a provider says it is that its answer matches
the query, normalised to a number between 0 (no confidence) and 1 (certain),
or None when the provider reports nothing of the kind.

This is distinct from :mod:`~errorgeopy.precision`, which says how precisely
the place was located: a provider can be certain it has found the right
suburb (high confidence, low precision) or unsure which of several houses
was meant (low confidence, high precision).

Only providers that report a true match score are mapped: ArcGIS
(``score``, 0 to 100), Pelias and Geocode.earth (``confidence``, 0 to 1),
HERE (``scoring.queryScore``, 0 to 1), Mapbox (``relevance``, 0 to 1),
Geocodio (``accuracy``, 0 to 1) and OpenCage (``confidence``, 1 to 10, with
0 for unknown). Nominatim's ``importance`` is prominence, not confidence,
and is deliberately left out; Google reports only a ``partial_match`` flag,
so it is left out too. The ArcGIS mapping is exercised against recorded
responses; the others follow the providers' documentation. Use
:func:`register_confidence` to add or replace a mapping.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Callable

ConfidenceFunction = Callable[[Mapping[str, Any]], Any]

_REGISTRY: dict[str, ConfidenceFunction] = {}


def register_confidence(service: str, func: ConfidenceFunction) -> None:
    """Registers ``func`` as the confidence mapping for ``service``, the
    name of a geopy geocoder class (for example ``"ArcGIS"``), replacing any
    existing mapping. ``func`` takes the raw response mapping and returns a
    number between 0 and 1, or None; anything else is treated as None, and
    numbers outside the range are clamped.
    """
    _REGISTRY[service] = func


def confidence_of(service: str, raw: Any) -> float | None:
    """The match confidence of a raw response from ``service``, between 0
    and 1, or None if no mapping is registered, ``raw`` is not a mapping, or
    the response does not carry a score.
    """
    func = _REGISTRY.get(service)
    if func is None or not isinstance(raw, Mapping):
        return None
    return _clamp(func(raw))


def registered_services() -> list[str]:
    """The geopy class names that have a confidence mapping."""
    return sorted(_REGISTRY)


def _clamp(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value:  # NaN
        return None
    return min(1.0, max(0.0, float(value)))


def _get(raw: Any, *keys: str) -> Any:
    """``raw[k1][k2]...``, or None if any step is missing or not a mapping."""
    value = raw
    for key in keys:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _number(value: Any) -> float | None:
    """A number, parsed from a string if need be, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


# --------------------------------------------------------------------------- #
# Mappings
# --------------------------------------------------------------------------- #


def arcgis(raw: Mapping[str, Any]) -> float | None:
    """ArcGIS: ``score`` from 0 to 100 at the top level of a forward
    result (also in ``attributes`` as ``Score``). Reverse geocoding reports
    no score."""
    score = _number(raw.get("score"))
    if score is None:
        score = _number(_get(raw, "attributes", "Score"))
    return None if score is None else score / 100


def pelias(raw: Mapping[str, Any]) -> float | None:
    """Pelias and Geocode.earth: ``properties.confidence``, 0 to 1."""
    return _number(_get(raw, "properties", "confidence"))


def here(raw: Mapping[str, Any]) -> float | None:
    """HERE (v7): ``scoring.queryScore``, 0 to 1, how well the result
    matches the query."""
    return _number(_get(raw, "scoring", "queryScore"))


def mapbox(raw: Mapping[str, Any]) -> float | None:
    """Mapbox (v5): ``relevance``, 0 to 1."""
    return _number(raw.get("relevance"))


def geocodio(raw: Mapping[str, Any]) -> float | None:
    """Geocodio: ``accuracy``, 0 to 1."""
    return _number(raw.get("accuracy"))


def opencage(raw: Mapping[str, Any]) -> float | None:
    """OpenCage: ``confidence`` from 1 (least) to 10 (most), 0 for
    unknown. OpenCage derives it from the size of the result's bounding
    box, so it is as much a measure of precision as of match quality."""
    value = _number(raw.get("confidence"))
    if value is None or value <= 0:
        return None
    return value / 10


register_confidence("ArcGIS", arcgis)
for _service in ("Pelias", "GeocodeEarth"):
    register_confidence(_service, pelias)
register_confidence("HereV7", here)
register_confidence("MapBox", mapbox)
register_confidence("Geocodio", geocodio)
register_confidence("OpenCage", opencage)
