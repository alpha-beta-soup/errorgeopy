from __future__ import annotations

import numpy as np
import pytest
from numpy.typing import ArrayLike, NDArray

from errorgeopy._clustering import dbscan_labels, hierarchical_labels, linkage_matrix

TWO_GROUPS = np.array(
    [[0, 0], [10, 0], [0, 10], [1000, 1000], [1010, 1000], [5000, 5000]],
    dtype=float,
)


def same_partition(a: ArrayLike, b: ArrayLike) -> bool:
    """True if two label arrays describe the same grouping, ignoring label
    values but respecting -1 as noise."""
    a, b = np.asarray(a), np.asarray(b)
    if a.shape != b.shape or not np.array_equal(a == -1, b == -1):
        return False
    mapping: dict[int, int] = {}
    for x, y in zip(a, b, strict=True):
        if x == -1:
            continue
        if mapping.setdefault(x, y) != y:
            return False
    return len(set(mapping.values())) == len(mapping)


def reference_dbscan(
    X: NDArray[np.float64], eps: float, min_samples: int
) -> NDArray[np.int64]:
    """Brute-force DBSCAN for checking the KD-tree implementation."""
    n = len(X)
    D = np.linalg.norm(X[:, None] - X[None, :], axis=-1)
    neighbours = [np.flatnonzero(D[i] <= eps) for i in range(n)]
    core = [len(nb) >= min_samples for nb in neighbours]
    labels = np.full(n, -1, dtype=np.int64)
    c = 0
    for i in range(n):
        if labels[i] != -1 or not core[i]:
            continue
        labels[i] = c
        frontier: list[int] = [i]
        while frontier:
            j = frontier.pop()
            for k in neighbours[j]:
                if labels[k] == -1:
                    labels[k] = c
                    if core[k]:
                        frontier.append(int(k))
        c += 1
    return labels


def test_dbscan_two_groups_and_outlier():
    labels = dbscan_labels(TWO_GROUPS, eps=50)
    assert same_partition(labels, [0, 0, 0, 1, 1, 2])
    labels = dbscan_labels(TWO_GROUPS, eps=50, min_samples=2)
    assert same_partition(labels, [0, 0, 0, 1, 1, -1])
    labels = dbscan_labels(TWO_GROUPS, eps=10_000)
    assert same_partition(labels, [0] * 6)


def test_dbscan_border_points():
    # 0 and 2 are 2 apart via 1 but 2 apart from each other; with eps=1 and
    # min_samples=3 only point 1 is core, 0 and 2 are border members.
    X = np.array([[0, 0], [1, 0], [2, 0], [10, 0]], dtype=float)
    labels = dbscan_labels(X, eps=1, min_samples=3)
    assert same_partition(labels, [0, 0, 0, -1])


@pytest.mark.parametrize("seed", range(20))
def test_dbscan_matches_brute_force(seed):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(rng.integers(1, 40), 2)) * rng.choice([1, 10, 100])
    eps = float(rng.uniform(0.5, 50))
    min_samples = int(rng.integers(1, 5))
    assert same_partition(
        dbscan_labels(X, eps, min_samples), reference_dbscan(X, eps, min_samples)
    )


def test_dbscan_edge_cases():
    assert dbscan_labels(np.empty((0, 2)), eps=1).tolist() == []
    assert dbscan_labels(np.array([[0.0, 0.0]]), eps=1).tolist() == [0]
    assert dbscan_labels(np.zeros((3, 2)), eps=1).tolist() == [0, 0, 0]
    with pytest.raises(ValueError):
        dbscan_labels(TWO_GROUPS, eps=0)
    with pytest.raises(ValueError):
        dbscan_labels(TWO_GROUPS, eps=1, min_samples=0)
    with pytest.raises(ValueError):
        dbscan_labels(np.array([[0, 0, 0]]), eps=1)
    with pytest.raises(ValueError):
        dbscan_labels(np.array([[np.nan, 0]]), eps=1)


def test_hierarchical_by_distance():
    labels = hierarchical_labels(TWO_GROUPS, method="complete", distance=50)
    assert same_partition(labels, [0, 0, 0, 1, 1, 2])
    labels = hierarchical_labels(TWO_GROUPS, method="single", distance=10)
    assert same_partition(labels, [0, 0, 0, 1, 1, 2])
    assert hierarchical_labels(TWO_GROUPS, distance=1e9).tolist() == [0] * 6
    assert (labels >= 0).all(), "hierarchical clustering never yields noise"


def test_hierarchical_by_count():
    labels = hierarchical_labels(TWO_GROUPS, n_clusters=2)
    assert same_partition(labels, [0, 0, 0, 0, 0, 1])
    assert len(set(hierarchical_labels(TWO_GROUPS, n_clusters=6).tolist())) == 6


def test_hierarchical_edge_cases():
    assert hierarchical_labels(np.empty((0, 2)), distance=1).tolist() == []
    assert hierarchical_labels(np.array([[0.0, 0.0]]), distance=1).tolist() == [0]
    with pytest.raises(ValueError):
        hierarchical_labels(TWO_GROUPS)
    with pytest.raises(ValueError):
        hierarchical_labels(TWO_GROUPS, distance=1, n_clusters=2)
    with pytest.raises(ValueError):
        hierarchical_labels(TWO_GROUPS, distance=-1)
    with pytest.raises(ValueError):
        hierarchical_labels(TWO_GROUPS, n_clusters=0)


def test_linkage_matrix_shape():
    Z = linkage_matrix(TWO_GROUPS)
    assert Z.shape == (5, 4)
    with pytest.raises(ValueError):
        linkage_matrix(np.array([[0.0, 0.0]]))


def test_one_candidate_is_clustered_by_the_method() -> None:
    from errorgeopy import Geocode

    from .conftest import make_candidate

    one = Geocode([make_candidate("a", 0, 0, "A")])
    assert one.clusters(epsilon=100).labels.tolist() == [0]
    noise = one.clusters(epsilon=100, min_samples=2)
    assert noise.labels.tolist() == [-1] and len(noise) == 0
    custom = one.clusters(method=lambda X: np.full(len(X), -1, dtype=np.int64))
    assert custom.labels.tolist() == [-1]
