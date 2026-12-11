"""Summary shapes of a set of points in a local metric projection: the
covariance ellipse and the share-of-points radius. Coordinates are an
``(n, 2)`` array in metres with y pointing north, as produced by
:meth:`errorgeopy.CandidateCollection._projected_xy`.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import math
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray
from shapely.geometry import LineString, Polygon
from shapely.geometry.base import BaseGeometry

Points = NDArray[np.float64]

ELLIPSE_VERTICES = 72


class Ellipse(NamedTuple):
    """The size and orientation of a covariance ellipse.

    Attributes:
        semi_major: the semi-major axis, metres: how far the answers spread
            along the direction in which they spread most.
        semi_minor: the semi-minor axis, metres, across that direction.
        bearing: the direction of the major axis, in degrees clockwise from
            north, from 0 up to (not including) 180; 0 means the answers
            spread north-south and 90 east-west.
    """

    semi_major: float
    semi_minor: float
    bearing: float


def _check_share(name: str, value: float) -> None:
    if isinstance(value, bool) or not 0 < value < 1:
        raise ValueError(f"{name} must be strictly between 0 and 1")


def ellipse_scale(p: float) -> float:
    """The number of standard deviations to the edge of the ellipse that
    holds share ``p`` of a bivariate normal distribution:
    ``sqrt(-2 ln(1 - p))``, from the chi-squared distribution with two
    degrees of freedom."""
    _check_share("p", p)
    return math.sqrt(-2.0 * math.log1p(-p))


def _covariance(X: Points) -> tuple[Points, Points, Points]:
    """``(centre, eigenvalues, eigenvectors)`` of the sample covariance of
    ``X``, eigenvalues descending and clipped at 0."""
    centre = X.mean(axis=0)
    values, vectors = np.linalg.eigh(np.cov(X, rowvar=False))
    order = np.argsort(values)[::-1]
    return centre, np.clip(values[order], 0.0, None), vectors[:, order]


def covariance_ellipse(X: Points, p: float) -> Ellipse:
    """The axes and bearing of the covariance ellipse of ``X`` scaled to
    hold share ``p`` of a bivariate normal with the same covariance. Needs
    at least three points."""
    if len(X) < 3:
        raise ValueError("need at least three points for an ellipse")
    k = ellipse_scale(p)
    _, values, vectors = _covariance(X)
    vx, vy = vectors[:, 0]
    bearing = math.degrees(math.atan2(vx, vy)) % 180.0
    if math.isclose(bearing, 180.0):
        bearing = 0.0
    return Ellipse(
        float(k * math.sqrt(values[0])), float(k * math.sqrt(values[1])), bearing
    )


def ellipse_geometry(X: Points, p: float) -> BaseGeometry:
    """The covariance ellipse of ``X`` (see :func:`covariance_ellipse`) as
    a polygon in the same coordinates, centred on the mean. Degenerates to
    a ``LineString`` along the major axis when the points are collinear,
    and to an empty polygon when they coincide."""
    axes = covariance_ellipse(X, p)
    centre, _, vectors = _covariance(X)
    major, minor = vectors[:, 0], vectors[:, 1]
    if axes.semi_major == 0:
        return Polygon()
    if axes.semi_minor <= axes.semi_major * 1e-9:
        ends = [centre - axes.semi_major * major, centre + axes.semi_major * major]
        return LineString(ends)
    t = np.linspace(0.0, 2.0 * math.pi, ELLIPSE_VERTICES, endpoint=False)
    ring = (
        centre
        + np.outer(axes.semi_major * np.cos(t), major)
        + np.outer(axes.semi_minor * np.sin(t), minor)
    )
    return Polygon(ring)


def share_radius(distances: list[float], share: float) -> float:
    """The smallest radius that takes in at least share ``share`` of
    ``distances``: the ``ceil(share * n)``-th smallest. ``share`` may be 1,
    for the largest."""
    if isinstance(share, bool) or not 0 < share <= 1:
        raise ValueError("share must be greater than 0 and at most 1")
    if not distances:
        raise ValueError("need at least one distance")
    count = max(1, math.ceil(share * len(distances) - 1e-9))
    return float(sorted(distances)[count - 1])
