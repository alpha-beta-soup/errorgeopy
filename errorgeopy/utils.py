"""Utility functions for ErrorGeoPy. Intended to be private functions; their
call signatures are not considered stable.

All distance-based computation (hulls, bounding circles, clustering) is done in
a local azimuthal equidistant projection centred on the candidate points, so
that distances are in metres rather than degrees. Results are transformed back
to WGS84 (EPSG:4326) before being returned, so that output geometries carry
geographic coordinates and remain useful via ``__geo_interface__``.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from collections import namedtuple
from collections.abc import Sequence
from functools import wraps
from typing import Callable, Optional

import numpy as np
import shapely
from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint
from pyproj import CRS, Transformer
from rapidfuzz import fuzz, process
from rapidfuzz.utils import default_process
from shapely.geometry import MultiPoint, Point
from sklearn.cluster import DBSCAN, AffinityPropagation, MeanShift, estimate_bandwidth

WGS84 = CRS.from_epsg(4326)

Cluster = namedtuple("Cluster", ["label", "centroid", "location"])
"""A single cluster of candidate locations.

Attributes:
    label (int): the id of the cluster, 0 being the largest cluster.
    centroid (shapely.geometry.Point): the member of the cluster nearest to the
        cluster's geometric centre, in WGS84 coordinates.
    location (errorgeopy.location.Location): the members of the cluster.
"""


def check_location_type(func):
    """Decorator for checking that the first positional argument after ``self``
    is either None, a single ``geopy.location.Location``, or an iterable of
    them. Raises ``TypeError`` if not.
    """

    @wraps(func)
    def inner(self, locations=None, *args, **kwargs):
        if locations is None:
            locations = []
        elif isinstance(locations, GeopyLocation):
            locations = [locations]
        else:
            locations = list(locations)
        if not all(isinstance(loc, GeopyLocation) for loc in locations):
            raise TypeError(
                "expected geopy.location.Location objects, got "
                f"{[type(loc).__name__ for loc in locations]}"
            )
        return func(self, locations, *args, **kwargs)

    return inner


def check_addresses_exist(func):
    """Decorator for methods on objects with an ``addresses`` property: returns
    None without calling the method if there are no addresses.
    """

    @wraps(func)
    def inner(self, *args, **kwargs):
        if not self.addresses:
            return None
        return func(self, *args, **kwargs)

    return inner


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


def array_geopy_points_to_shapely_points(points) -> list:
    """Converts a sequence of ``geopy.point.Point`` objects to a list of
    ``shapely.geometry.Point`` objects.
    """
    return [geopy_point_to_shapely_point(p) for p in points]


def array_geopy_points_to_xyz_tuples(points) -> list:
    """Converts a sequence of ``geopy.point.Point`` objects to a list of
    (longitude, latitude, altitude) tuples.
    """
    return [geopy_point_to_shapely_point(p).coords[0] for p in points]


def local_crs(lon: float, lat: float) -> CRS:
    """An azimuthal equidistant projection in metres, centred on (lon, lat).

    Distances from the centre are exact, and distortion is negligible over the
    scale at which geocoders disagree (metres to tens of kilometres).
    """
    return CRS.from_proj4(
        f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs"
    )


def epsg_crs(epsg: int) -> CRS:
    """A ``pyproj.CRS`` for an EPSG code."""
    return CRS.from_epsg(int(epsg))


def _transform_func(transformer: Transformer) -> Callable:
    """Wraps a pyproj Transformer as a function over an (N, 2) coordinate
    array, as ``shapely.transform`` expects."""

    def func(coords: np.ndarray) -> np.ndarray:
        xs, ys = transformer.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([xs, ys])

    return func


def projection_functions(target: CRS):
    """Returns a pair of functions ``(forward, inverse)`` suitable for
    ``shapely.transform``, projecting WGS84 to ``target`` and back.
    Longitude/latitude axis order is always used for WGS84.
    """
    forward = Transformer.from_crs(WGS84, target, always_xy=True)
    inverse = Transformer.from_crs(target, WGS84, always_xy=True)
    return _transform_func(forward), _transform_func(inverse)


def project(geom, func):
    """Applies a projection function to a shapely geometry (dropping any z
    coordinate); passes None through unchanged.
    """
    if geom is None:
        return None
    return shapely.transform(geom, func, include_z=False)


# --------------------------------------------------------------------------- #
# Geometry helpers
# --------------------------------------------------------------------------- #


def point_nearest_point(points: Sequence[Point], point: Point) -> Point:
    """Returns the ``shapely.geometry.Point`` in ``points`` nearest ``point``."""
    distances = [point.distance(p) for p in points]
    return points[distances.index(min(distances))]


def index_of_nearest(points: Sequence[Point], point: Point) -> int:
    """Returns the index of the member of ``points`` nearest ``point``."""
    distances = [point.distance(p) for p in points]
    return distances.index(min(distances))


# --------------------------------------------------------------------------- #
# Clustering
# --------------------------------------------------------------------------- #


def _xy(points) -> np.ndarray:
    return np.array([(p.x, p.y) for p in points], dtype=float)


def _finite(X: np.ndarray) -> bool:
    return bool(np.all(np.isfinite(X)))


def _build_clusters(location, location_callback, labels, projected_points):
    """Turns an array of cluster labels into a list of ``Cluster`` tuples,
    sorted largest first, relabelled 0..n, ignoring noise (label -1).
    """
    groups = {}
    for i, label in enumerate(labels):
        if label == -1:
            continue
        groups.setdefault(int(label), []).append(i)
    ordered = sorted(groups.values(), key=lambda idx: (-len(idx), idx[0]))
    clusters = []
    for new_label, members in enumerate(ordered):
        member_pts = [projected_points[i] for i in members]
        centre = MultiPoint(member_pts).centroid
        central_index = members[index_of_nearest(member_pts, centre)]
        clusters.append(
            Cluster(
                label=new_label,
                centroid=geopy_point_to_shapely_point(location.points[central_index]),
                location=location_callback([location.locations[i] for i in members]),
            )
        )
    return clusters


def dbscan(
    location,
    location_callback,
    epsilon: float = 1000.0,
    min_samples: int = 1,
    core_only: bool = False,
    **kwargs,
):
    """Clusters a ``Location``'s candidates with DBSCAN, in metres.

    Args:
        location (errorgeopy.location.Location): the candidates to cluster.
        location_callback (callable): constructor used to wrap each cluster's
            members (normally ``errorgeopy.location.Location``).

    Kwargs:
        epsilon (float): maximum distance in metres between two candidates for
            them to be considered neighbours. Defaults to 1000 m.
        min_samples (int): minimum neighbourhood size for a core point.
            Defaults to 1, so every candidate belongs to some cluster.
        core_only (bool): if True, only core samples are kept as members.
        Any other keyword arguments are passed to ``sklearn.cluster.DBSCAN``.

    Returns:
        A list of ``Cluster`` named tuples, largest cluster first. Candidates
        labelled as noise are omitted.
    """
    projected = location._projected_points()
    if len(projected) < 2:
        return []
    X = _xy(projected)
    if not _finite(X):
        return []
    db = DBSCAN(eps=epsilon, min_samples=min_samples, **kwargs).fit(X)
    labels = np.array(db.labels_)
    if core_only:
        core_mask = np.zeros_like(labels, dtype=bool)
        core_mask[db.core_sample_indices_] = True
        labels = np.where(core_mask, labels, -1)
    return _build_clusters(location, location_callback, labels, projected)


def mean_shift(location, location_callback, bandwidth: Optional[float] = None):
    """Clusters a ``Location``'s candidates with mean shift, in metres.

    Kwargs:
        bandwidth (float): kernel bandwidth in metres. If None, it is estimated
            from the data with ``sklearn.cluster.estimate_bandwidth``.

    Returns:
        A list of ``Cluster`` named tuples, largest cluster first.
    """
    projected = location._projected_points()
    if len(projected) < 2:
        return []
    X = _xy(projected)
    if not _finite(X):
        return []
    if not bandwidth:
        bandwidth = estimate_bandwidth(X, quantile=0.3)
    if not bandwidth or bandwidth <= 0:
        # All candidates coincide: a single cluster.
        return _build_clusters(
            location, location_callback, np.zeros(len(X), dtype=int), projected
        )
    ms = MeanShift(bandwidth=bandwidth, bin_seeding=False).fit(X)
    return _build_clusters(location, location_callback, ms.labels_, projected)


def affinity_propagation(location, location_callback, **kwargs):
    """Clusters a ``Location``'s candidates with affinity propagation, in
    metres. Keyword arguments are passed to
    ``sklearn.cluster.AffinityPropagation``.

    Returns:
        A list of ``Cluster`` named tuples, largest cluster first. If the
        algorithm does not converge, an empty list is returned.
    """
    projected = location._projected_points()
    if len(projected) < 2:
        return []
    X = _xy(projected)
    if not _finite(X):
        return []
    kwargs.setdefault("random_state", 0)
    af = AffinityPropagation(**kwargs).fit(X)
    if af.cluster_centers_indices_ is None or len(af.cluster_centers_indices_) == 0:
        return []
    return _build_clusters(location, location_callback, af.labels_, projected)


CLUSTER_METHODS = {
    "dbscan": dbscan,
    "mean_shift": mean_shift,
    "affinity_propagation": affinity_propagation,
}


def resolve_cluster_method(method) -> Callable:
    """Returns the clustering function for a name or callable, raising
    ``ValueError`` for an unknown name."""
    if callable(method):
        return method
    try:
        return CLUSTER_METHODS[method]
    except (KeyError, TypeError):
        raise ValueError(
            f"unknown clustering method {method!r}; "
            f"choose from {sorted(CLUSTER_METHODS)}"
        ) from None


def get_clusters(location, location_callback, method="dbscan", **kwargs):
    """Dispatches to a clustering function by name or callable."""
    return resolve_cluster_method(method)(location, location_callback, **kwargs)


# --------------------------------------------------------------------------- #
# String helpers
# --------------------------------------------------------------------------- #


def long_substr(data: Sequence[str]) -> Optional[str]:
    """Find the longest common substring of a sequence of strings, stripped of
    surrounding whitespace. Returns an empty string if there is none.
    """
    if not data:
        return None
    if len(data) == 1:
        return data[0]
    substr = ""
    first = data[0]
    for i in range(len(first)):
        for j in range(len(first) - i + 1):
            if j > len(substr) and all(first[i : i + j] in x for x in data):
                substr = first[i : i + j]
    return substr.strip()


def fuzzy_dedupe(strings: Sequence[str], threshold: float = 95) -> list:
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
    keep = []
    for s in strings:
        matches = process.extract(
            s,
            strings,
            scorer=fuzz.token_set_ratio,
            processor=default_process,
            score_cutoff=threshold,
            limit=None,
        )
        group = [m[0] for m in matches] or [s]
        group.sort(key=lambda x: (-len(x), x))
        winner = group[0]
        index = strings.index(winner)
        if index not in keep:
            keep.append(index)
    return sorted(keep)
