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
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Generic, Literal

import numpy as np
from numpy.typing import NDArray
from shapely.geometry import GeometryCollection, MultiPoint, Point

from errorgeopy import _clustering, _utils
from errorgeopy.candidate import C, Candidate, CandidateCollection, _geodataframe
from errorgeopy.precision import Precision

if TYPE_CHECKING:
    import folium
    from geopandas import GeoDataFrame

ClusterMethodName = Literal["dbscan", "hierarchical"]
ClusterFunction = Callable[[NDArray[np.float64]], NDArray[np.int64]]
ClusterMethod = ClusterMethodName | ClusterFunction
"""How to cluster: the name of a built-in method, or a function taking an
``(n, 2)`` array of coordinates in metres and returning ``(n,)`` integer
labels, with ``-1`` for noise."""


class Geocode(CandidateCollection):
    """The result of forward geocoding one query: a collection of
    :class:`~errorgeopy.Candidate` objects, one per answer per provider, with
    ways to measure how far apart the answers are.

    All of the geometry comes from :class:`~errorgeopy.CandidateCollection`:
    ``centroid``, ``medoid``, ``mbc``, ``convex_hull``, ``concave_hull()``
    and ``clusters()`` are computed in a local azimuthal equidistant
    projection centred on the candidates, so distances are in metres, and
    are returned in WGS84 longitude/latitude. Anything that takes parameters
    is a method; anything that does not is a property. :attr:`mbc_radius`
    (metres) and :meth:`agreement` (a share between 0 and 1) summarise the
    disagreement as single numbers.
    """


@dataclass(frozen=True)
class Cluster(Generic[C]):
    """One cluster of candidates: a group of answers that lie close together,
    and so a group of providers that agree.

    Attributes:
        label: the id of the cluster; 0 is the largest cluster.
        members: the candidates in the cluster, as a collection of the same
            type as the result that was clustered (a :class:`Geocode` or
            :class:`~errorgeopy.ReverseGeocode`), so every property of a
            whole result is available for a cluster too.
    """

    label: int
    members: C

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
    def confidence(self) -> float | None:
        """The best match confidence among the members, or None if no
        member's provider reports one."""
        reported = [c for c in self.members.confidences if c is not None]
        return max(reported) if reported else None

    @property
    def centroid(self) -> Point:
        """The geometric centre of the members, in WGS84."""
        centroid = self.members.centroid
        assert centroid is not None
        return centroid

    @property
    def medoid(self) -> Candidate:
        """The member with the least total distance to the others (see
        :attr:`CandidateCollection.medoid`): a representative answer for the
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
        # GeocodeClusters fills in the natural distance when neither
        # distance nor n_clusters is given; a bare labeller cuts at 1 km.
        link = kwargs.pop("linkage", "complete")
        distance = kwargs.pop("distance", None)
        n_clusters = kwargs.pop("n_clusters", None)
        _reject_unknown(kwargs, "hierarchical")
        if distance is None and n_clusters is None:
            distance = 1000.0
        return lambda X: _clustering.hierarchical_labels(
            X, method=link, distance=distance, n_clusters=n_clusters
        )
    raise ValueError(
        f"unknown clustering method {method!r}; choose 'dbscan', 'hierarchical' "
        "or pass a function"
    )


def _natural_labeller(
    geocode: CandidateCollection, kwargs: dict[str, Any]
) -> ClusterFunction:
    """Hierarchical clustering cut at ``geocode``'s natural distance, with
    its noise floor (which needs the candidates' claimed radii, so is not
    known from coordinates alone), or at 1 km when there are too few
    candidates for one. Worked out when the labels are first wanted."""
    link = kwargs.pop("linkage", "complete")
    floor = kwargs.pop("min_distance", None)
    kwargs.pop("distance", None)
    kwargs.pop("n_clusters", None)
    _reject_unknown(kwargs, "hierarchical")
    if floor is not None and floor < 0:
        raise ValueError("min_distance must be non-negative")

    def natural(X: _clustering.Points) -> _clustering.Labels:
        cut = geocode.natural_distance(link, floor)
        return _clustering.hierarchical_labels(
            X, method=link, distance=1000.0 if cut is None else cut
        )

    return natural


def _reject_unknown(kwargs: dict[str, Any], method: str) -> None:
    if kwargs:
        raise TypeError(f"unexpected arguments for {method!r}: {sorted(kwargs)}")


class GeocodeClusters(Generic[C]):
    """The candidates of a :class:`Geocode` (or any
    :class:`~errorgeopy.CandidateCollection`) organised into clusters of
    nearby answers. Iterating yields :class:`Cluster` objects, largest
    first.
    """

    def __init__(
        self, geocode: C, method: ClusterMethod = "dbscan", **kwargs: Any
    ) -> None:
        self._geocode = geocode
        kwargs = dict(kwargs)
        if (
            method == "hierarchical"
            and kwargs.get("distance") is None
            and kwargs.get("n_clusters") is None
        ):
            self._labeller = _natural_labeller(geocode, kwargs)
        else:
            self._labeller = _resolve_method(method, kwargs)
        self._labels: NDArray[np.int64] | None = None
        self._clusters: list[Cluster[C]] | None = None

    def __len__(self) -> int:
        return len(self.clusters)

    def __str__(self) -> str:
        return "\n".join(str(c.members) for c in self.clusters)

    def __repr__(self) -> str:
        return f"GeocodeClusters({self.clusters!r})"

    def __getitem__(self, index: int) -> Cluster[C]:
        return self.clusters[index]

    def __iter__(self) -> Iterator[Cluster[C]]:
        return iter(self.clusters)

    @property
    def geocode(self) -> C:
        """The collection that was clustered."""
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
    def clusters(self) -> list[Cluster[C]]:
        """A list of :class:`Cluster` objects, largest cluster first. Empty
        if there are no candidates.
        """
        if self._clusters is None:
            self._compute()
        assert self._clusters is not None
        return self._clusters

    @property
    def noise(self) -> C:
        """The candidates that belong to no cluster: with DBSCAN and
        ``min_samples`` above 1, or a clustering function that labels some
        ``-1``.
        """
        return self._geocode._new(
            c
            for c, label in zip(self._geocode, self.labels, strict=True)
            if label == -1
        )

    @property
    def geometry_collection(self) -> GeometryCollection:
        """``GeometryCollection`` of clusters as multipoint geometries."""
        return GeometryCollection([c.members.multipoint for c in self.clusters])

    @property
    def medoids(self) -> list[Candidate]:
        """The medoid of each cluster, largest cluster first: one
        representative answer per group of agreeing answers."""
        return [c.medoid for c in self.clusters]

    @property
    def cluster_centres(self) -> MultiPoint:
        """``MultiPoint`` of the :attr:`medoids`."""
        return MultiPoint([c.medoid.geometry for c in self.clusters])

    def features(self) -> list[dict[str, Any]]:
        """The candidates as GeoJSON Feature dictionaries, with ``provider``,
        ``rank``, ``address``, ``precision``, ``confidence`` and ``cluster``
        (the label, ``-1`` for noise) properties."""
        return [
            c.feature(cluster=int(label), **self._geocode._query_property())
            for c, label in zip(self._geocode, self.labels, strict=True)
        ]

    @property
    def __geo_interface__(self) -> dict[str, Any]:
        """A GeoJSON FeatureCollection of the candidates, each carrying its
        cluster label, with the clustered collection's ``asked``,
        ``answered``, ``no_match`` and ``failed`` members when known (see
        :meth:`CandidateCollection.__geo_interface__
        <errorgeopy.CandidateCollection>`)."""
        return {
            "type": "FeatureCollection",
            "features": self.features(),
            **self._geocode._response_members(),
        }

    def to_geojson(self, **kwargs: Any) -> str:
        """The labelled candidates as a GeoJSON FeatureCollection string.
        Keyword arguments go to ``json.dumps``."""
        return json.dumps(self.__geo_interface__, **kwargs)

    def to_geodataframe(self) -> GeoDataFrame:
        """The candidates as a ``geopandas.GeoDataFrame`` in WGS84, as
        :meth:`CandidateCollection.to_geodataframe` with a ``cluster``
        column holding each candidate's label (``-1`` for noise). Needs
        geopandas: ``pip install "errorgeopy[geopandas]"``.
        """
        return _geodataframe(self.features(), self._geocode._columns("cluster"))

    def explore(
        self,
        *,
        tiles: str | None = _utils.DEFAULT_TILES,
        hull: bool = True,
        circle: bool = True,
        ellipse: bool = True,
        medoid_circle: bool = True,
        boxes: bool = True,
        m: folium.Map | None = None,
    ) -> folium.Map:
        """A ``folium.Map`` of the candidates coloured by cluster (noise
        grey), as :meth:`CandidateCollection.explore` otherwise. Needs
        folium: ``pip install "errorgeopy[map]"``.
        """
        from errorgeopy import explore

        return explore.explore(
            self._geocode,
            labels=[int(label) for label in self.labels],
            tiles=tiles,
            hull=hull,
            circle=circle,
            ellipse=ellipse,
            medoid_circle=medoid_circle,
            boxes=boxes,
            m=m,
        )

    def _compute(self) -> None:
        geocode = self._geocode
        n = len(geocode)
        if n == 0:
            self._labels = np.empty(0, dtype=np.int64)
            self._clusters = []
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
        clusters: list[Cluster[C]] = []
        for new_label, members in enumerate(ordered):
            labels[members] = new_label
            clusters.append(
                Cluster(new_label, geocode._new(geocode.candidates[i] for i in members))
            )
        self._labels = labels
        self._clusters = clusters
