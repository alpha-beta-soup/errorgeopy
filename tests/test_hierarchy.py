"""The hierarchical clustering tree read as numbers: merge distances, the
natural cut, provider join distances and the linkage matrix."""

from __future__ import annotations

import numpy as np
import pytest

from errorgeopy import Candidate, Geocode
from errorgeopy._clustering import linkage_matrix, natural_cut

from .conftest import make_candidate

LAT = -41.2
METRE = 1 / 111_320  # degrees of latitude per metre, near enough


def northward(metres: float, provider: str, rank: int = 0) -> Candidate:
    return make_candidate(
        f"{provider} {metres}", LAT + metres * METRE, 174.9, provider, rank
    )


@pytest.fixture
def three() -> Geocode:
    """Two answers 10 m apart and a third 1 km north of them."""
    return Geocode([northward(0, "X"), northward(10, "Y"), northward(1000, "Z")])


def test_merge_distances(three: Geocode) -> None:
    assert three.merge_distances() == pytest.approx([10, 1000], rel=0.01)
    assert three.merge_distances("single") == pytest.approx([10, 990], rel=0.01)
    assert Geocode(list(three)[:1]).merge_distances() == []
    assert Geocode([]).merge_distances() == []
    assert len(Geocode(list(three)[:2]).merge_distances()) == 1


def test_natural_distance(three: Geocode) -> None:
    assert three.natural_distance() == pytest.approx(505, rel=0.01)
    assert Geocode(list(three)[:2]).natural_distance() is None
    assert Geocode([]).natural_distance() is None
    # the natural cut and the merge distances agree with the tree itself
    cut = three.natural_distance()
    assert cut is not None
    assert len(three.clusters("hierarchical", distance=cut)) == 2
    assert len(three.clusters("hierarchical")) == 2, (
        "no distance: cut at the natural one"
    )
    assert [c.providers for c in three.clusters("hierarchical")] == [["X", "Y"], ["Z"]]


def test_natural_cut_picks_the_largest_gap() -> None:
    Z = np.array(
        [[0, 1, 3.0, 2], [2, 3, 450.0, 2], [4, 5, 820.0, 3], [6, 7, 4200.0, 5]]
    )
    assert natural_cut(Z) == pytest.approx((820 + 4200) / 2)
    assert natural_cut(Z[:1]) is None
    assert natural_cut(linkage_matrix(np.array([[0.0, 0.0], [5.0, 0.0]]))) is None


def test_join_distances(three: Geocode) -> None:
    joins = three.join_distances()
    assert list(joins) == [("X", "Y"), ("X", "Z"), ("Y", "Z")], (
        "pairs in provider order"
    )
    assert joins[("X", "Y")] == pytest.approx(10, rel=0.01)
    assert joins[("X", "Z")] == pytest.approx(1000, rel=0.01)
    assert joins[("Y", "Z")] == pytest.approx(1000, rel=0.01), (
        "complete linkage: the group's diameter"
    )
    assert three.join_distances("single")[("Y", "Z")] == pytest.approx(990, rel=0.01)


def test_join_distances_take_the_closest_pair_and_skip_same_provider() -> None:
    result = Geocode(
        [
            northward(0, "X"),
            northward(5000, "X", 1),
            northward(20, "Y"),
            northward(5010, "Y", 1),
        ]
    )
    joins = result.join_distances()
    assert list(joins) == [("X", "Y")], "no pair of a provider with itself"
    assert joins[("X", "Y")] == pytest.approx(10, rel=0.01), (
        "the lowest join of any X with any Y"
    )
    assert Geocode([northward(0, "X"), northward(50, "X", 1)]).join_distances() == {}
    assert Geocode([northward(0, "X")]).join_distances() == {}


def test_linkage(three: Geocode) -> None:
    Z = three.linkage()
    assert Z.shape == (2, 4)
    assert Z[:, 2].tolist() == pytest.approx([10, 1000], rel=0.01)
    assert three.linkage() is Z, "cached"
    assert three.linkage("single") is not Z
    with pytest.raises(ValueError):
        Geocode(list(three)[:1]).linkage()


def test_on_real_candidates(high_street: list[Candidate]) -> None:
    result = Geocode(high_street)
    merges = result.merge_distances()
    assert len(merges) == 6 and merges == sorted(merges)
    radius = result.mbc_radius
    assert radius is not None
    assert merges[-1] == pytest.approx(2 * radius, rel=0.15), (
        "under complete linkage the root height is about the set's diameter"
    )
    natural = result.natural_distance()
    assert natural is not None and merges[0] < natural < merges[-1]
    joins = result.join_distances()
    assert all(merges[0] <= m <= merges[-1] for m in joins.values())
    assert len(joins) == len(result.providers) * (len(result.providers) - 1) // 2
