"""The folium map helper (the `map` extra)."""

from __future__ import annotations

import sys
from typing import Any

import pytest

from errorgeopy import Geocode, ReverseGeocode

from .conftest import make_candidate

folium = pytest.importorskip("folium")


def _descendants(element: Any) -> list[Any]:
    """Every folium element nested under ``element``."""
    found = []
    for child in element._children.values():
        found.append(child)
        found.extend(_descendants(child))
    return found


def _of_type(m: Any, cls: type) -> list[Any]:
    return [e for e in _descendants(m) if isinstance(e, cls)]


def _group_names(m: Any) -> list[str]:
    return [g.layer_name for g in _of_type(m, folium.FeatureGroup)]


def test_explore_geocode(high_street):
    result = Geocode(high_street, query="High Street, Lower Hutt")
    m = result.explore()
    assert isinstance(m, folium.Map)
    assert _group_names(m) == [
        "Bounding circle",
        "Convex hull",
        "Ellipse (95%)",
        "Medoid circle (75%)",
        "Candidates",
        "Medoid",
    ]
    # one marker per candidate plus the medoid ring
    assert len(_of_type(m, folium.CircleMarker)) == len(high_street) + 1
    assert len(_of_type(m, folium.LayerControl)) == 1
    html = m.get_root().render()
    for candidate in high_street:
        assert candidate.address in html
    for provider in result.providers:
        assert provider in html
    assert "medoid" in html
    assert "from the medoid" in html
    assert "query point" not in html


def test_explore_colours_by_provider(high_street):
    from errorgeopy.explore import COLOURS

    m = Geocode(high_street).explore()
    markers = _of_type(m, folium.CircleMarker)[: len(high_street)]
    fills = [marker.options["fillColor"] for marker in markers]
    # Nominatim's four answers share a colour; the other three differ
    assert len(set(fills[:4])) == 1
    assert len(set(fills[4:])) == 3
    assert set(fills) <= set(COLOURS)


def test_explore_clusters(high_street):
    from errorgeopy.explore import COLOURS, NOISE_COLOUR

    clusters = Geocode(high_street).clusters("dbscan", min_samples=2)
    m = clusters.explore()
    markers = _of_type(m, folium.CircleMarker)[: len(high_street)]
    fills = [marker.options["fillColor"] for marker in markers]
    for fill, label in zip(fills, clusters.labels, strict=True):
        assert fill == (NOISE_COLOUR if label < 0 else COLOURS[label % len(COLOURS)])
    html = m.get_root().render()
    assert "cluster 0" in html
    assert ("noise" in html) == bool(len(clusters.noise))


def test_explore_reverse(petone):
    query = (-41.2296258, 174.8828724)
    result = ReverseGeocode(petone, query=query)
    m = result.explore()
    assert "Query" in _group_names(m)
    assert len(_of_type(m, folium.PolyLine)) == len(petone)
    assert len(_of_type(m, folium.CircleMarker)) == len(petone) + 2  # medoid, query
    html = m.get_root().render()
    assert "from the query point" in html
    assert "query point" in html


def test_explore_reverse_without_point(petone):
    m = ReverseGeocode(petone).explore()
    assert "Query" not in _group_names(m)
    assert not _of_type(m, folium.PolyLine)


def test_explore_options(high_street):
    m = Geocode(high_street).explore(
        hull=False, circle=False, ellipse=False, medoid_circle=False, tiles=None
    )
    assert _group_names(m) == ["Candidates", "Medoid"]
    assert not _of_type(m, folium.TileLayer)
    assert "grayscale" not in m.get_root().render()
    default = Geocode(high_street).explore()
    assert _of_type(default, folium.TileLayer)
    assert "grayscale" in default.get_root().render()


def test_explore_small_collections():
    one = Geocode([make_candidate("a", -41.0, 174.0)])
    m = one.explore()
    assert _group_names(m) == ["Candidates", "Medoid"]
    assert m.location == [-41.0, 174.0]
    two = Geocode(
        [make_candidate("a", -41.0, 174.0), make_candidate("b", -41.1, 174.1)]
    )
    assert _group_names(two.explore()) == [
        "Bounding circle",
        "Medoid circle (75%)",
        "Candidates",
        "Medoid",
    ], "an ellipse needs three candidates"
    empty = Geocode().explore()
    assert isinstance(empty, folium.Map)
    assert _group_names(empty) == ["Candidates"]


def test_explore_onto_existing_map(high_street, petone):
    m = folium.Map()
    assert Geocode(high_street).explore(m=m) is m
    ReverseGeocode(petone, query=(-41.2296258, 174.8828724)).explore(m=m)
    assert _group_names(m).count("Candidates") == 2
    assert not _of_type(m, folium.LayerControl)


def test_explore_label_count_checked(high_street):
    from errorgeopy.explore import explore

    with pytest.raises(ValueError, match="labels"):
        explore(Geocode(high_street), labels=[0, 1])


def test_explore_saves(tmp_path, high_street):
    path = tmp_path / "map.html"
    Geocode(high_street).explore().save(str(path))
    text = path.read_text()
    assert text.lstrip().startswith("<!DOCTYPE html>")
    assert "Lower Hutt" in text


def test_explore_needs_folium(monkeypatch, high_street):
    import errorgeopy

    # forget the module, so the method imports it (and folium) afresh
    monkeypatch.delitem(sys.modules, "errorgeopy.explore", raising=False)
    monkeypatch.delattr(errorgeopy, "explore", raising=False)
    monkeypatch.setitem(sys.modules, "folium", None)  # makes the import fail
    with pytest.raises(ImportError, match=r"errorgeopy\[map\]"):
        Geocode(high_street).explore()


def test_explore_ellipse_and_medoid_circle(high_street):
    m = Geocode(high_street).explore()
    html = m.get_root().render()
    assert "95% ellipse:" in html and "semi-axes" in html and "bearing" in html
    assert "75% of answers within" in html


def test_explore_provider_boxes(high_street):
    from dataclasses import replace

    boxed = [
        replace(c, bbox=(174.90, -41.21, 174.91, -41.20)) if i < 2 else c
        for i, c in enumerate(high_street)
    ]
    m = Geocode(boxed).explore()
    groups = {g.layer_name: g for g in _of_type(m, folium.FeatureGroup)}
    assert groups["Provider boxes"].show is False, "off until switched on"
    rectangles = _of_type(m, folium.Rectangle)
    assert len(rectangles) == 2, "one per candidate that has a box"
    assert [list(c) for c in rectangles[0].locations] == [
        [-41.21, 174.90],
        [-41.20, 174.91],
    ]
    assert "Provider boxes" not in _group_names(Geocode(high_street).explore())
    assert "Provider boxes" not in _group_names(Geocode(boxed).explore(boxes=False))


def test_explore_leaves_out_shapes_too_large_to_draw(high_street):
    texas = make_candidate("High Point Dr, Round Rock, TX", 30.49, -97.62, "Geocodio")
    m = Geocode([*high_street, texas]).explore()
    names = _group_names(m)
    assert "Bounding circle" not in names and "Ellipse (95%)" not in names
    assert "Bounding circle: too large to draw" in names
    assert "Ellipse (95%): too large to draw" in names
    assert "Convex hull" in names
    # Most answers are in Lower Hutt, so the medoid circle is still drawn.
    assert "Medoid circle (75%)" in names


def _drawn_shapes(m: Any) -> dict[str, Any]:
    """The shape drawn in each layer, by layer name."""
    from shapely.geometry import shape

    shapes = {}
    for group in _of_type(m, folium.FeatureGroup):
        for layer in _of_type(group, folium.GeoJson):
            data = layer.data
            geometry = data["features"][0]["geometry"] if "features" in data else data
            shapes[group.layer_name] = shape(geometry)
    return shapes


def test_explore_draws_across_the_antimeridian_joined_up():
    # Either side of the 180° meridian: drawn about 180, so 180.01 rather
    # than -179.99, with every shape one continuous polygon (the shapes the
    # library returns are split there).
    from dataclasses import replace

    fiji = [(-16.5, 179.99), (-16.5, -179.99), (-16.51, 179.995)]
    candidates = [
        make_candidate(str(i), lat, lon, f"P{i}") for i, (lat, lon) in enumerate(fiji)
    ]
    candidates[1] = replace(candidates[1], bbox=(-179.995, -16.505, -179.985, -16.495))
    result = ReverseGeocode(candidates, query=(-16.5, -179.999))
    m = result.explore()
    shapes = _drawn_shapes(m)
    assert set(shapes) == {
        "Bounding circle",
        "Convex hull",
        "Ellipse (95%)",
        "Medoid circle (75%)",
    }
    for name, geom in shapes.items():
        assert geom.geom_type == "Polygon", name
        assert geom.is_valid, name
        west, _, east, _ = geom.bounds
        assert 179.9 < west < east < 180.1, name
    locations = [marker.location for marker in _of_type(m, folium.CircleMarker)]
    assert all(179.9 < lon < 180.1 for _, lon in locations)
    assert [-16.5, 180.01] in [[lat, round(lon, 6)] for lat, lon in locations]
    query = [lon for _, lon in _of_type(m, folium.PolyLine)[0].locations]
    assert all(179.9 < lon < 180.1 for lon in query)
    (rectangle,) = _of_type(m, folium.Rectangle)
    assert [round(lon, 6) for _, lon in rectangle.locations] == [180.005, 180.015]
    bounds = [b for b in _descendants(m) if type(b).__name__ == "FitBounds"]
    (south_west, north_east) = bounds[0].bounds
    assert 179.9 < south_west[1] < north_east[1] < 180.1
    # The popup still gives the answer's own coordinates.
    assert "-179.990000" in m.get_root().render()


def test_explore_draws_shapes_that_do_not_cross_as_returned(high_street):
    result = Geocode(high_street)
    shapes = _drawn_shapes(result.explore())
    assert shapes["Bounding circle"].equals_exact(result.mbc, 0)
    assert shapes["Convex hull"].equals_exact(result.convex_hull, 0)
    assert shapes["Ellipse (95%)"].equals_exact(result.ellipse(), 0)
    assert shapes["Medoid circle (75%)"].equals_exact(result.medoid_circle(), 0)
