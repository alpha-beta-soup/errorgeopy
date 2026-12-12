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
from collections.abc import Callable, Iterable, Mapping, Sequence
from types import ModuleType
from typing import Any, TypeVar

import numpy as np
import shapely
from geopy.point import Point as GeopyPoint
from numpy.typing import NDArray
from pyproj import CRS, Transformer
from rapidfuzz import fuzz, process
from rapidfuzz.utils import default_process
from shapely.geometry import (
    GeometryCollection,
    MultiLineString,
    MultiPolygon,
    Point,
    box,
)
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
        if len(coords) == 1:
            # Some pyproj releases (3.7.1 with NumPy 2) take a one-element
            # array down their scalar path and convert it with float(),
            # which NumPy deprecates; give them the scalars themselves.
            x, y = transformer.transform(float(coords[0, 0]), float(coords[0, 1]))
            return np.array([[x, y]], dtype=np.float64)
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
# The antimeridian
# --------------------------------------------------------------------------- #

_POLYGONAL = ("Polygon", "MultiPolygon")
_LINEAR = ("LineString", "LinearRing", "MultiLineString")


def unwrap_longitudes(geom: BaseGeometry, centre: float) -> BaseGeometry:
    """``geom`` with each longitude more than 180° from ``centre`` moved by
    360° towards it, so that a shape about ``centre`` is continuous in
    longitude even where it crosses the 180° meridian (179.99 and -179.99
    about 180 become 179.99 and 180.01). Returns ``geom`` itself when no
    longitude moves.
    """
    coords = shapely.get_coordinates(geom)
    if not len(coords) or not (np.abs(coords[:, 0] - centre) > 180).any():
        return geom

    def shift(xy: NDArray[np.float64]) -> NDArray[np.float64]:
        lons = xy[:, 0].copy()
        offset = lons - centre
        lons[offset > 180] -= 360
        lons[offset < -180] += 360
        return np.column_stack([lons, xy[:, 1]])

    return shapely.transform(geom, shift)


def split_antimeridian(geom: BaseGeometry) -> BaseGeometry:
    """Splits a polygon or line whose longitudes run past ±180 (as from
    :func:`unwrap_longitudes`) at the 180° meridian, returning a
    ``MultiPolygon`` or ``MultiLineString`` with every longitude from -180 to
    180, as RFC 7946 (section 3.1.9) asks of GeoJSON. Points are put back in
    range. ``geom`` itself if it lies within ±180 already.
    """
    minx, _, maxx, _ = geom.bounds
    if geom.is_empty or (minx >= -180 and maxx <= 180):
        return geom
    if geom.geom_type in ("Point", "MultiPoint"):
        return shapely.transform(
            geom,
            lambda xy: np.column_stack([(xy[:, 0] + 180) % 360 - 180, xy[:, 1]]),
        )
    kind = geom.geom_type
    original = geom
    if not geom.is_valid:
        # A shape thousands of kilometres across, turned into longitude and
        # latitude, can cross itself; repair it so that it can be cut.
        geom = shapely.make_valid(geom)
    parts: list[BaseGeometry] = []
    for offset in (-360.0, 0.0, 360.0):  # the world west of -180, in range, east of 180
        window = box(-180 + offset, -90, 180 + offset, 90)
        piece = shapely.intersection(geom, window)
        if piece.is_empty:
            continue
        if offset:
            piece = shapely.transform(
                piece,
                lambda xy, offset=offset: np.column_stack(
                    [np.clip(xy[:, 0] - offset, -180, 180), xy[:, 1]]
                ),
            )
        parts.extend(shapely.get_parts(piece))
    if kind in _POLYGONAL:
        polygons = [p for p in parts if p.geom_type == "Polygon"]
        if polygons:
            return MultiPolygon(polygons)
        # No area in longitude and latitude (answers along a parallel, say):
        # what is left is a line.
        lines = [p for p in parts if p.geom_type == "LineString"]
        if lines:
            return MultiLineString(lines)
        return split_antimeridian(original.boundary)
    if kind in _LINEAR:
        return MultiLineString([p for p in parts if p.geom_type == "LineString"])
    return GeometryCollection(parts)


def antimeridian_safe(geom: BaseGeometry, centre: float) -> BaseGeometry:
    """A shape about longitude ``centre``, turned back into WGS84, made
    well-formed across the 180° meridian: split there into a
    ``MultiPolygon`` or ``MultiLineString`` if it crosses (see
    :func:`split_antimeridian`), and returned unchanged, the same object,
    if it does not.
    """
    if geom.geom_type in ("Point", "MultiPoint"):
        return split_antimeridian(geom)
    return split_antimeridian(unwrap_longitudes(geom, centre))


def rejoin_antimeridian(geom: BaseGeometry, centre: float) -> BaseGeometry:
    """Undoes :func:`antimeridian_safe` for drawing on a web map that, like
    Leaflet, takes longitudes past ±180: the parts are moved back next to
    ``centre`` and joined into one continuous shape. ``geom`` itself when no
    longitude moves.
    """
    shifted = unwrap_longitudes(geom, centre)
    if shifted is geom:
        return geom
    if shifted.geom_type == "MultiPolygon":
        return shapely.union_all(shapely.get_parts(shifted))
    if shifted.geom_type == "MultiLineString":
        return shapely.line_merge(shifted)
    return shifted


def unwrap_longitude(lon: float, centre: float) -> float:
    """``lon`` moved by 360° towards ``centre`` if it is more than 180°
    from it (as :func:`unwrap_longitudes`, for a single value)."""
    if lon - centre > 180:
        return lon - 360
    if lon - centre < -180:
        return lon + 360
    return lon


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


def fuzzy_dedupe(
    strings: Sequence[str],
    threshold: float = 95,
    scorer: Callable[..., float] = fuzz.token_sort_ratio,
) -> list[int]:
    """Fuzzily de-duplicates a sequence of strings, returning the indices into
    ``strings`` of the survivors, in their original order.

    Like the old ``fuzzywuzzy.process.dedupe``: for each string, every other
    string scoring at least ``threshold`` (by ``scorer``, after lower-casing
    and treating punctuation as a separator) is considered a duplicate, and
    the longest member of that group (alphabetically first on ties) is
    kept. A threshold above 100 keeps everything.
    """
    strings = list(strings)
    if threshold > 100:
        return list(range(len(strings)))
    keep: list[int] = []
    for s in strings:
        matches = process.extract(
            s,
            strings,
            scorer=scorer,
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
