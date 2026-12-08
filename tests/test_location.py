import math

import pytest
import shapely
from geopy.point import Point as GeopyPoint
from shapely.geometry import GeometryCollection, MultiPoint, Point, Polygon

from errorgeopy import Location, LocationClusters
from errorgeopy.utils import Cluster

from .conftest import make_location


def test_construction_and_members(high_street):
    loc = Location(high_street)
    assert len(loc) == 7
    assert bool(loc)
    assert loc.locations == high_street
    assert loc[0] is high_street[0]
    assert list(loc) == high_street
    assert all(isinstance(p, GeopyPoint) for p in loc.points)
    assert loc.addresses[0] == "High Street, Taita, Lower Hutt"
    assert str(loc).splitlines() == loc.addresses
    assert "Location(" in repr(loc)


def test_construction_accepts_none_single_or_iterable(high_street):
    assert len(Location()) == 0
    assert len(Location(None)) == 0
    assert len(Location(high_street[0])) == 1
    assert len(Location(tuple(high_street))) == 7
    assert not Location()


def test_construction_rejects_non_locations():
    with pytest.raises(TypeError):
        Location(["not a location"])
    with pytest.raises(TypeError):
        Location([Point(0, 0)])


def test_setitem_validates_and_invalidates_cache(high_street):
    loc = Location(high_street[:3])
    before = loc.centroid
    with pytest.raises(TypeError):
        loc[0] = "nope"
    loc[0] = high_street[6]
    assert not loc.centroid.equals(before)


def test_equality(high_street):
    assert Location(high_street) == Location(list(high_street))
    assert Location(high_street[:3]) != Location(high_street[:4])
    assert Location(high_street) != "something else"


def test_empty_location_properties_are_none():
    loc = Location()
    assert loc.multipoint is None
    assert loc.centroid is None
    assert loc.most_central_location is None
    assert loc.mbc is None
    assert loc.mbc_radius is None
    assert loc.convex_hull is None
    assert loc.concave_hull is None
    assert loc.get_concave_hull() is None
    assert loc.clusters is None
    assert loc.get_clusters() is None
    assert loc.__geo_interface__["type"] == "MultiPoint"


def test_multipoint_is_wgs84_with_altitude(high_street):
    mp = Location(high_street).multipoint
    assert isinstance(mp, MultiPoint)
    assert len(mp.geoms) == 7
    first = mp.geoms[0]
    assert first.x == pytest.approx(174.9673)
    assert first.y == pytest.approx(-41.166847)
    assert first.z == 0
    assert Location(high_street).__geo_interface__ == mp.__geo_interface__


def test_centroid_is_geographic_and_inside_hull(high_street):
    loc = Location(high_street)
    c = loc.centroid
    assert isinstance(c, Point)
    assert -42 < c.y < -41 and 174 < c.x < 175
    assert loc.convex_hull.contains(c)


def test_most_central_location_is_a_member(high_street):
    loc = Location(high_street)
    mc = loc.most_central_location
    assert isinstance(mc, Point)
    assert any(mc.equals(p) for p in loc._shapely_points())


def test_minimum_candidates_for_geometry(high_street):
    one = Location(high_street[:1])
    assert one.centroid.equals(Point(174.9673, -41.166847))
    assert one.mbc is None
    assert one.mbc_radius is None
    assert one.convex_hull is None
    assert one.concave_hull is None
    two = Location(high_street[:2])
    assert isinstance(two.mbc, Polygon)
    assert two.convex_hull is None
    three = Location(high_street[:3])
    assert isinstance(three.convex_hull, Polygon)
    assert three.concave_hull is None
    four = Location(high_street[:4])
    assert isinstance(four.concave_hull, Polygon)


def test_mbc_radius_is_metres(high_street):
    loc = Location(high_street[:2])
    # Taita to Boulcott is roughly 5.6 km apart, so the radius is ~2.8 km
    assert 2500 < loc.mbc_radius < 3100
    # and the minimum bounding circle contains both points. The circle is a
    # polygon approximation whose chords sag inside the true circle by a few
    # metres, so allow a tolerance of ~20 m (in degrees).
    assert all(loc.mbc.buffer(2e-4).contains(p) for p in loc._shapely_points())


def test_mbc_is_metric_not_degrees(high_street):
    """At 41 degrees south a degree of longitude is much shorter than a degree
    of latitude, so a circle computed in metres is an ellipse in degrees."""
    loc = Location(high_street)
    minx, miny, maxx, maxy = loc.mbc.bounds
    assert (maxx - minx) / (maxy - miny) == pytest.approx(
        1 / math.cos(math.radians(41.2)), rel=0.02
    )


def test_coincident_candidates(high_street):
    loc = Location([high_street[0]] * 3)
    assert loc.mbc_radius == 0
    assert loc.mbc.is_empty
    assert loc.convex_hull.geom_type == "Point"
    assert loc.centroid.equals(Point(174.9673, -41.166847))
    assert [len(c.location) for c in loc.clusters] == [3]


def test_convex_hull_contains_all_points(high_street):
    loc = Location(high_street)
    hull = loc.convex_hull
    assert isinstance(hull, Polygon)
    assert all(hull.buffer(1e-9).contains(p) for p in loc._shapely_points())


def test_concave_hull_ratio(high_street):
    loc = Location(high_street)
    assert loc.get_concave_hull(ratio=1.0).equals_exact(loc.convex_hull, 1e-9)
    tight = loc.get_concave_hull(ratio=0.1)
    assert tight.area <= loc.convex_hull.area + 1e-12
    assert loc.concave_hull.equals_exact(loc.get_concave_hull(), 1e-12)


def test_default_clusters(high_street):
    loc = Location(high_street)
    clusters = loc.clusters
    assert isinstance(clusters, LocationClusters)
    assert clusters.location is loc
    assert len(clusters) == len(clusters.clusters)
    assert all(isinstance(c, Cluster) for c in clusters)
    sizes = [len(c.location) for c in clusters]
    assert sizes == sorted(sizes, reverse=True), "largest cluster first"
    assert [c.label for c in clusters] == list(range(len(clusters)))
    assert sum(sizes) == 7, "every candidate belongs to a cluster"
    assert all(isinstance(c.location, Location) for c in clusters)
    # Taita and Manor Park are ~600 m apart: a cluster at the default 1 km
    assert sizes[0] == 2
    assert any(
        {"High Street, Taita, Lower Hutt", "High Street, Manor Park, Lower Hutt"}
        == set(c.location.addresses)
        for c in clusters
    )


def test_cluster_centroid_is_a_member(high_street):
    for cluster in Location(high_street).clusters:
        assert any(
            cluster.centroid.equals(p) for p in cluster.location._shapely_points()
        )


def test_cluster_epsilon_in_metres(high_street):
    loc = Location(high_street)
    assert [len(c.location) for c in loc.get_clusters(epsilon=10)] == [1] * 7
    assert [len(c.location) for c in loc.get_clusters(epsilon=50_000)] == [7]


def test_cluster_methods(high_street):
    loc = Location(high_street)
    for method in ("dbscan", "mean_shift", "affinity_propagation"):
        clusters = loc.get_clusters(method)
        assert len(clusters) >= 1
        assert sum(len(c.location) for c in clusters) == 7
    with pytest.raises(ValueError):
        loc.get_clusters("kmeans")

    def custom(location, callback, **kwargs):
        return [Cluster(0, location.centroid, callback(location.locations))]

    assert len(loc.get_clusters(custom)) == 1


def test_cluster_geometries(high_street):
    clusters = Location(high_street).clusters
    assert isinstance(clusters.geometry_collection, GeometryCollection)
    assert len(clusters.geometry_collection.geoms) == len(clusters)
    assert isinstance(clusters.cluster_centres, MultiPoint)
    assert len(clusters.cluster_centres.geoms) == len(clusters)
    assert clusters.__geo_interface__["type"] == "GeometryCollection"
    assert str(clusters).count("High") == 7
    assert "LocationClusters(" in repr(clusters)


def test_too_few_candidates_to_cluster(high_street):
    assert len(Location(high_street[:1]).clusters) == 0
    assert Location(high_street[:1]).clusters.clusters == []


def test_results_are_valid_geojson_like(high_street):
    loc = Location(high_street)
    for geom in (loc.multipoint, loc.mbc, loc.convex_hull, loc.concave_hull):
        assert shapely.is_valid(geom)
        assert geom.__geo_interface__["type"]


def test_altitude_passes_through():
    loc = Location(
        [
            make_location("a", -41.0, 174.0),
            make_location("b", -41.1, 174.1),
        ]
    )
    loc.locations[0].point.altitude = 1.5
    assert loc.multipoint.geoms[0].z == 1.5
    assert loc.mbc_radius > 0
