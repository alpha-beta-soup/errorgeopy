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
    for fill, label in zip(fills, clusters.labels):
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
