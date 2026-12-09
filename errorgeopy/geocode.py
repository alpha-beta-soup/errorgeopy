"""A :class:`Geocode` is the result of forward geocoding one query across many
providers: a collection of :class:`~errorgeopy.Candidate` objects, each a
distinct attempt to find the point that best matches a string address.
Fundamentally *errorgeopy* is oriented to working across providers, and
considering all of their results as a related set of responses.

A :class:`GeocodeClusters` object, also defined here, is the same collection
of candidates organised into clusters by some clustering algorithm, so that
agreeing providers can be told apart from outliers.

Heavy use is made of shapely in return values of methods for these classes. All
returned geometries are in WGS84 (EPSG:4326) geographic coordinates, with
x=longitude and y=latitude, but the underlying computation of hulls, bounding
circles and clusters is done in a local projection in metres.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Callable, Literal, Union

import numpy as np
import shapely
from numpy.typing import NDArray
from shapely.geometry import GeometryCollection, MultiPoint, Point, Polygon
from shapely.geometry.base import BaseGeometry

from errorgeopy import _clustering, _utils
from errorgeopy._utils import CoordinateTransform
from errorgeopy.candidate import Candidate, CandidateCollection, CandidatesLike
from errorgeopy.precision import Precision

ClusterMethodName = Literal["dbscan", "hierarchical"]
ClusterFunction = Callable[[NDArray[np.float64]], NDArray[np.int64]]
ClusterMethod = Union[ClusterMethodName, ClusterFunction]
"""How to cluster: the name of a built-in method, or a function taking an
``(n, 2)`` array of coordinates in metres and returning ``(n,)`` integer
labels, with ``-1`` for noise."""


class Geocode(CandidateCollection):
    """The result of forward geocoding one query: a collection of
    :class:`~errorgeopy.Candidate` objects, one per answer per provider, with
    ways to measure how far apart the answers are.

    Geometry (``centroid``, ``mbc``, ``convex_hull``, ``concave_hull()``,
    ``clusters()``) is computed in a local azimuthal equidistant projection
    centred on the candidates, so distances are in metres, and is returned
    in WGS84 longitude/latitude. Anything that takes parameters is a method;
    anything that does not is a property. :attr:`mbc_radius`
    (metres) and :meth:`agreement` (a share between 0 and 1) summarise the
    disagreement as single numbers.
    """

    def __init__(self, candidates: CandidatesLike = None, query: Any = None) -> None:
        super().__init__(candidates, query=query)
        self._cache: dict[str, Any] = {}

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
        return [c.geometry for c in self._candidates]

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
        if not self._candidates:
            return None
        return MultiPoint(self._shapely_points())

    @property
    def centroid(self) -> Point | None:
        """A ``shapely.geometry.Point`` at the geometric centre of all
        candidates, computed in metres and returned in WGS84, or None if
        there are no candidates.
        """
        if not self._candidates:
            return None
        return self._to_wgs84(MultiPoint(self._projected_points()).centroid)

    @property
    def medoid(self) -> Candidate | None:
        """The candidate nearest to the geometric centre of all of the
        candidates (the first such, on ties), or None if there are no
        candidates. Unlike :attr:`centroid` this is an actual answer from an
        actual provider.
        """
        if not self._candidates:
            return None
        projected = self._projected_points()
        index = _utils.index_of_nearest(projected, MultiPoint(projected).centroid)
        return self._candidates[index]

    @property
    def medoid_distances(self) -> list[float]:
        """The distance in metres from each candidate to the :attr:`medoid`,
        in candidate order (so the medoid's own entry is 0). Empty if there
        are no candidates.
        """
        if not self._candidates:
            return []
        projected = self._projected_points()
        centre = projected[
            _utils.index_of_nearest(projected, MultiPoint(projected).centroid)
        ]
        return [float(centre.distance(p)) for p in projected]

    def agreement(self, distance: float = 1000.0) -> float | None:
        """How much the candidates agree, as the share of them that lie
        within ``distance`` metres of the :attr:`medoid`: 1 when every answer
        is within that distance of the most central one, down to ``1 / n``
        when none of the others is. A dimensionless companion to
        :attr:`mbc_radius`. Needs at least two candidates, or else None.

        When some providers return several results, measure agreement among
        their first choices so that each provider counts once::

            result.first_choices().agreement(500)

        Args:
            distance: the radius in metres within which two answers are
                taken to agree. Defaults to 1000, as for :meth:`clusters`.
        """
        if len(self) < 2:
            return None
        if distance < 0:
            raise ValueError("distance must be non-negative")
        distances = self.medoid_distances
        return sum(d <= distance for d in distances) / len(distances)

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

    def concave_hull(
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

    def clusters(
        self, method: ClusterMethod = "dbscan", **kwargs: Any
    ) -> GeocodeClusters:
        """Clusters identified in the candidates, as a
        :class:`GeocodeClusters` object. With no arguments: DBSCAN with a
        1 km neighbourhood.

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
        return GeocodeClusters(self, method=method, **kwargs)


@dataclass(frozen=True)
class Cluster:
    """One cluster of candidates: a group of answers that lie close together,
    and so a group of providers that agree.

    Attributes:
        label: the id of the cluster; 0 is the largest cluster.
        members: the candidates in the cluster, as a :class:`Geocode`, so
            every geometric property of a whole result is available for a
            cluster too.
    """

    label: int
    members: Geocode

    def __post_init__(self) -> None:
        if not self.members:
            raise ValueError("a Cluster must have at least one member")

    def __len__(self) -> int:
        return len(self.members)

    @property
    def providers(self) -> list[str]:
        """The distinct providers whose answers fall in this cluster: the
        providers that agree."""
        return self.members.providers

    @property
    def precision(self) -> Precision:
        """The best :class:`~errorgeopy.Precision` among the members."""
        return max(self.members.precisions)

    @property
    def centroid(self) -> Point:
        """The geometric centre of the members, in WGS84."""
        centroid = self.members.centroid
        assert centroid is not None
        return centroid

    @property
    def medoid(self) -> Candidate:
        """The member nearest the centroid: a representative answer for the
        cluster."""
        medoid = self.members.medoid
        assert medoid is not None
        return medoid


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


class GeocodeClusters:
    """The candidates of a :class:`Geocode` organised into clusters of
    nearby answers. Iterating yields :class:`Cluster` objects, largest
    first.
    """

    def __init__(
        self, geocode: Geocode, method: ClusterMethod = "dbscan", **kwargs: Any
    ) -> None:
        self._geocode = geocode
        self._labeller = _resolve_method(method, dict(kwargs))
        self._labels: NDArray[np.int64] | None = None
        self._clusters: list[Cluster] | None = None

    def __len__(self) -> int:
        return len(self.clusters)

    def __str__(self) -> str:
        return "\n".join(str(c.members) for c in self.clusters)

    def __repr__(self) -> str:
        return f"GeocodeClusters({self.clusters!r})"

    def __getitem__(self, index: int) -> Cluster:
        return self.clusters[index]

    def __iter__(self) -> Iterator[Cluster]:
        return iter(self.clusters)

    @property
    def geocode(self) -> Geocode:
        """The :class:`Geocode` that was clustered."""
        return self._geocode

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
        if there are no candidates.
        """
        if self._clusters is None:
            self._compute()
        assert self._clusters is not None
        return self._clusters

    @property
    def noise(self) -> Geocode:
        """The candidates that belong to no cluster (only possible with DBSCAN
        and ``min_samples`` above 1).
        """
        return self._geocode._new(
            c for c, label in zip(self._geocode, self.labels) if label == -1
        )

    @property
    def geometry_collection(self) -> GeometryCollection:
        """``GeometryCollection`` of clusters as multipoint geometries."""
        return GeometryCollection([c.members.multipoint for c in self.clusters])

    @property
    def cluster_centres(self) -> MultiPoint:
        """``MultiPoint`` of the medoid of each cluster (the member nearest
        its centre).
        """
        return MultiPoint([c.medoid.geometry for c in self.clusters])

    def features(self) -> list[dict[str, Any]]:
        """The candidates as GeoJSON Feature dictionaries, with ``provider``,
        ``rank``, ``address``, ``precision`` and ``cluster`` (the label,
        ``-1`` for noise) properties."""
        return [
            c.feature(cluster=int(label), **self._geocode._query_property())
            for c, label in zip(self._geocode, self.labels)
        ]

    @property
    def __geo_interface__(self) -> dict[str, Any]:
        """A GeoJSON FeatureCollection of the candidates, each carrying its
        cluster label."""
        return {"type": "FeatureCollection", "features": self.features()}

    def to_geojson(self, **kwargs: Any) -> str:
        """The labelled candidates as a GeoJSON FeatureCollection string.
        Keyword arguments go to ``json.dumps``."""
        return json.dumps(self.__geo_interface__, **kwargs)

    def _compute(self) -> None:
        geocode = self._geocode
        n = len(geocode)
        if n < 2:
            self._labels = np.full(n, -1 if n == 0 else 0, dtype=np.int64)
            self._clusters = (
                [Cluster(0, geocode._new(geocode.candidates))] if n == 1 else []
            )
            return
        raw = np.asarray(self._labeller(geocode._projected_xy()), dtype=np.int64)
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
        clusters: list[Cluster] = []
        for new_label, members in enumerate(ordered):
            labels[members] = new_label
            clusters.append(
                Cluster(new_label, geocode._new(geocode.candidates[i] for i in members))
            )
        self._labels = labels
        self._clusters = clusters
