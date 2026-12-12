"""A map of a result, for eyeballing it: every candidate coloured by provider
(or by cluster), the medoid ringed, the minimum bounding circle, convex
hull, covariance ellipse and medoid circle outlined, the providers' own
bounding boxes a layer away and, for a reverse result, the point that was asked about
with a line to each answer. Built with `folium`_, so it renders inline in a
Jupyter notebook and saves to a standalone HTML page with ``.save()``.

Reached through :meth:`errorgeopy.CandidateCollection.explore` and
:meth:`errorgeopy.GeocodeClusters.explore`; needs the ``map`` extra::

    pip install "errorgeopy[map]"

OpenStreetMap's tile servers refuse requests without a Referer header, and
browsers send none for a page opened from disk, so a saved map opened as a
``file://`` URL shows "access blocked" tiles. View it in a notebook, or
serve the file (``python -m http.server``, then open it from
``http://localhost:8000/``), or pass ``tiles=`` another provider.

.. _folium: https://python-visualization.github.io/folium/
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from typing import TYPE_CHECKING, Any, cast

from geopy.point import Point as GeopyPoint
from shapely.geometry.base import BaseGeometry

from errorgeopy import _utils
from errorgeopy.candidate import Candidate, CandidateCollection
from errorgeopy.reverse import ReverseGeocode

if TYPE_CHECKING:
    import folium
else:
    folium = _utils.optional_import("folium", "map")

__all__ = ["explore", "COLOURS", "NOISE_COLOUR", "TILES", "MAX_SHAPE_RADIUS"]

COLOURS: tuple[str, ...] = (
    "#d7301f",
    "#1f78b4",
    "#33a02c",
    "#ff7f00",
    "#6a3d9a",
    "#b15928",
)
"""The marker colours, cycled through providers (or clusters) in order: the
palette of the README figure."""

NOISE_COLOUR = "#999999"
"""The marker colour of candidates in no cluster (label ``-1``)."""

HULL_COLOUR = "#1f78b4"
ELLIPSE_COLOUR = "#6a3d9a"
MEDOID_COLOUR = "#222222"
QUERY_COLOUR = "#000000"

TILES: str | None = _utils.DEFAULT_TILES
"""The default basemap, OpenStreetMap, shown in greyscale so the markers
stand out. Any tile set folium knows by name, or a tile URL template; None
for none. OpenStreetMap's tiles need a Referer, which a page opened from
disk does not send: serve a saved map, or view it in a notebook."""

MAX_SHAPE_RADIUS = 2_500_000.0
"""The largest bounding circle, ellipse semi-major axis or medoid circle
drawn, in metres. The shapes are built in a projection centred on the
candidates and come apart when turned back into longitude and latitude at
continental scale, so a shape larger than this (an answer on the wrong
continent) is listed in the layer control as too large, not drawn."""

GREYSCALE_CSS = "<style>.leaflet-tile-pane{filter:grayscale(1)}</style>"

LatLon = tuple[float, float]


def explore(
    collection: CandidateCollection,
    *,
    labels: Sequence[int] | None = None,
    tiles: str | None = TILES,
    hull: bool = True,
    circle: bool = True,
    ellipse: bool = True,
    medoid_circle: bool = True,
    boxes: bool = True,
    m: folium.Map | None = None,
) -> folium.Map:
    """A ``folium.Map`` of the candidates. Markers are coloured by provider,
    or by cluster when ``labels`` are given, and carry a tooltip and a popup
    with the candidate's address, provider, rank, precision, confidence and
    distance from the medoid (from the point asked about, for a reverse
    result). The medoid is ringed. Layers, each of which can be switched off
    in the map's layer control:

    - ``Bounding circle``: the minimum bounding circle (two or more
      candidates), dashed.
    - ``Convex hull``: three or more candidates.
    - ``Ellipse (95%)``: the covariance ellipse
      (:meth:`~errorgeopy.CandidateCollection.ellipse`), three or more
      candidates, which shows the direction the answers spread in.
    - ``Medoid circle (75%)``: the circle about the medoid that takes in
      three quarters of the candidates
      (:meth:`~errorgeopy.CandidateCollection.medoid_circle`), which
      outliers cannot stretch.
    - A shape larger than :data:`MAX_SHAPE_RADIUS` (an answer on another
      continent) is not drawn: the layer control lists it as too large.
      Filter the outlier out first, for example with
      ``result.clusters()[0].members.explore()``.
    - ``Provider boxes``: each candidate's :attr:`~errorgeopy.Candidate.bbox`
      in its marker's colour; hidden until switched on in the layer
      control, since many answers make many boxes.
    - ``Query``: for a :class:`~errorgeopy.ReverseGeocode` with a point as
      its query, the point and a dashed line to each candidate.
    - ``Candidates`` and ``Medoid``.

    The map is fitted to the candidates. An empty collection gives an empty
    map. Answers either side of the 180° meridian are drawn about their
    mean longitude (at 180.01 rather than -179.99), and shapes the library
    returns split there are drawn joined up.

    Args:
        collection: the result to draw.
        labels: a cluster label per candidate, in candidate order, as
            :attr:`~errorgeopy.GeocodeClusters.labels`; ``-1`` is noise and
            is drawn grey. Colours the markers by cluster instead of by
            provider.
        tiles: the basemap, as ``folium.Map(tiles=...)``: a name folium knows
            or a URL template; None for no basemap. Defaults to a light
            greyscale (:data:`TILES`).
        hull: draw the convex hull.
        circle: draw the minimum bounding circle.
        ellipse: draw the covariance ellipse.
        medoid_circle: draw the medoid circle.
        boxes: add the providers' boxes (as a hidden layer).
        m: an existing map to draw on, instead of making one; then no layer
            control or legend is added, the view is left alone and the
            basemap is not greyed.
    """
    candidates = collection.candidates
    if labels is not None and len(labels) != len(candidates):
        raise ValueError(
            f"{len(labels)} labels for {len(candidates)} candidates; give one per "
            "candidate, in candidate order"
        )
    own_map = m is None
    if m is None:
        m = folium.Map(tiles=tiles, control_scale=True)
        if tiles is not None:
            _root(m).header.add_child(folium.Element(GREYSCALE_CSS))

    colours, legend = _colours(collection, labels)
    distances, distance_from = _distances(collection)
    query_point = _query_point(collection)
    # Leaflet takes longitudes past ±180, so answers either side of the 180°
    # meridian are drawn about their mean longitude (179.99 and 180.01, not
    # 179.99 and -179.99), and shapes split there are drawn joined up.
    centre = collection._centre_longitude() if candidates else None
    drawn_query = _shifted(query_point, centre)

    too_large: list[str] = []
    mbc_radius = collection.mbc_radius
    if circle and mbc_radius is not None and mbc_radius > MAX_SHAPE_RADIUS:
        too_large.append("Bounding circle")
    elif circle and collection.mbc is not None and not collection.mbc.is_empty:
        _geometry_layer(
            m,
            "Bounding circle",
            collection.mbc,
            centre,
            {
                "color": "#666666",
                "weight": 1.5,
                "dashArray": "6 4",
                "fillColor": HULL_COLOUR,
                "fillOpacity": 0.06,
            },
        )
    if hull and collection.convex_hull is not None:
        _geometry_layer(
            m,
            "Convex hull",
            collection.convex_hull,
            centre,
            {
                "color": HULL_COLOUR,
                "weight": 2,
                "fillColor": HULL_COLOUR,
                "fillOpacity": 0.18,
            },
        )
    if ellipse:
        shape = collection.ellipse()
        axes = collection.ellipse_axes()
        if axes is not None and axes.semi_major > MAX_SHAPE_RADIUS:
            too_large.append("Ellipse (95%)")
        elif shape is not None and not shape.is_empty:
            _geometry_layer(
                m,
                "Ellipse (95%)",
                shape,
                centre,
                {
                    "color": ELLIPSE_COLOUR,
                    "weight": 2,
                    "fillColor": ELLIPSE_COLOUR,
                    "fillOpacity": 0.05,
                },
                tooltip=None
                if axes is None
                else (
                    f"95% ellipse: {_metres(axes.semi_major)} by "
                    f"{_metres(axes.semi_minor)} (semi-axes), "
                    f"bearing {axes.bearing:.0f}°"
                ),
            )
    if medoid_circle:
        shape = collection.medoid_circle()
        radius = collection.medoid_radius()
        if radius is not None and radius > MAX_SHAPE_RADIUS:
            too_large.append("Medoid circle (75%)")
        elif shape is not None and not shape.is_empty and radius is not None:
            _geometry_layer(
                m,
                "Medoid circle (75%)",
                shape,
                centre,
                {
                    "color": MEDOID_COLOUR,
                    "weight": 1.5,
                    "dashArray": "2 4",
                    "fill": False,
                },
                tooltip=f"75% of answers within {_metres(radius)} of the medoid",
            )
    if boxes and any(c.bbox is not None for c in candidates):
        group = folium.FeatureGroup(name="Provider boxes", show=False)
        for candidate, colour in zip(candidates, colours, strict=True):
            if candidate.bbox is None:
                continue
            west, south, east, north = candidate.bbox
            if centre is not None:
                middle = (west + east) / 2
                shift = _utils.unwrap_longitude(middle, centre) - middle
                west, east = west + shift, east + shift
            folium.Rectangle(
                bounds=[[south, west], [north, east]],
                color=colour,
                weight=1.5,
                fill=True,
                fill_color=colour,
                fill_opacity=0.04,
                tooltip=escape(
                    f"{candidate.provider} #{candidate.rank}: the box it sent"
                ),
            ).add_to(group)
        group.add_to(m)
    if query_point is not None and drawn_query is not None:
        group = folium.FeatureGroup(name="Query")
        for candidate, colour, metres in zip(
            candidates, colours, distances, strict=True
        ):
            folium.PolyLine(  # type: ignore[no-untyped-call]
                [drawn_query, _latlon(candidate, centre)],
                color=colour,
                weight=1.5,
                dash_array="4 4",
                opacity=0.8,
                tooltip=f"{_metres(metres)} from the query point",
            ).add_to(group)
        folium.CircleMarker(
            location=drawn_query,
            radius=5,
            color=QUERY_COLOUR,
            weight=2,
            fill=True,
            fill_color=QUERY_COLOUR,
            fill_opacity=1,
            tooltip=f"query: {query_point[0]:.6f}, {query_point[1]:.6f}",
        ).add_to(group)
        group.add_to(m)

    markers = folium.FeatureGroup(name="Candidates")
    for index, (candidate, colour, metres) in enumerate(
        zip(candidates, colours, distances, strict=True)
    ):
        label = None if labels is None else int(labels[index])
        folium.CircleMarker(
            location=_latlon(candidate, centre),
            radius=7,
            color="white",
            weight=2,
            fill=True,
            fill_color=colour,
            fill_opacity=1,
            tooltip=escape(f"{candidate.provider}: {candidate.address}"),
            popup=folium.Popup(
                _popup(candidate, metres, distance_from, label), max_width=320
            ),
        ).add_to(markers)
    markers.add_to(m)

    medoid = collection.medoid
    if medoid is not None:
        ring = folium.FeatureGroup(name="Medoid")
        folium.CircleMarker(
            location=_latlon(medoid, centre),
            radius=12,
            color=MEDOID_COLOUR,
            weight=2,
            fill=False,
            tooltip=escape(f"medoid: {medoid.provider}, {medoid.address}"),
        ).add_to(ring)
        ring.add_to(m)

    for name in too_large:
        # An empty layer, so the control says why the shape is missing.
        folium.FeatureGroup(
            name=f"{name}: too large to draw", show=False, control=True
        ).add_to(m)

    if own_map:
        _fit(m, [_latlon(c, centre) for c in candidates], drawn_query)
        folium.LayerControl(collapsed=False).add_to(m)
        _root(m).html.add_child(
            folium.Element(_legend(legend, medoid is not None, query_point))
        )
    return m


# --------------------------------------------------------------------------- #
# Pieces
# --------------------------------------------------------------------------- #


def _root(m: folium.Map) -> Any:
    """The page (a ``branca.element.Figure``) the map is drawn in, whose
    ``header`` and ``html`` take extra elements; typed as ``Element`` by
    folium, hence Any."""
    return cast(Any, m.get_root())


def _latlon(candidate: Candidate, centre: float | None = None) -> LatLon:
    """Where to draw the candidate: its latitude and longitude, the
    longitude moved by 360° if that puts it nearer ``centre``."""
    longitude = candidate.point.longitude
    if centre is not None:
        longitude = _utils.unwrap_longitude(longitude, centre)
    return (candidate.point.latitude, longitude)


def _shifted(latlon: LatLon | None, centre: float | None) -> LatLon | None:
    """``latlon`` with its longitude moved by 360° if that puts it nearer
    ``centre`` (see :func:`errorgeopy._utils.unwrap_longitude`)."""
    if latlon is None or centre is None:
        return latlon
    return (latlon[0], _utils.unwrap_longitude(latlon[1], centre))


def _colours(
    collection: CandidateCollection, labels: Sequence[int] | None
) -> tuple[list[str], list[tuple[str, str]]]:
    """A colour per candidate, and the legend as ``(colour, name)`` pairs."""
    if labels is None:
        providers = collection.providers
        by_name = {p: COLOURS[i % len(COLOURS)] for i, p in enumerate(providers)}
        return [by_name[c.provider] for c in collection], [
            (by_name[p], p) for p in providers
        ]
    colours = [
        NOISE_COLOUR if label < 0 else COLOURS[label % len(COLOURS)] for label in labels
    ]
    legend: list[tuple[str, str]] = []
    for label in sorted(set(int(label) for label in labels)):
        members = [c for c, lab in zip(collection, labels, strict=True) if lab == label]
        names = ", ".join(dict.fromkeys(c.provider for c in members))
        if label < 0:
            legend.append((NOISE_COLOUR, f"noise ({names})"))
        else:
            colour = COLOURS[label % len(COLOURS)]
            legend.append((colour, f"cluster {label} ({names})"))
    return colours, legend


def _distances(collection: CandidateCollection) -> tuple[list[float], str]:
    """A distance in metres per candidate, and what it is from."""
    if isinstance(collection, ReverseGeocode) and _query_point(collection) is not None:
        return collection.displacements, "from the query point"
    return collection.medoid_distances, "from the medoid"


def _query_point(collection: CandidateCollection) -> LatLon | None:
    """The point a reverse result was asked about, if it has one."""
    if not isinstance(collection, ReverseGeocode) or collection.query is None:
        return None
    try:
        point = GeopyPoint(collection.query)
    except (TypeError, ValueError):
        return None
    return (point.latitude, point.longitude)


def _metres(metres: float) -> str:
    return f"{metres / 1000:.1f} km" if metres >= 10_000 else f"{metres:,.0f} m"


def _popup(
    candidate: Candidate, metres: float, distance_from: str, label: int | None
) -> str:
    confidence = (
        "none reported"
        if candidate.confidence is None
        else f"{candidate.confidence:.0%}"
    )
    lines = [
        f"<b>{escape(candidate.address)}</b>",
        f"{escape(candidate.provider)} #{candidate.rank}",
        f"precision {escape(str(candidate.precision))}, confidence {confidence}",
        f"{_metres(metres)} {distance_from}",
        f"{candidate.point.latitude:.6f}, {candidate.point.longitude:.6f}",
    ]
    if label is not None:
        lines.insert(2, "noise" if label < 0 else f"cluster {label}")
    return "<br>".join(lines)


def _geometry_layer(
    m: folium.Map,
    name: str,
    geometry: BaseGeometry,
    centre: float | None,
    style: dict[str, str | float | bool],
    tooltip: str | None = None,
) -> None:
    """Draws ``geometry`` as a layer; a shape split at the 180° meridian is
    joined up again about longitude ``centre`` first."""
    if centre is not None:
        geometry = _utils.rejoin_antimeridian(geometry, centre)
    group = folium.FeatureGroup(name=name)
    folium.GeoJson(
        geometry.__geo_interface__,
        style_function=lambda _feature: dict(style),
        tooltip=tooltip,
    ).add_to(group)
    group.add_to(m)


def _fit(m: folium.Map, points: list[LatLon], query_point: LatLon | None) -> None:
    """Fits the view to the points, or centres on a lone point."""
    if query_point is not None:
        points = [*points, query_point]
    if not points:
        return
    lats = [lat for lat, _ in points]
    lons = [lon for _, lon in points]
    if min(lats) == max(lats) and min(lons) == max(lons):
        m.location = [lats[0], lons[0]]
        m.options["zoom"] = 16
        return
    m.fit_bounds([[min(lats), min(lons)], [max(lats), max(lons)]], padding=(24, 24))


def _legend(
    entries: list[tuple[str, str]], medoid: bool, query_point: LatLon | None
) -> str:
    rows = [
        f'<div><span style="display:inline-block;width:12px;height:12px;'
        f"border-radius:50%;background:{colour};border:2px solid white;"
        f'box-shadow:0 0 0 1px #999;vertical-align:middle"></span> '
        f"{escape(name)}</div>"
        for colour, name in entries
    ]
    if medoid:
        rows.append(
            '<div><span style="display:inline-block;width:12px;height:12px;'
            f"border-radius:50%;border:2px solid {MEDOID_COLOUR};"
            'vertical-align:middle"></span> medoid</div>'
        )
    if query_point is not None:
        rows.append(
            '<div><span style="display:inline-block;width:10px;height:10px;'
            f"border-radius:50%;background:{QUERY_COLOUR};"
            'vertical-align:middle"></span> query point</div>'
        )
    if not rows:
        return ""
    return (
        '<div style="position:fixed;bottom:24px;left:12px;z-index:1000;'
        "background:rgba(255,255,255,0.92);padding:8px 10px;border-radius:4px;"
        "font:12px/1.6 sans-serif;color:#222;box-shadow:0 1px 4px rgba(0,0,0,0.3)"
        '">' + "".join(rows) + "</div>"
    )
