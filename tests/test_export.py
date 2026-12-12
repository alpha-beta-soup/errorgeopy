"""Exports that need optional packages: GeoDataFrames (geopandas)."""

from __future__ import annotations

import sys

import pytest

from errorgeopy import Geocode, ReverseGeocode
from errorgeopy.candidate import PROPERTY_COLUMNS

from .conftest import make_candidate

gpd = pytest.importorskip("geopandas")


def test_to_geodataframe(high_street):
    gdf = Geocode(high_street, query="High Street, Lower Hutt").to_geodataframe()
    assert isinstance(gdf, gpd.GeoDataFrame)
    assert gdf.crs == "EPSG:4326"
    assert list(gdf.columns) == [*PROPERTY_COLUMNS, "query", "geometry"]
    assert len(gdf) == len(high_street)
    assert list(gdf["provider"]) == [c.provider for c in high_street]
    assert list(gdf["rank"]) == [0, 1, 2, 3, 0, 0, 0]
    assert list(gdf["address"]) == [c.address for c in high_street]
    assert set(gdf["precision"]) == {"unknown"}
    assert gdf["confidence"].isna().all()
    assert set(gdf["query"]) == {"High Street, Lower Hutt"}
    first = gdf.geometry.iloc[0]
    assert (first.x, first.y) == (174.9673, -41.166847)
    assert gdf.geometry.name == "geometry"


def test_to_geodataframe_without_query(high_street):
    gdf = Geocode(high_street).to_geodataframe()
    assert "query" not in gdf.columns
    assert list(gdf.columns) == [*PROPERTY_COLUMNS, "geometry"]


def test_to_geodataframe_empty():
    gdf = Geocode().to_geodataframe()
    assert len(gdf) == 0
    assert list(gdf.columns) == [*PROPERTY_COLUMNS, "geometry"]
    assert gdf.crs == "EPSG:4326"
    labelled = Geocode(query="x").clusters().to_geodataframe()
    assert list(labelled.columns) == [*PROPERTY_COLUMNS, "cluster", "query", "geometry"]


def test_to_geodataframe_keeps_properties(petone):
    c = make_candidate("a", -41.0, 174.0, "X")
    gdf = ReverseGeocode([c, *petone], query=(-41.0, 174.0)).to_geodataframe()
    assert gdf["query"].iloc[0] == str((-41.0, 174.0))
    assert isinstance(gdf.to_json(), str)


def test_clusters_to_geodataframe(high_street):
    clusters = Geocode(high_street, query="q").clusters()
    gdf = clusters.to_geodataframe()
    assert list(gdf.columns) == [*PROPERTY_COLUMNS, "cluster", "query", "geometry"]
    assert list(gdf["cluster"]) == [int(label) for label in clusters.labels]
    assert gdf["cluster"].dtype.kind == "i"
    # the same rows as the plain export, plus the label
    plain = clusters.geocode.to_geodataframe()
    assert gdf.drop(columns="cluster").equals(plain)


def test_to_geodataframe_needs_geopandas(monkeypatch, high_street):
    monkeypatch.setitem(sys.modules, "geopandas", None)  # makes the import fail
    with pytest.raises(ImportError, match=r"errorgeopy\[geopandas\]"):
        Geocode(high_street).to_geodataframe()
