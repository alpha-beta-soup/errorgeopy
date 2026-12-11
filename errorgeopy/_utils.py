"""Private helpers for errorgeopy: coordinate conversion, projection, and
string matching. Not part of the public API.

All distance-based computation (hulls, bounding circles, clustering) is done in
a local azimuthal equidistant projection centred on the candidate points, so
that distances are in metres rather than degrees. Results are transformed back
to WGS84 (EPSG:4326) before being returned, so that output geometries carry
geographic coordinates and remain useful via ``__geo_interface__``.
"""

from __future__ import annotations

import importlib
import math
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from types import ModuleType
from typing import Any, Callable, TypeVar

import numpy as np
import shapely
from geopy.point import Point as GeopyPoint
from numpy.typing import NDArray
from pyproj import CRS, Transformer
from rapidfuzz import fuzz, process
from rapidfuzz.utils import default_process
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

WGS84 = CRS.from_epsg(4326)
WGS84_NAME = "EPSG:4326"
DEFAULT_TILES = "OpenStreetMap"  # the basemap of explore(); see errorgeopy.explore

Geometry = TypeVar("Geometry", bound=BaseGeometry)
CoordinateTransform = Callable[[NDArray[np.float64]], NDArray[np.float64]]


# --------------------------------------------------------------------------- #
# Optional dependencies
# --------------------------------------------------------------------------- #


def optional_import(module: str, extra: str) -> ModuleType:
    """Imports ``module``, or raises ``ImportError`` naming the errorgeopy
    ``extra`` that installs it, for features that need a package the core
    does not."""
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise ImportError(
            f"{module} is not installed; it is needed for this feature: "
            f'pip install "errorgeopy[{extra}]"'
        ) from exc


# --------------------------------------------------------------------------- #
# Coordinate conversion
# --------------------------------------------------------------------------- #


def geopy_point_to_shapely_point(point: GeopyPoint) -> Point:
    """Converts a ``geopy.point.Point`` (latitude, longitude, altitude) to a
    ``shapely.geometry.Point`` (x=longitude, y=latitude, z=altitude).
    """
    if not isinstance(point, GeopyPoint):
        raise TypeError(f"expected geopy.point.Point, got {type(point).__name__}")
    return Point(point.longitude, point.latitude, point.altitude)


# --------------------------------------------------------------------------- #
# Projection
# --------------------------------------------------------------------------- #


def mean_longitude(longitudes: Sequence[float]) -> float:
    """The mean of longitudes as angles, in degrees from -180 to 180, so that
    179.9 and -179.9 average to 180 rather than 0."""
    radians = np.radians(np.asarray(longitudes, dtype=np.float64))
    return float(np.degrees(np.arctan2(np.sin(radians).mean(), np.cos(radians).mean())))


def local_crs(lon: float, lat: float) -> CRS:
    """An azimuthal equidistant projection in metres, centred on (lon, lat).

    Distances from the centre are exact, and distortion is negligible over the
    scale at which geocoders disagree (metres to tens of kilometres).
    """
    return CRS.from_proj4(
        f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs"
    )


def _transform_func(transformer: Transformer) -> CoordinateTransform:
    """Wraps a pyproj Transformer as a function over an (n, 2) coordinate
    array, as ``shapely.transform`` expects."""

    def func(coords: NDArray[np.float64]) -> NDArray[np.float64]:
        xs, ys = transformer.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([xs, ys])

    return func


def projection_functions(
    target: CRS,
) -> tuple[CoordinateTransform, CoordinateTransform]:
    """Returns a pair of functions ``(forward, inverse)`` suitable for
    ``shapely.transform``, projecting WGS84 to ``target`` and back.
    Longitude/latitude axis order is always used for WGS84.
    """
    forward = Transformer.from_crs(WGS84, target, always_xy=True)
    inverse = Transformer.from_crs(target, WGS84, always_xy=True)
    return _transform_func(forward), _transform_func(inverse)


def project(geom: Geometry, func: CoordinateTransform) -> Geometry:
    """Applies a projection function to a shapely geometry, dropping any z
    coordinate.
    """
    result: Geometry = shapely.transform(geom, func, include_z=False)
    return result


# --------------------------------------------------------------------------- #
# Geometry helpers
# --------------------------------------------------------------------------- #


def index_of_nearest(points: Sequence[BaseGeometry], target: BaseGeometry) -> int:
    """Returns the index of the member of ``points`` nearest ``target``."""
    if not points:
        raise ValueError("points must not be empty")
    distances = [target.distance(p) for p in points]
    return distances.index(min(distances))


def xy_array(points: Iterable[Point]) -> NDArray[np.float64]:
    """An ``(n, 2)`` array of the x and y coordinates of shapely points."""
    return np.array([(p.x, p.y) for p in points], dtype=np.float64).reshape(-1, 2)


# --------------------------------------------------------------------------- #
# Reading raw provider responses
# --------------------------------------------------------------------------- #


def nested(raw: Any, *keys: str) -> Any:
    """``raw[k1][k2]...``, or None if any step is missing or not a mapping."""
    value = raw
    for key in keys:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def finite_number(value: Any) -> float | None:
    """A finite number, parsed from a string if need be, or None (for
    booleans, NaN, infinities and anything else)."""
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


# --------------------------------------------------------------------------- #
# String helpers
# --------------------------------------------------------------------------- #


def tokens(string: str) -> list[str]:
    """The words of a string: lower-cased, punctuation replaced by spaces
    (rapidfuzz's ``default_process``), and split on whitespace. Diacritics
    are kept (``Taitā`` and ``Taita`` are different words); the string is
    only put in Unicode's composed form (NFC) first, so the same letters
    encoded two ways still match.
    """
    composed = unicodedata.normalize("NFC", string)
    return str(default_process(composed)).split()


def folded_tokens(string: str) -> list[str]:
    """:func:`tokens` with diacritics folded (``Rhône`` to ``rhone``). For
    looking a provider's name up in a reference list (ISO 3166-2 names), not
    for comparing providers with each other: there, a difference of
    diacritics is a difference in what they sent.
    """
    folded = unicodedata.normalize("NFKD", string)
    return tokens("".join(c for c in folded if not unicodedata.combining(c)))


def common_tokens(strings: Sequence[str]) -> list[str]:
    """The tokens (see :func:`tokens`) that every string contains, in the
    order of their first appearance in the first string, without repeats.
    Empty if there are no strings or nothing in common.
    """
    if not strings:
        return []
    shared = set.intersection(*(set(tokens(s)) for s in strings))
    seen: set[str] = set()
    result: list[str] = []
    for token in tokens(strings[0]):
        if token in shared and token not in seen:
            seen.add(token)
            result.append(token)
    return result


def fuzzy_dedupe(strings: Sequence[str], threshold: float = 95) -> list[int]:
    """Fuzzily de-duplicates a sequence of strings, returning the indices into
    ``strings`` of the survivors, in their original order.

    Mirrors the behaviour of the old ``fuzzywuzzy.process.dedupe``: for each
    string, every other string scoring at least ``threshold`` (by
    ``token_set_ratio``, after lower-casing and stripping punctuation) is
    considered a duplicate, and the longest member of that group
    (alphabetically first on ties) is kept. A threshold above 100 keeps
    everything.
    """
    strings = list(strings)
    if threshold > 100:
        return list(range(len(strings)))
    keep: list[int] = []
    for s in strings:
        matches = process.extract(
            s,
            strings,
            scorer=fuzz.token_set_ratio,
            processor=default_process,
            score_cutoff=threshold,
            limit=None,
        )
        group = [str(m[0]) for m in matches] or [s]
        group.sort(key=lambda x: (-len(x), x))
        index = strings.index(group[0])
        if index not in keep:
            keep.append(index)
    return sorted(keep)
