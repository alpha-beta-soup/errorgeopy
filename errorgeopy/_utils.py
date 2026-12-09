"""Private helpers for errorgeopy: coordinate conversion, projection, and
string matching. Not part of the public API.

All distance-based computation (hulls, bounding circles, clustering) is done in
a local azimuthal equidistant projection centred on the candidate points, so
that distances are in metres rather than degrees. Results are transformed back
to WGS84 (EPSG:4326) before being returned, so that output geometries carry
geographic coordinates and remain useful via ``__geo_interface__``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Callable, TypeVar, Union

import numpy as np
import shapely
from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint
from numpy.typing import NDArray
from pyproj import CRS, Transformer
from rapidfuzz import fuzz, process
from rapidfuzz.utils import default_process
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

WGS84 = CRS.from_epsg(4326)

Geometry = TypeVar("Geometry", bound=BaseGeometry)
CoordinateTransform = Callable[[NDArray[np.float64]], NDArray[np.float64]]
LocationsLike = Union[None, GeopyLocation, Iterable[GeopyLocation]]


def coerce_locations(locations: LocationsLike) -> list[GeopyLocation]:
    """Normalises None, a single ``geopy.location.Location`` or an iterable
    of them to a list, raising ``TypeError`` for anything else.
    """
    if locations is None:
        return []
    if isinstance(locations, GeopyLocation):
        return [locations]
    result = list(locations)
    bad = [type(loc).__name__ for loc in result if not isinstance(loc, GeopyLocation)]
    if bad:
        raise TypeError(f"expected geopy.location.Location objects, got {bad}")
    return result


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


def geopy_points_to_shapely_points(points: Iterable[GeopyPoint]) -> list[Point]:
    """Converts ``geopy.point.Point`` objects to ``shapely.geometry.Point``
    objects.
    """
    return [geopy_point_to_shapely_point(p) for p in points]


def geopy_points_to_xyz(points: Iterable[GeopyPoint]) -> list[tuple[float, ...]]:
    """Converts ``geopy.point.Point`` objects to (longitude, latitude,
    altitude) tuples.
    """
    return [geopy_point_to_shapely_point(p).coords[0] for p in points]


# --------------------------------------------------------------------------- #
# Projection
# --------------------------------------------------------------------------- #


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
# String helpers
# --------------------------------------------------------------------------- #


def longest_common_substring(strings: Sequence[str]) -> str | None:
    """The longest common substring of a sequence of strings, stripped of
    surrounding whitespace. An empty string if there is none; None if there
    are no strings.
    """
    if not strings:
        return None
    if len(strings) == 1:
        return strings[0]
    substr = ""
    first = strings[0]
    for i in range(len(first)):
        for j in range(len(first) - i + 1):
            if j > len(substr) and all(first[i : i + j] in x for x in strings):
                substr = first[i : i + j]
    return substr.strip()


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
