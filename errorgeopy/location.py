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

from functools import wraps
from typing import Optional

import shapely
from geopy.location import Location as GeopyLocation
from shapely.geometry import GeometryCollection, MultiPoint, Point

from errorgeopy import utils


def _check_points_exist(func):
    """Returns None if the Location has no candidate points."""

    @wraps(func)
    def inner(self, *args, **kwargs):
        if not self.points:
            return None
        return func(self, *args, **kwargs)

    return inner


def _check_minimum(n):
    """Returns None if the Location has fewer than ``n`` candidates."""

    def decorator(func):
        @wraps(func)
        def inner(self, *args, **kwargs):
            if len(self) < n:
                return None
            return func(self, *args, **kwargs)

        return inner

    return decorator


class Location:
    """Represents a collection of parsed geocoder responses, each of which is a
    ``geopy.location.Location``, representing the results of different
    geocoding services for the same query.

    Geometric properties (``centroid``, ``mbc``, ``convex_hull``,
    ``concave_hull``, ``clusters``) are computed in a local azimuthal
    equidistant projection centred on the candidates, so distances are in
    metres, and are returned in WGS84 longitude/latitude.
    """

    @utils.check_location_type
    def __init__(self, locations=None):
        self._locations = list(locations)
        self._cache = {}

    def __str__(self):
        return "\n".join(self.addresses)

    def __repr__(self):
        return f"Location({self._locations!r})"

    def __getitem__(self, index):
        return self._locations[index]

    def __setitem__(self, index, value):
        if not isinstance(value, GeopyLocation):
            raise TypeError("Location members must be geopy.location.Location")
        self._locations[index] = value
        self._cache.clear()

    def __iter__(self):
        return iter(self._locations)

    def __eq__(self, other):
        if not isinstance(other, Location):
            return NotImplemented
        return self.locations == other.locations

    def __ne__(self, other):
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __len__(self):
        return len(self._locations)

    def __bool__(self):
        return bool(self._locations)

    @property
    def __geo_interface__(self):
        mp = self.multipoint
        return (mp if mp is not None else MultiPoint()).__geo_interface__

    def _polygonisable(self) -> bool:
        return len(self._locations) > 1

    # ------------------------------------------------------------------ #
    # Raw members
    # ------------------------------------------------------------------ #

    @property
    def locations(self) -> list:
        """The sequence of ``geopy.location.Location`` objects."""
        return self._locations

    @property
    def addresses(self) -> list:
        """``geopy.location.Location.address`` for all candidates, as a list
        of strings.
        """
        return [loc.address for loc in self._locations]

    @property
    def points(self) -> list:
        """A list of ``geopy.point.Point`` objects representing the candidate
        locations. These are geodetic points, with latitude, longitude, and
        altitude (in kilometres, when supported by providers; defaults to 0).
        """
        return [loc.point for loc in self._locations]

    # ------------------------------------------------------------------ #
    # Projection
    # ------------------------------------------------------------------ #

    def _projection(self):
        """``(forward, inverse)`` functions between WGS84 and a local
        azimuthal equidistant projection centred on the candidates.
        """
        if "projection" not in self._cache:
            lons = [p.longitude for p in self.points]
            lats = [p.latitude for p in self.points]
            crs = utils.local_crs(sum(lons) / len(lons), sum(lats) / len(lats))
            self._cache["projection"] = utils.projection_functions(crs)
        return self._cache["projection"]

    def _to_local(self, geom):
        return utils.project(geom, self._projection()[0])

    def _to_wgs84(self, geom):
        return utils.project(geom, self._projection()[1])

    def _shapely_points(self) -> list:
        """Candidate points as 3D ``shapely.geometry.Point`` objects in
        WGS84 (x=longitude, y=latitude, z=altitude).
        """
        return utils.array_geopy_points_to_shapely_points(self.points)

    def _tuple_points(self) -> list:
        """Candidate points as (longitude, latitude, altitude) tuples."""
        return utils.array_geopy_points_to_xyz_tuples(self.points)

    def _projected_points(self) -> list:
        """Candidate points as 2D ``shapely.geometry.Point`` objects in the
        local projection, in metres.
        """
        if "projected" not in self._cache:
            self._cache["projected"] = [
                self._to_local(Point(p.longitude, p.latitude)) for p in self.points
            ]
        return self._cache["projected"]

    # ------------------------------------------------------------------ #
    # Geometry
    # ------------------------------------------------------------------ #

    @property
    @_check_points_exist
    def multipoint(self) -> Optional[MultiPoint]:
        """A ``shapely.geometry.MultiPoint`` of the candidates, in WGS84."""
        return MultiPoint(self._shapely_points())

    @property
    @_check_points_exist
    def centroid(self) -> Optional[Point]:
        """A ``shapely.geometry.Point`` at the geometric centre of all
        candidates, computed in metres and returned in WGS84.
        """
        return self._to_wgs84(MultiPoint(self._projected_points()).centroid)

    @property
    @_check_points_exist
    def most_central_location(self) -> Optional[Point]:
        """A ``shapely.geometry.Point`` representing the candidate that is
        nearest to the geometric centre of all of the candidates.
        """
        projected = self._projected_points()
        index = utils.index_of_nearest(projected, MultiPoint(projected).centroid)
        return self._shapely_points()[index]

    @property
    @_check_minimum(2)
    def mbc(self):
        """The minimum bounding circle of the candidates as a
        ``shapely.geometry.Polygon`` in WGS84. Needs at least two candidates,
        or else this property is None. If all candidates coincide the result
        is an empty polygon (see :attr:`mbc_radius`, which is then 0).
        """
        circle = shapely.minimum_bounding_circle(MultiPoint(self._projected_points()))
        return self._to_wgs84(circle)

    @property
    @_check_minimum(2)
    def mbc_radius(self) -> Optional[float]:
        """The radius in metres of the minimum bounding circle of the
        candidates: a single-number summary of how far apart the geocoders'
        answers are. Needs at least two candidates, or else None.
        """
        return float(
            shapely.minimum_bounding_radius(MultiPoint(self._projected_points()))
        )

    @property
    @_check_minimum(4)
    def concave_hull(self):
        """A concave hull of the candidates as a ``shapely.geometry.Polygon``
        in WGS84, using the default ``ratio`` of :meth:`get_concave_hull`.
        Needs at least four candidates, or else this property is None.
        """
        return self.get_concave_hull()

    @_check_minimum(4)
    def get_concave_hull(self, ratio: float = 0.3, allow_holes: bool = False):
        """A concave hull of the candidates as a ``shapely.geometry.Polygon``
        in WGS84, computed with ``shapely.concave_hull`` in the local
        projection. Needs at least four candidates, or else returns None.

        Kwargs:
            ratio (float): between 0 and 1. Higher values are closer to the
                convex hull; 1 is the convex hull. Defaults to 0.3.
            allow_holes (bool): whether the hull may contain holes.
        """
        hull = shapely.concave_hull(
            MultiPoint(self._projected_points()), ratio=ratio, allow_holes=allow_holes
        )
        return self._to_wgs84(hull)

    @property
    @_check_minimum(3)
    def convex_hull(self):
        """A convex hull of the candidates as a ``shapely.geometry.Polygon``
        in WGS84. Needs at least three candidates, or else this property is
        None. If the candidates are collinear the result degenerates to a
        ``LineString``.
        """
        return self._to_wgs84(MultiPoint(self._projected_points()).convex_hull)

    # ------------------------------------------------------------------ #
    # Clustering
    # ------------------------------------------------------------------ #

    @property
    @_check_points_exist
    def clusters(self) -> "Optional[LocationClusters]":
        """Clusters identified in the candidates with the default method
        (DBSCAN, 1 km neighbourhood), as an
        ``errorgeopy.location.LocationClusters`` object. See
        :meth:`get_clusters` to choose the method or its parameters.
        """
        return LocationClusters(self)

    @_check_points_exist
    def get_clusters(self, method="dbscan", **kwargs) -> "Optional[LocationClusters]":
        """Clusters identified in the candidates, as an
        ``errorgeopy.location.LocationClusters`` object.

        Kwargs:
            method (str or callable): ``"dbscan"`` (default),
                ``"mean_shift"``, ``"affinity_propagation"``, or a callable
                with the signature of ``errorgeopy.utils.dbscan``.
            Remaining keyword arguments are passed to the clustering function;
            distances are in metres (e.g. ``epsilon=500`` for DBSCAN).
        """
        return LocationClusters(self, method=method, **kwargs)


class LocationClusters:
    """Represents clusters of candidate locations identified from an
    ``errorgeopy.location.Location`` object, which itself is one coherent
    collection of responses from multiple geocoding services for the same
    query.
    """

    def __init__(self, location: Location, method="dbscan", **kwargs):
        self._location = location
        self._method = utils.resolve_cluster_method(method)
        self._kwargs = kwargs
        self._clusters = None

    def __len__(self):
        return len(self.clusters)

    def __str__(self):
        return "\n".join(str(c.location) for c in self.clusters)

    def __repr__(self):
        return f"LocationClusters({self.clusters!r})"

    def __getitem__(self, index):
        return self.clusters[index]

    def __iter__(self):
        return iter(self.clusters)

    @property
    def __geo_interface__(self):
        return self.geometry_collection.__geo_interface__

    @property
    def location(self) -> Location:
        """The ``Location`` that was clustered."""
        return self._location

    @property
    def clusters(self) -> list:
        """A list of ``errorgeopy.utils.Cluster`` named tuples, largest
        cluster first. May be empty if no clusters can be determined (fewer
        than two candidates).
        """
        if self._clusters is None:
            if len(self._location) < 2:
                self._clusters = []
            else:
                self._clusters = utils.get_clusters(
                    self._location, Location, method=self._method, **self._kwargs
                )
        return self._clusters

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
