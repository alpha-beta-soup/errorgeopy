"""Draws the README figure: candidate geocodes for one query, their hulls,
minimum bounding circle and clusters, over a greyscale OpenStreetMap basemap,
as a standalone SVG with no plotting dependencies. Run from the repository
root with the package installed::

    python docs/make_figure.py             # fetches basemap tiles
    python docs/make_figure.py --no-basemap

The candidates are the canned "High Street, Lower Hutt" results used by the
test suite, so the figure is reproducible. Basemap tiles come from the
OpenStreetMap tile servers; a handful of tiles are fetched once per run, which
is within their usage policy for a one-off figure.
"""

from __future__ import annotations

import base64
import math
import sys
import urllib.error
import urllib.request
from pathlib import Path

from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

from errorgeopy import Candidate, Geocode

OUT = Path(__file__).parent / "img" / "high-street.svg"

# name, latitude, longitude, label anchor ("start" or "end"), label dx, dy
CANDIDATES = [
    ("Taita", -41.166847, 174.9673, "end", -12, -8),
    ("Boulcott", -41.2034803, 174.9215726, "start", 12, 4),
    ("Avalon", -41.1890827, 174.9522785, "start", 12, 4),
    ("Manor Park", -41.1662641, 174.9716431, "start", 12, 4),
    ("Lower Hutt 5010", -41.20740676599962, 174.9066761100006, "end", -12, 16),
    ("Lower Hutt Central", -41.2067898, 174.9079979, "end", -12, -6),
    ("Petone", -41.2250375, 174.8894697, "start", 12, 4),
]

WIDTH, HEIGHT = 760, 560
MARGIN, TOP, BOTTOM = 48, 56, 80
EPSILON = 1500
RATIO = 0.5
ZOOM = 13
TILE = 256
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
USER_AGENT = "errorgeopy-docs-figure (https://github.com/alpha-beta-soup/errorgeopy)"
COLOURS = ["#d7301f", "#1f78b4", "#33a02c", "#ff7f00", "#6a3d9a", "#b15928"]
FONT = "font-family='ui-sans-serif, system-ui, sans-serif'"


def fmt(value: float) -> str:
    return f"{value:.1f}"


def mercator(lon: float, lat: float, zoom: int = ZOOM) -> tuple[float, float]:
    """Web Mercator pixel coordinates of a WGS84 point at a tile zoom level."""
    n = TILE * 2**zoom
    x = (lon + 180) / 360 * n
    phi = math.radians(lat)
    y = (1 - math.log(math.tan(phi) + 1 / math.cos(phi)) / math.pi) / 2 * n
    return x, y


def fetch_tile(z: int, x: int, y: int) -> bytes:
    request = urllib.request.Request(
        TILE_URL.format(z=z, x=x, y=y), headers={"User-Agent": USER_AGENT}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return bytes(response.read())


def basemap(px0: float, py0: float, px1: float, py1: float) -> list[str]:
    """SVG <image> elements for the tiles covering a pixel extent at ZOOM,
    positioned in Web Mercator pixel space."""
    elements: list[str] = []
    for tx in range(int(px0 // TILE), int(px1 // TILE) + 1):
        for ty in range(int(py0 // TILE), int(py1 // TILE) + 1):
            data = base64.b64encode(fetch_tile(ZOOM, tx, ty)).decode("ascii")
            elements.append(
                f"<image x='{tx * TILE}' y='{ty * TILE}' width='{TILE}' height='{TILE}' "
                f"href='data:image/png;base64,{data}'/>"
            )
    return elements


def main(argv: list[str]) -> int:
    want_basemap = "--no-basemap" not in argv
    location = Geocode(
        [
            Candidate(
                GeopyLocation(f"High Street, {name}", GeopyPoint(lat, lon), {}), "docs"
            )
            for name, lat, lon, *_ in CANDIDATES
        ]
    )
    mbc, convex, concave, centroid = (
        location.mbc,
        location.convex_hull,
        location.concave_hull(ratio=RATIO),
        location.centroid,
    )
    assert mbc is not None and convex is not None
    assert concave is not None and centroid is not None
    clusters = location.clusters(epsilon=EPSILON)
    labels = clusters.labels.tolist()
    radius = location.mbc_radius or 0.0

    # Drawing extent: the bounding circle plus a little room, in Mercator px.
    minlon, minlat, maxlon, maxlat = mbc.bounds
    pad_lon, pad_lat = (maxlon - minlon) * 0.06, (maxlat - minlat) * 0.06
    px0, py0 = mercator(minlon - pad_lon, maxlat + pad_lat)
    px1, py1 = mercator(maxlon + pad_lon, minlat - pad_lat)
    draw_w, draw_h = WIDTH - 2 * MARGIN, HEIGHT - TOP - BOTTOM
    scale = min(draw_w / (px1 - px0), draw_h / (py1 - py0))
    ox = MARGIN + (draw_w - (px1 - px0) * scale) / 2
    oy = TOP + (draw_h - (py1 - py0) * scale) / 2
    map_w, map_h = (px1 - px0) * scale, (py1 - py0) * scale

    def xy(lon: float, lat: float) -> tuple[float, float]:
        mx, my = mercator(lon, lat)
        return ox + (mx - px0) * scale, oy + (my - py0) * scale

    def path(geom: BaseGeometry) -> str:
        coords = [xy(c[0], c[1]) for c in Polygon(geom).exterior.coords]
        return "M " + " L ".join(f"{fmt(px)},{fmt(py)}" for px, py in coords) + " Z"

    out = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{WIDTH}' height='{HEIGHT}' viewBox='0 0 {WIDTH} {HEIGHT}' {FONT}>",
        "<defs>",
        "<filter id='grey'><feColorMatrix type='saturate' values='0'/></filter>",
        f"<clipPath id='map'><rect x='{fmt(ox)}' y='{fmt(oy)}' width='{fmt(map_w)}' height='{fmt(map_h)}'/></clipPath>",
        "</defs>",
        "<rect width='100%' height='100%' fill='white'/>",
        f"<text x='{MARGIN}' y='{TOP - 24}' font-size='15' font-weight='600' fill='#222'>“High Street, Lower Hutt”: {len(location)} answers, {len(clusters)} clusters (DBSCAN, {EPSILON / 1000:g} km)</text>",
    ]

    attribution = ""
    if want_basemap:
        try:
            tiles = basemap(px0, py0, px1, py1)
        except (urllib.error.URLError, OSError) as exc:
            print(f"basemap skipped: {exc}", file=sys.stderr)
        else:
            out.append(
                f"<g clip-path='url(#map)' filter='url(#grey)' opacity='0.55'>"
                f"<g transform='translate({fmt(ox - px0 * scale)} {fmt(oy - py0 * scale)}) scale({scale:.6f})'>"
                + "".join(tiles)
                + "</g></g>"
            )
            attribution = "Map © OpenStreetMap contributors"
    out.append(
        f"<rect x='{fmt(ox)}' y='{fmt(oy)}' width='{fmt(map_w)}' height='{fmt(map_h)}' fill='none' stroke='#bbb'/>"
    )

    out += [
        f"<path d='{path(mbc)}' fill='#1f78b4' fill-opacity='0.06' stroke='#666' stroke-width='1.5' stroke-dasharray='6 4'/>",
        f"<path d='{path(concave)}' fill='#1f78b4' fill-opacity='0.18' stroke='#1f78b4' stroke-width='2'/>",
        f"<path d='{path(convex)}' fill='none' stroke='#222' stroke-width='1.5' stroke-dasharray='2 3'/>",
    ]
    cx, cy = xy(centroid.x, centroid.y)
    out.append(
        f"<g stroke='#111' stroke-width='2.5'>"
        f"<line x1='{fmt(cx - 7)}' y1='{fmt(cy - 7)}' x2='{fmt(cx + 7)}' y2='{fmt(cy + 7)}'/>"
        f"<line x1='{fmt(cx - 7)}' y1='{fmt(cy + 7)}' x2='{fmt(cx + 7)}' y2='{fmt(cy - 7)}'/></g>"
    )
    for (name, lat, lon, anchor, dx, dy), label in zip(CANDIDATES, labels, strict=True):
        px, py = xy(lon, lat)
        colour = COLOURS[label % len(COLOURS)]
        out.append(
            f"<circle cx='{fmt(px)}' cy='{fmt(py)}' r='7' fill='{colour}' stroke='white' stroke-width='2'/>"
        )
        out.append(
            f"<text x='{fmt(px + dx)}' y='{fmt(py + dy)}' font-size='13' font-weight='600' fill='#111' "
            f"stroke='white' stroke-width='3' paint-order='stroke' text-anchor='{anchor}'>{name}</text>"
        )
    if attribution:
        out.append(
            f"<text x='{fmt(ox + map_w - 6)}' y='{fmt(oy + map_h - 6)}' font-size='10' fill='#333' "
            f"stroke='white' stroke-width='2.5' paint-order='stroke' text-anchor='end'>{attribution}</text>"
        )

    legend = [
        (
            "#1f78b4",
            "#666",
            "6 4",
            f"minimum bounding circle, radius {radius / 1000:.1f} km",
        ),
        ("none", "#222", "2 3", "convex hull"),
        ("#1f78b4", "#1f78b4", "", f"concave hull (ratio {RATIO})"),
    ]
    y = HEIGHT - BOTTOM + 30
    x = MARGIN
    for fill, stroke, dash, text in legend:
        out.append(
            f"<rect x='{x}' y='{y}' width='18' height='12' fill='{fill}' fill-opacity='0.2' stroke='{stroke}' stroke-width='1.5' stroke-dasharray='{dash}'/>"
        )
        out.append(
            f"<text x='{x + 24}' y='{y + 11}' font-size='12' fill='#444'>{text}</text>"
        )
        x += 30 + 7 * len(text) + 24
    out.append(
        f"<text x='{MARGIN}' y='{y + 32}' font-size='12' fill='#444'>× centroid · point colours are clusters · geometry computed in a local azimuthal equidistant projection, metres</text>"
    )
    out.append("</svg>")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
