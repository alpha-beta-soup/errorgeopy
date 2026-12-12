"""Draws the README dendrogram: the complete-linkage tree behind
``clusters("hierarchical")`` for the same canned "High Street, Lower Hutt"
candidates as ``make_figure.py``, as a standalone SVG with no plotting
dependencies. Run from the repository root with the package installed::

    python docs/make_dendrogram.py

Everything drawn comes from ``Geocode.linkage()``; leaves are coloured by the
clusters of a cut at ``Geocode.natural_distance()``, shown as a dashed line.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint
from make_figure import CANDIDATES, COLOURS, FONT, fmt

from errorgeopy import Candidate, Geocode

OUT = Path(__file__).parent / "img" / "high-street-tree.svg"

WIDTH, HEIGHT = 760, 374
LEFT, RIGHT, TOP, BOTTOM = 72, 24, 40, 84
TICKS = [0, 10, 100, 1000, 10000, 100000]


def scale(metres: float) -> float:
    """Heights are drawn on a log scale, log10(1 + metres), so merges of a
    few metres and of many kilometres both stay readable."""
    return math.log10(1 + max(0.0, metres))


def main() -> int:
    location = Geocode(
        [
            Candidate(
                GeopyLocation(f"High Street, {name}", GeopyPoint(lat, lon), {}), "docs"
            )
            for name, lat, lon, *_ in CANDIDATES
        ]
    )
    Z = location.linkage()
    cut = location.natural_distance()
    assert cut is not None
    labels = location.clusters("hierarchical", distance=cut).labels.tolist()
    n = len(CANDIDATES)

    # Leaf order: depth first from the root (the last merge), so no branches cross.
    order: list[int] = []

    def walk(node: int) -> None:
        if node < n:
            order.append(node)
        else:
            row = Z[node - n]
            walk(int(row[0]))
            walk(int(row[1]))

    walk(n + len(Z) - 1)

    top = scale(max(Z[:, 2])) * 1.08
    plot_h = HEIGHT - TOP - BOTTOM
    base = HEIGHT - BOTTOM

    def y_of(metres: float) -> float:
        return base - plot_h * scale(metres) / top

    step = (WIDTH - LEFT - RIGHT) / n
    x: dict[int, float] = {
        leaf: LEFT + step * (i + 0.5) for i, leaf in enumerate(order)
    }
    y: dict[int, float] = {leaf: base for leaf in range(n)}

    out = [
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{WIDTH}' height='{HEIGHT}' viewBox='0 0 {WIDTH} {HEIGHT}' {FONT}>",
        f"<rect width='{WIDTH}' height='{HEIGHT}' fill='white'/>",
        f"<text x='{LEFT}' y='24' font-size='15' font-weight='600' fill='#111'>"
        "Complete-linkage tree of the candidates for “High Street, Lower Hutt”</text>",
    ]
    for t in TICKS:
        if t > max(Z[:, 2]) * 1.08:
            continue
        ty = y_of(t)
        text = "0" if t == 0 else f"{t // 1000} km" if t >= 1000 else f"{t} m"
        out.append(
            f"<line x1='{LEFT}' x2='{WIDTH - RIGHT}' y1='{fmt(ty)}' y2='{fmt(ty)}' stroke='#e5e5e5'/>"
            f"<text x='{LEFT - 8}' y='{fmt(ty + 4)}' font-size='12' fill='#666' text-anchor='end'>{text}</text>"
        )
    for k, (a, b, h, _size) in enumerate(Z):
        a, b, node = int(a), int(b), n + k
        yk = y_of(float(h))
        x[node], y[node] = (x[a] + x[b]) / 2, yk
        out.append(
            f"<path d='M{fmt(x[a])},{fmt(y[a])}V{fmt(yk)}H{fmt(x[b])}V{fmt(y[b])}' fill='none' stroke='#444' stroke-width='1.75'/>"
        )
        out.append(
            f"<text x='{fmt(x[node])}' y='{fmt(yk - 5)}' font-size='11' fill='#444' text-anchor='middle' "
            f"stroke='white' stroke-width='3' paint-order='stroke'>{h:,.0f} m</text>"
        )
    cy = y_of(cut)
    out.append(
        f"<line x1='{LEFT}' x2='{WIDTH - RIGHT}' y1='{fmt(cy)}' y2='{fmt(cy)}' stroke='#d7301f' stroke-width='1.5' stroke-dasharray='6 4'/>"
        f"<text x='{WIDTH - RIGHT}' y='{fmt(cy - 6)}' font-size='12' fill='#d7301f' text-anchor='end'>"
        f"natural_distance() ≈ {cut / 1000:.1f} km</text>"
    )
    for leaf in order:
        colour = COLOURS[labels[leaf] % len(COLOURS)]
        name = CANDIDATES[leaf][0]
        lines = name.rsplit(" ", 1) if len(name) > 12 else [name]
        out.append(
            f"<circle cx='{fmt(x[leaf])}' cy='{fmt(base)}' r='7' fill='{colour}' stroke='white' stroke-width='2'/>"
        )
        for i, line in enumerate([*lines, f"leaf {leaf}"]):
            style = (
                "font-size='11' fill='#888'"
                if i == len(lines)
                else "font-size='13' font-weight='600' fill='#111'"
            )
            out.append(
                f"<text x='{fmt(x[leaf])}' y='{fmt(base + 24 + 15 * i)}' {style} text-anchor='middle'>{line}</text>"
            )
    out.append(
        f"<text x='{LEFT}' y='{HEIGHT - 8}' font-size='12' fill='#444'>"
        "join height = distance between the groups' furthest members, metres (log scale) · leaf colours are the clusters below the cut</text>"
    )
    out.append("</svg>")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
