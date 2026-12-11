"""Clustering of small planar point sets, built on numpy and scipy.

Every function takes an ``(n, 2)`` array of projected coordinates in metres
and returns an ``(n,)`` integer array of cluster labels, ``-1`` meaning
noise (a point that belongs to no cluster). The functions know nothing about
geocoding; :class:`errorgeopy.GeocodeClusters` turns labels into clusters of
candidates.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy.cluster.hierarchy import cophenet, fcluster, linkage
from scipy.spatial import cKDTree

Labels = NDArray[np.int64]
Points = NDArray[np.float64]

LinkageMethod = Literal[
    "single", "complete", "average", "weighted", "centroid", "median", "ward"
]


def _as_points(X: Points) -> Points:
    X = np.asarray(X, dtype=np.float64)
    if X.ndim != 2 or X.shape[1] != 2:
        raise ValueError(f"expected an (n, 2) array of points, got shape {X.shape}")
    if not np.all(np.isfinite(X)):
        raise ValueError("points must be finite")
    return X


def dbscan_labels(X: Points, eps: float, min_samples: int = 1) -> Labels:
    """Density-based clustering (DBSCAN, Ester et al. 1996).

    A point is a *core* point if at least ``min_samples`` points (itself
    included) lie within ``eps`` of it. Clusters are the connected groups of
    core points, plus any non-core point within ``eps`` of a core point. The
    remaining points are noise, labelled ``-1``. With ``min_samples=1`` every
    point is core and the result is equivalent to single-linkage clustering
    cut at ``eps``.

    Args:
        X: ``(n, 2)`` array of coordinates.
        eps: neighbourhood radius, in the units of ``X``.
        min_samples: minimum neighbourhood size for a core point.
    """
    X = _as_points(X)
    if eps <= 0:
        raise ValueError("eps must be positive")
    if min_samples < 1:
        raise ValueError("min_samples must be at least 1")
    n = len(X)
    labels: Labels = np.full(n, -1, dtype=np.int64)
    if n == 0:
        return labels
    neighbours = cKDTree(X).query_ball_point(X, r=eps)
    core = [len(nb) >= min_samples for nb in neighbours]
    current = 0
    for seed in range(n):
        if labels[seed] != -1 or not core[seed]:
            continue
        labels[seed] = current
        stack = [seed]
        while stack:
            i = stack.pop()
            for j in neighbours[i]:
                if labels[j] == -1:
                    labels[j] = current
                    if core[j]:
                        stack.append(j)
        current += 1
    return labels


def linkage_matrix(X: Points, method: LinkageMethod = "complete") -> Points:
    """The scipy linkage matrix for hierarchical clustering of ``X`` with
    Euclidean distances; see :func:`scipy.cluster.hierarchy.linkage`. Useful
    for drawing a dendrogram. Needs at least two points.
    """
    X = _as_points(X)
    if len(X) < 2:
        raise ValueError("need at least two points to build a linkage")
    return np.asarray(linkage(X, method=method), dtype=np.float64)


def merge_heights(Z: Points) -> Points:
    """The distances at which the merges in linkage matrix ``Z`` happened,
    ascending: one per merge, ``n - 1`` for ``n`` points."""
    return np.asarray(Z[:, 2], dtype=np.float64)


def natural_cut(Z: Points, floor: float = 0.0) -> float | None:
    """A cut distance for linkage matrix ``Z`` in the middle of the largest
    gap between consecutive merge heights, where the structure changes most
    between one merge and the next. Cutting anywhere inside that gap gives
    the same clusters. None when there are fewer than two merges (fewer
    than three points), since one merge leaves no gap to compare.

    ``floor`` is a distance below which differences are noise. Merges at
    or below it are not structure: when every merge is, the cut is the
    floor itself (one cluster); otherwise the floor stands in for them as
    the lowest height, so the largest gap is sought from the floor up. With
    a floor of 0 (the default), every merge counts.
    """
    heights = merge_heights(Z)
    if len(heights) < 2:
        return None
    if floor > 0:
        above = [float(h) for h in heights if h > floor]
        if not above:
            return float(floor)
        heights = np.array([float(floor), *above])
    gaps = np.diff(heights)
    i = int(np.argmax(gaps))
    return float((heights[i] + heights[i + 1]) / 2)


def cophenetic_matrix(Z: Points, n: int) -> Points:
    """The ``(n, n)`` matrix of cophenetic distances for linkage matrix
    ``Z``: the height at which each pair of points first shares a cluster.
    Zero on the diagonal."""
    from scipy.spatial.distance import squareform

    return np.asarray(squareform(cophenet(Z)), dtype=np.float64).reshape(n, n)


def hierarchical_labels(
    X: Points,
    method: LinkageMethod = "complete",
    distance: float | None = None,
    n_clusters: int | None = None,
) -> Labels:
    """Agglomerative hierarchical clustering, cut either at a distance or at
    a number of clusters. Never produces noise.

    Args:
        X: ``(n, 2)`` array of coordinates.
        method: linkage criterion. ``"complete"`` (default) means every pair
            of members of a cluster is within ``distance`` of each other;
            ``"single"`` means each member is within ``distance`` of some
            other member; ``"average"`` and the rest are as in scipy.
        distance: cut the tree so that no cluster is merged at a distance
            above this value, in the units of ``X``.
        n_clusters: cut the tree into at most this many clusters. Exactly one
            of ``distance`` and ``n_clusters`` must be given.
    """
    X = _as_points(X)
    if (distance is None) == (n_clusters is None):
        raise ValueError("give exactly one of distance or n_clusters")
    n = len(X)
    if n == 0:
        return np.empty(0, dtype=np.int64)
    if n == 1:
        return np.zeros(1, dtype=np.int64)
    Z = linkage_matrix(X, method)
    if distance is not None:
        if distance < 0:
            raise ValueError("distance must not be negative")
        flat = fcluster(Z, t=distance, criterion="distance")
    else:
        assert n_clusters is not None
        if n_clusters < 1:
            raise ValueError("n_clusters must be at least 1")
        flat = fcluster(Z, t=n_clusters, criterion="maxclust")
    return np.asarray(flat, dtype=np.int64) - 1
