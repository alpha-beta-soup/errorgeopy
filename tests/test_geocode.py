import json
import math
from typing import Any

import numpy as np
import pytest
import shapely
from pyproj import Geod
from shapely.geometry import GeometryCollection, MultiPoint, Point, Polygon

from errorgeopy import Candidate, Cluster, ClusterMethod, Geocode, GeocodeClusters

from .conftest import make_candidate, some


def test_empty_location_properties_are_none():
    loc = Geocode()
    assert loc.multipoint is None
    assert loc.centroid is None
    assert loc.medoid is None
    assert loc.mbc is None
    assert loc.mbc_radius is None
    assert loc.convex_hull is None
    assert loc.concave_hull() is None
    assert loc.concave_hull() is None
    assert len(loc.clusters()) == 0
    assert loc.clusters().labels.tolist() == []
    assert len(loc.clusters()) == 0
    assert loc.__geo_interface__["type"] == "FeatureCollection"


def test_multipoint_is_wgs84_with_altitude(high_street):
    mp = Geocode(high_street).multipoint
    assert isinstance(mp, MultiPoint)
    assert len(mp.geoms) == 7
    first = mp.geoms[0]
    assert first.x == pytest.approx(174.9673)
    assert first.y == pytest.approx(-41.166847)
    assert first.z == 0


def test_centroid_is_geographic_and_inside_hull(high_street):
    loc = Geocode(high_street)
    c = loc.centroid
    assert isinstance(c, Point)
    assert -42 < c.y < -41 and 174 < c.x < 175
    assert some(loc.convex_hull).contains(c)


def test_medoid_is_a_member(high_street):
    loc = Geocode(high_street)
    medoid = loc.medoid
    assert isinstance(medoid, Candidate)
    assert medoid in high_street
    assert medoid.geometry.distance(some(loc.centroid)) == min(
        p.distance(some(loc.centroid)) for p in loc._shapely_points()
    )


def test_minimum_candidates_for_geometry(high_street):
    one = Geocode(high_street[:1])
    assert some(one.centroid).equals(Point(174.9673, -41.166847))
    assert one.mbc is None
    assert one.mbc_radius is None
    assert one.convex_hull is None
    assert one.concave_hull() is None
    two = Geocode(high_street[:2])
    assert isinstance(two.mbc, Polygon)
    assert two.convex_hull is None
    three = Geocode(high_street[:3])
    assert isinstance(three.convex_hull, Polygon)
    assert three.concave_hull() is None
    four = Geocode(high_street[:4])
    assert isinstance(four.concave_hull(), Polygon)


def test_medoid_distances(high_street):
    loc = Geocode(high_street)
    distances = loc.medoid_distances
    assert len(distances) == 7
    assert distances[high_street.index(some(loc.medoid))] == 0
    assert all(d >= 0 for d in distances)
    # distances in the local projection agree with geodesic distances
    geod = Geod(ellps="WGS84")
    medoid = some(loc.medoid).point
    for c, d in zip(high_street, distances, strict=True):
        _, _, expected = geod.inv(
            medoid.longitude, medoid.latitude, c.point.longitude, c.point.latitude
        )
        assert d == pytest.approx(expected, rel=1e-3, abs=1)
    assert Geocode().medoid_distances == []
    assert Geocode(high_street[:1]).medoid_distances == [0]


def test_agreement(high_street):
    loc = Geocode(high_street)
    assert loc.agreement(10) == pytest.approx(1 / 7), "nobody agrees"
    assert loc.agreement(50_000) == 1.0, "everybody agrees"
    # the medoid is Boulcott; Central and Lower Hutt 5010 are 1.2-1.3 km
    # from it, Avalon and Petone 3-3.6 km, Taita and Manor Park 5.6-5.9 km
    assert loc.agreement() == some(loc.agreement(1000)) == pytest.approx(1 / 7)
    assert loc.agreement(1500) == pytest.approx(3 / 7)
    assert loc.agreement(4000) == pytest.approx(5 / 7)
    assert (
        some(loc.agreement(500))
        <= some(loc.agreement(1500))
        <= some(loc.agreement(5000))
    )
    # consistent with the medoid distances
    assert loc.agreement(1500) == sum(d <= 1500 for d in loc.medoid_distances) / 7
    assert Geocode().agreement() is None
    assert Geocode(high_street[:1]).agreement() is None
    assert Geocode([high_street[0]] * 3).agreement(0) == 1.0
    with pytest.raises(ValueError):
        loc.agreement(-1)
    # composes with the other views
    assert some(loc.first_choices().agreement(2000)) == pytest.approx(2 / 4)
    assert some(loc.first_choices().agreement(3000)) == pytest.approx(3 / 4)
    assert isinstance(loc.clusters()[0].members.agreement(1), float)


def test_mbc_radius_is_metres(high_street):
    loc = Geocode(high_street[:2])
    # Taita to Boulcott is roughly 5.6 km apart, so the radius is ~2.8 km
    assert 2500 < some(loc.mbc_radius) < 3100
    # and the minimum bounding circle contains both points. The circle is a
    # polygon approximation whose chords sag inside the true circle by a few
    # metres, so allow a tolerance of ~20 m (in degrees).
    assert all(some(loc.mbc).buffer(2e-4).contains(p) for p in loc._shapely_points())


def test_mbc_is_metric_not_degrees(high_street):
    """At 41 degrees south a degree of longitude is much shorter than a degree
    of latitude, so a circle computed in metres is an ellipse in degrees."""
    loc = Geocode(high_street)
    minx, miny, maxx, maxy = some(loc.mbc).bounds
    assert (maxx - minx) / (maxy - miny) == pytest.approx(
        1 / math.cos(math.radians(41.2)), rel=0.02
    )


def test_coincident_candidates(high_street):
    loc = Geocode([high_street[0]] * 3)
    assert loc.mbc_radius == 0
    assert some(loc.mbc).is_empty
    assert some(loc.convex_hull).geom_type == "Point"
    assert some(loc.centroid).equals(Point(174.9673, -41.166847))
    assert [len(c) for c in loc.clusters()] == [3]


def test_convex_hull_contains_all_points(high_street):
    loc = Geocode(high_street)
    hull = loc.convex_hull
    assert isinstance(hull, Polygon)
    assert all(hull.buffer(1e-9).contains(p) for p in loc._shapely_points())


def test_concave_hull_ratio(high_street):
    loc = Geocode(high_street)
    assert some(loc.concave_hull(ratio=1.0)).equals_exact(loc.convex_hull, 1e-9)
    tight = loc.concave_hull(ratio=0.1)
    assert some(tight).area <= some(loc.convex_hull).area + 1e-12
    assert some(loc.concave_hull()).equals_exact(loc.concave_hull(), 1e-12)


def test_default_clusters(high_street):
    loc = Geocode(high_street)
    clusters = loc.clusters()
    assert isinstance(clusters, GeocodeClusters)
    assert clusters.geocode is loc
    assert len(clusters) == len(clusters.clusters)
    assert all(isinstance(c, Cluster) for c in clusters)
    sizes = [len(c.members) for c in clusters]
    assert sizes == sorted(sizes, reverse=True), "largest cluster first"
    assert [c.label for c in clusters] == list(range(len(clusters)))
    assert sum(sizes) == 7, "every candidate belongs to a cluster"
    assert all(isinstance(c.members, Geocode) for c in clusters)
    # Taita and Manor Park are ~600 m apart: a cluster at the default 1 km
    assert sizes[0] == 2
    assert any(
        {"High Street, Taita, Lower Hutt", "High Street, Manor Park, Lower Hutt"}
        == set(c.members.addresses)
        for c in clusters
    )


def test_cluster_provenance(high_street):
    clusters = Geocode(high_street).clusters(epsilon=2000)
    # Boulcott (Nominatim), Lower Hutt 5010 (ArcGIS) and Central (Photon) are
    # within 2 km of each other: three providers agree.
    agreeing = clusters[0]
    assert agreeing.providers == ["Nominatim", "ArcGIS", "Photon"]
    assert len(agreeing) == 3
    assert all(c.providers == c.members.providers for c in clusters)
    assert sum(len(c.providers) for c in clusters) >= len(clusters)


def test_cluster_properties(high_street):
    cluster = Geocode(high_street).clusters()[0]
    assert isinstance(cluster.centroid, Point)
    assert cluster.centroid.equals(some(cluster.members.centroid))
    assert isinstance(cluster.medoid, Candidate)
    assert cluster.medoid in cluster.members
    assert len(cluster) == len(cluster.members)
    with pytest.raises(ValueError):
        Cluster(0, Geocode())


def test_cluster_medoid_is_a_member(high_street):
    for cluster in Geocode(high_street).clusters():
        assert any(
            cluster.medoid.geometry.equals(p) for p in cluster.members._shapely_points()
        )


def test_cluster_epsilon_in_metres(high_street):
    loc = Geocode(high_street)
    assert [len(c.members) for c in loc.clusters(epsilon=10)] == [1] * 7
    assert [len(c.members) for c in loc.clusters(epsilon=50_000)] == [7]


def test_cluster_methods(high_street):
    loc = Geocode(high_street)
    cases: list[tuple[ClusterMethod, dict[str, Any]]] = [
        ("dbscan", {}),
        ("dbscan", {"epsilon": 2000, "min_samples": 2}),
        ("hierarchical", {}),
        ("hierarchical", {"linkage": "single", "distance": 2000}),
        ("hierarchical", {"n_clusters": 3}),
    ]
    for method, kwargs in cases:
        clusters = loc.clusters(method, **kwargs)
        assert len(clusters) >= 1
        assert (
            len(clusters) + len(clusters.noise) == 7
            or sum(map(len, clusters)) + len(clusters.noise) == 7
        )
    assert len(loc.clusters("hierarchical", n_clusters=3)) == 3
    with pytest.raises(ValueError):
        loc.clusters("kmeans")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        loc.clusters("dbscan", bandwidth=3)
    with pytest.raises(ValueError):
        _ = loc.clusters("hierarchical", distance=1, n_clusters=2).clusters

    def custom(X, offset=0):
        assert X.shape == (7, 2)
        return np.arange(len(X)) % 2 + offset

    assert [len(c) for c in loc.clusters(custom)] == [4, 3]
    assert [len(c) for c in loc.clusters(custom, offset=5)] == [4, 3]
    with pytest.raises(ValueError):
        _ = loc.clusters(lambda X: np.zeros(3, dtype=np.int64)).clusters


def test_dbscan_noise(high_street):
    clusters = Geocode(high_street).clusters("dbscan", epsilon=1000, min_samples=2)
    assert len(clusters) == 2
    assert len(clusters.noise) == 3
    labels = clusters.labels
    assert (labels == -1).sum() == 3
    assert sorted(set(labels.tolist())) == [-1, 0, 1]


def test_labels_match_clusters(high_street):
    loc = Geocode(high_street)
    clusters = loc.clusters()
    for cluster in clusters:
        members = [
            loc.candidates[i] for i in np.flatnonzero(clusters.labels == cluster.label)
        ]
        assert members == cluster.members.candidates
    assert len(clusters.noise) == 0


def test_cluster_geometries(high_street):
    clusters = Geocode(high_street).clusters()
    assert isinstance(clusters.geometry_collection, GeometryCollection)
    assert len(clusters.geometry_collection.geoms) == len(clusters)
    assert isinstance(clusters.cluster_centres, MultiPoint)
    assert len(clusters.cluster_centres.geoms) == len(clusters)
    assert clusters.cluster_centres.geoms[0].equals(clusters[0].medoid.geometry)
    assert str(clusters).count("High") == 7
    assert "GeocodeClusters(" in repr(clusters)


def test_cluster_geojson(high_street):
    clusters = Geocode(high_street).clusters(epsilon=1000, min_samples=2)
    fc = clusters.__geo_interface__
    assert fc["type"] == "FeatureCollection"
    assert len(fc["features"]) == 7
    labels = [f["properties"]["cluster"] for f in fc["features"]]
    assert labels == clusters.labels.tolist()
    assert -1 in labels, "noise is labelled -1"
    assert all(isinstance(label, int) for label in labels)
    assert [f["properties"]["provider"] for f in fc["features"]] == [
        c.provider for c in high_street
    ]
    assert json.loads(clusters.to_geojson()) == json.loads(json.dumps(fc))


def test_too_few_candidates_to_cluster(high_street):
    one = Geocode(high_street[:1]).clusters()
    assert len(one) == 1 and len(one[0]) == 1 and one.labels.tolist() == [0]
    assert one[0].centroid.equals(Point(174.9673, -41.166847))
    assert one[0].medoid is high_street[0]


def test_results_are_valid_geojson_like(high_street):
    loc = Geocode(high_street)
    for geom in (loc.multipoint, loc.mbc, loc.convex_hull, loc.concave_hull()):
        assert shapely.is_valid(geom)
        assert some(geom).__geo_interface__["type"]


def test_altitude_passes_through():
    loc = Geocode(
        [
            make_candidate("a", -41.0, 174.0),
            make_candidate("b", -41.1, 174.1),
        ]
    )
    loc[0].point.altitude = 1.5
    assert some(loc.multipoint).geoms[0].z == 1.5
    assert some(loc.mbc_radius) > 0


def test_cluster_medoids() -> None:
    from .conftest import make_candidate

    km = 1 / 111.32
    spots = [0.0, 0.1, 0.2, 10.0, 10.1]
    g = Geocode(
        [make_candidate(f"{x}", 0, x * km, f"P{i}") for i, x in enumerate(spots)]
    )
    clusters = g.clusters(epsilon=1000)
    assert [c.address for c in clusters.medoids] == ["0.1", "10.0"]
    assert clusters.medoids == [c.medoid for c in clusters]
    assert len(clusters.cluster_centres.geoms) == 2
    assert Geocode([]).clusters().medoids == []
