"""A "Location" is a collection of responses from geocoding services, each one a
distinct attempt to find a point that best matches a string address (forward
geocode). A Location is a collection, because fundamentally *ErrorGeoPy* is
oriented to working across providers, and considering all of their results as a
related set of responses.

A "LocationClusters" object, also defined here, is also a collection of
candidate locations, but is slightly less abstract in that the members of the
collection are organised into clusters, based on some clustering algorithm.

Heavy use is made of shapely in return values of methods for these classes. All
returned geometries are in WGS84 (EPSG:4326) geographic coordinates, with
x=longitude and y=latitude, but the underlying computation of hulls, bounding
circles and clusters is done in a local projection in metres.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Callable, Literal, Union

import numpy as np
import shapely
from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint
from numpy.typing import NDArray
from shapely.geometry import GeometryCollection, MultiPoint, Point, Polygon
from shapely.geometry.base import BaseGeometry

from errorgeopy import _clustering, _utils
from errorgeopy._utils import CoordinateTransform, LocationsLike

ClusterMethodName = Literal["dbscan", "hierarchical"]
ClusterFunction = Callable[[NDArray[np.float64]], NDArray[np.int64]]
ClusterMethod = Union[ClusterMethodName, ClusterFunction]
"""How to cluster: the name of a built-in method, or a function taking an
``(n, 2)`` array of coordinates in metres and returning ``(n,)`` integer
labels, with ``-1`` for noise."""


@dataclass(frozen=True)
class Cluster:
    """One cluster of candidate locations.

    Attributes:
        label: the id of the cluster; 0 is the largest cluster.
        centroid: the member of the cluster nearest to the cluster's geometric
            centre, in WGS84 coordinates.
        location: the members of the cluster.
    """

    label: int
    centroid: Point
    location: Location

    def __len__(self) -> int:
        return len(self.location)


class Location:
    """Represents a collection of parsed geocoder responses, each of which is a
    ``geopy.location.Location``, representing the results of different
    geocoding services for the same query.

    Geometric properties (``centroid``, ``mbc``, ``convex_hull``,
    ``concave_hull``, ``clusters``) are computed in a local azimuthal
    equidistant projection centred on the candidates, so distances are in
    metres, and are returned in WGS84 longitude/latitude.
    """

    def __init__(self, locations: LocationsLike = None) -> None:
        self._locations: list[GeopyLocation] = _utils.coerce_locations(locations)
        self._cache: dict[str, Any] = {}

    def __str__(self) -> str:
        return "\n".join(self.addresses)

    def __repr__(self) -> str:
        return f"Location({self._locations!r})"

    def __getitem__(self, index: int) -> GeopyLocation:
        return self._locations[index]

    def __setitem__(self, index: int, value: GeopyLocation) -> None:
        if not isinstance(value, GeopyLocation):
            raise TypeError("Location members must be geopy.location.Location")
        self._locations[index] = value
        self._cache.clear()

    def __iter__(self) -> Iterator[GeopyLocation]:
        return iter(self._locations)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Location):
            return NotImplemented
        return self.locations == other.locations

    def __len__(self) -> int:
        return len(self._locations)

    def __bool__(self) -> bool:
        return bool(self._locations)

    @property
    def __geo_interface__(self) -> dict[str, Any]:
        mp = self.multipoint
        result: dict[str, Any] = (
            mp if mp is not None else MultiPoint()
        ).__geo_interface__
        return result

    # ------------------------------------------------------------------ #
    # Raw members
    # ------------------------------------------------------------------ #

    @property
    def locations(self) -> list[GeopyLocation]:
        """The sequence of ``geopy.location.Location`` objects."""
        return self._locations

    @property
    def addresses(self) -> list[str]:
        """``geopy.location.Location.address`` for all candidates, as a list
        of strings.
        """
        return [loc.address for loc in self._locations]

    @property
    def points(self) -> list[GeopyPoint]:
        """A list of ``geopy.point.Point`` objects representing the candidate
        locations. These are geodetic points, with latitude, longitude, and
        altitude (in kilometres, when supported by providers; defaults to 0).
        """
        return [loc.point for loc in self._locations]

    # ------------------------------------------------------------------ #
    # Projection
    # ------------------------------------------------------------------ #

    def _projection(self) -> tuple[CoordinateTransform, CoordinateTransform]:
        """``(forward, inverse)`` functions between WGS84 and a local
        azimuthal equidistant projection centred on the candidates.
        """
        if "projection" not in self._cache:
            lons = [p.longitude for p in self.points]
            lats = [p.latitude for p in self.points]
            crs = _utils.local_crs(sum(lons) / len(lons), sum(lats) / len(lats))
            self._cache["projection"] = _utils.projection_functions(crs)
        forward, inverse = self._cache["projection"]
        return forward, inverse

    def _to_local(self, geom: _utils.Geometry) -> _utils.Geometry:
        return _utils.project(geom, self._projection()[0])

    def _to_wgs84(self, geom: _utils.Geometry) -> _utils.Geometry:
        return _utils.project(geom, self._projection()[1])

    def _shapely_points(self) -> list[Point]:
        """Candidate points as 3D ``shapely.geometry.Point`` objects in
        WGS84 (x=longitude, y=latitude, z=altitude).
        """
        return _utils.geopy_points_to_shapely_points(self.points)

    def _projected_points(self) -> list[Point]:
        """Candidate points as 2D ``shapely.geometry.Point`` objects in the
        local projection, in metres.
        """
        if "projected" not in self._cache:
            self._cache["projected"] = [
                self._to_local(Point(p.longitude, p.latitude)) for p in self.points
            ]
        projected: list[Point] = self._cache["projected"]
        return projected

    def _projected_xy(self) -> NDArray[np.float64]:
        """Candidate points as an ``(n, 2)`` array in the local projection,
        in metres.
        """
        return _utils.xy_array(self._projected_points())

    # ------------------------------------------------------------------ #
    # Geometry
    # ------------------------------------------------------------------ #

    @property
    def multipoint(self) -> MultiPoint | None:
        """A ``shapely.geometry.MultiPoint`` of the candidates, in WGS84, or
        None if there are no candidates.
        """
        if not self._locations:
            return None
        return MultiPoint(self._shapely_points())

    @property
    def centroid(self) -> Point | None:
        """A ``shapely.geometry.Point`` at the geometric centre of all
        candidates, computed in metres and returned in WGS84, or None if
        there are no candidates.
        """
        if not self._locations:
            return None
        return self._to_wgs84(MultiPoint(self._projected_points()).centroid)

    @property
    def most_central_location(self) -> Point | None:
        """A ``shapely.geometry.Point`` representing the candidate that is
        nearest to the geometric centre of all of the candidates, or None if
        there are no candidates.
        """
        if not self._locations:
            return None
        projected = self._projected_points()
        index = _utils.index_of_nearest(projected, MultiPoint(projected).centroid)
        return self._shapely_points()[index]

    @property
    def mbc(self) -> Polygon | None:
        """The minimum bounding circle of the candidates as a
        ``shapely.geometry.Polygon`` in WGS84. Needs at least two candidates,
        or else this property is None. If all candidates coincide the result
        is an empty polygon (see :attr:`mbc_radius`, which is then 0).
        """
        if len(self) < 2:
            return None
        circle = shapely.minimum_bounding_circle(MultiPoint(self._projected_points()))
        return self._to_wgs84(Polygon(circle))

    @property
    def mbc_radius(self) -> float | None:
        """The radius in metres of the minimum bounding circle of the
        candidates: a single-number summary of how far apart the geocoders'
        answers are. Needs at least two candidates, or else None.
        """
        if len(self) < 2:
            return None
        return float(
            shapely.minimum_bounding_radius(MultiPoint(self._projected_points()))
        )

    @property
    def concave_hull(self) -> BaseGeometry | None:
        """A concave hull of the candidates as a ``shapely.geometry.Polygon``
        in WGS84, using the default ``ratio`` of :meth:`get_concave_hull`.
        Needs at least four candidates, or else this property is None.
        """
        return self.get_concave_hull()

    def get_concave_hull(
        self, ratio: float = 0.3, allow_holes: bool = False
    ) -> BaseGeometry | None:
        """A concave hull of the candidates as a ``shapely.geometry.Polygon``
        in WGS84, computed with ``shapely.concave_hull`` in the local
        projection. Needs at least four candidates, or else returns None. If
        the candidates are collinear the result degenerates to a
        ``LineString``.

        Args:
            ratio: between 0 and 1. Higher values are closer to the convex
                hull; 1 is the convex hull. Defaults to 0.3.
            allow_holes: whether the hull may contain holes.
        """
        if len(self) < 4:
            return None
        hull = shapely.concave_hull(
            MultiPoint(self._projected_points()), ratio=ratio, allow_holes=allow_holes
        )
        return self._to_wgs84(hull)

    @property
    def convex_hull(self) -> BaseGeometry | None:
        """A convex hull of the candidates as a ``shapely.geometry.Polygon``
        in WGS84. Needs at least three candidates, or else this property is
        None. If the candidates are collinear the result degenerates to a
        ``LineString``, and if they coincide, to a ``Point``.
        """
        if len(self) < 3:
            return None
        return self._to_wgs84(MultiPoint(self._projected_points()).convex_hull)

    # ------------------------------------------------------------------ #
    # Clustering
    # ------------------------------------------------------------------ #

    @property
    def clusters(self) -> LocationClusters:
        """Clusters identified in the candidates with the default method
        (DBSCAN, 1 km neighbourhood), as an
        ``errorgeopy.location.LocationClusters`` object. See
        :meth:`get_clusters` to choose the method or its parameters.
        """
        return LocationClusters(self)

    def get_clusters(
        self, method: ClusterMethod = "dbscan", **kwargs: Any
    ) -> LocationClusters:
        """Clusters identified in the candidates, as an
        ``errorgeopy.location.LocationClusters`` object.

        Args:
            method: ``"dbscan"`` (default), ``"hierarchical"``, or a function
                taking an ``(n, 2)`` array of coordinates in metres and
                returning ``(n,)`` integer labels, ``-1`` for noise.
            **kwargs: passed to the clustering function. Distances are in
                metres. For ``"dbscan"``: ``epsilon`` (default 1000) and
                ``min_samples`` (default 1). For ``"hierarchical"``:
                ``linkage`` (default ``"complete"``) and either ``distance``
                (default 1000) or ``n_clusters``.
        """
        return LocationClusters(self, method=method, **kwargs)


def _resolve_method(method: ClusterMethod, kwargs: dict[str, Any]) -> ClusterFunction:
    """Turns a method name plus keyword arguments into a labelling function
    over an ``(n, 2)`` array, validating the name eagerly."""
    if callable(method):
        return lambda X: method(X, **kwargs)
    if method == "dbscan":
        eps = float(kwargs.pop("epsilon", 1000.0))
        min_samples = int(kwargs.pop("min_samples", 1))
        _reject_unknown(kwargs, "dbscan")
        return lambda X: _clustering.dbscan_labels(X, eps, min_samples)
    if method == "hierarchical":
        link = kwargs.pop("linkage", "complete")
        distance = kwargs.pop("distance", None)
        n_clusters = kwargs.pop("n_clusters", None)
        if distance is None and n_clusters is None:
            distance = 1000.0
        _reject_unknown(kwargs, "hierarchical")
        return lambda X: _clustering.hierarchical_labels(
            X, method=link, distance=distance, n_clusters=n_clusters
        )
    raise ValueError(
        f"unknown clustering method {method!r}; choose 'dbscan', 'hierarchical' "
        "or pass a function"
    )


def _reject_unknown(kwargs: dict[str, Any], method: str) -> None:
    if kwargs:
        raise TypeError(f"unexpected arguments for {method!r}: {sorted(kwargs)}")


class LocationClusters:
    """Represents clusters of candidate locations identified from an
    ``errorgeopy.location.Location`` object, which itself is one coherent
    collection of responses from multiple geocoding services for the same
    query.
    """

    def __init__(
        self, location: Location, method: ClusterMethod = "dbscan", **kwargs: Any
    ) -> None:
        self._location = location
        self._labeller = _resolve_method(method, dict(kwargs))
        self._labels: NDArray[np.int64] | None = None
        self._clusters: list[Cluster] | None = None

    def __len__(self) -> int:
        return len(self.clusters)

    def __str__(self) -> str:
        return "\n".join(str(c.location) for c in self.clusters)

    def __repr__(self) -> str:
        return f"LocationClusters({self.clusters!r})"

    def __getitem__(self, index: int) -> Cluster:
        return self.clusters[index]

    def __iter__(self) -> Iterator[Cluster]:
        return iter(self.clusters)

    @property
    def __geo_interface__(self) -> dict[str, Any]:
        result: dict[str, Any] = self.geometry_collection.__geo_interface__
        return result

    @property
    def location(self) -> Location:
        """The ``Location`` that was clustered."""
        return self._location

    @property
    def labels(self) -> NDArray[np.int64]:
        """The cluster label of each candidate, in candidate order; ``-1`` is
        noise. Labels are 0 for the largest cluster, 1 for the next, and so
        on.
        """
        if self._labels is None:
            self._compute()
        assert self._labels is not None
        return self._labels

    @property
    def clusters(self) -> list[Cluster]:
        """A list of :class:`Cluster` objects, largest cluster first. Empty
        if there are fewer than two candidates.
        """
        if self._clusters is None:
            self._compute()
        assert self._clusters is not None
        return self._clusters

    @property
    def noise(self) -> Location:
        """The candidates that belong to no cluster (only possible with DBSCAN
        and ``min_samples`` above 1).
        """
        members = [
            loc
            for loc, label in zip(self._location.locations, self.labels)
            if label == -1
        ]
        return Location(members)

    @property
    def geometry_collection(self) -> GeometryCollection:
        """``GeometryCollection`` of clusters as multipoint geometries."""
        return GeometryCollection([c.location.multipoint for c in self.clusters])

    @property
    def cluster_centres(self) -> MultiPoint:
        """``MultiPoint`` of cluster centres (the most central member of each
        cluster).
        """
        return MultiPoint([c.centroid for c in self.clusters])

    def _compute(self) -> None:
        location = self._location
        n = len(location)
        if n < 2:
            self._labels = np.full(n, -1 if n == 0 else 0, dtype=np.int64)
            self._clusters = (
                [
                    Cluster(
                        0, location.most_central_location, Location(location.locations)
                    )
                ]
                if n == 1 and location.most_central_location is not None
                else []
            )
            return
        raw = np.asarray(self._labeller(location._projected_xy()), dtype=np.int64)
        if raw.shape != (n,):
            raise ValueError(
                f"clustering function returned shape {raw.shape}, expected ({n},)"
            )
        groups: dict[int, list[int]] = {}
        for i, label in enumerate(raw.tolist()):
            if label != -1:
                groups.setdefault(label, []).append(i)
        ordered = sorted(groups.values(), key=lambda idx: (-len(idx), idx[0]))
        labels = np.full(n, -1, dtype=np.int64)
        projected = location._projected_points()
        shapely_points = location._shapely_points()
        clusters: list[Cluster] = []
        for new_label, members in enumerate(ordered):
            labels[members] = new_label
            member_points = [projected[i] for i in members]
            central = members[
                _utils.index_of_nearest(
                    member_points, MultiPoint(member_points).centroid
                )
            ]
            clusters.append(
                Cluster(
                    label=new_label,
                    centroid=shapely_points[central],
                    location=Location([location.locations[i] for i in members]),
                )
            )
        self._labels = labels
        self._clusters = clusters
