from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from typing import Any, TypeVar

import pytest

if os.environ.get("ERRORGEOPY_WITHOUT_PYCOUNTRY"):
    # Test as if the countries extra were not installed.
    sys.modules["pycountry"] = None  # type: ignore[assignment]

from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint

from errorgeopy import Candidate

HERE = os.path.dirname(os.path.realpath(__file__))

T = TypeVar("T")


def some(value: T | None) -> T:
    """Narrows an Optional for the type checker; fails the test if None."""
    assert value is not None
    return value


def make_location(
    address: str, lat: float, lon: float, raw: dict[str, Any] | None = None
) -> GeopyLocation:
    return GeopyLocation(address, GeopyPoint(lat, lon), raw or {"address": address})


def make_candidate(
    address: str, lat: float, lon: float, provider: str = "Test", rank: int = 0
) -> Candidate:
    return Candidate(make_location(address, lat, lon), provider, rank)


@pytest.fixture
def configfile() -> str:
    return os.path.join(HERE, "config.yml")


@pytest.fixture
def high_street() -> list[Candidate]:
    """Seven plausible candidate results for "High Street, Lower Hutt", in two
    groups a few kilometres apart plus outliers, as recorded from real
    providers in the README. Nominatim was asked for several results, the
    others for one."""
    return [
        make_candidate(
            "High Street, Taita, Lower Hutt", -41.166847, 174.9673, "Nominatim", 0
        ),
        make_candidate(
            "High Street, Boulcott, Lower Hutt",
            -41.2034803,
            174.9215726,
            "Nominatim",
            1,
        ),
        make_candidate(
            "High Street, Avalon, Lower Hutt", -41.1890827, 174.9522785, "Nominatim", 2
        ),
        make_candidate(
            "High Street, Manor Park, Lower Hutt",
            -41.1662641,
            174.9716431,
            "Nominatim",
            3,
        ),
        make_candidate(
            "High St, Lower Hutt, 5010", -41.20740676599962, 174.9066761100006, "ArcGIS"
        ),
        make_candidate(
            "High Street, Lower Hutt Central", -41.2067898, 174.9079979, "Photon"
        ),
        make_candidate(
            "High Street, Petone, Lower Hutt", -41.2250375, 174.8894697, "GoogleV3"
        ),
    ]


@pytest.fixture
def petone() -> list[Candidate]:
    """Three near-identical reverse geocodes of one address, plus one that is
    clearly somewhere else."""
    return [
        make_candidate(
            "10 Aurora Street, Petone, Lower Hutt 5012, New Zealand",
            -41.2296258,
            174.8828724,
            "Nominatim",
        ),
        make_candidate(
            "10 Aurora St, Petone, Lower Hutt, 5012", -41.2296300, 174.8828700, "ArcGIS"
        ),
        make_candidate(
            "Aurora Street, Petone, Lower Hutt, Wellington, 5012, New Zealand",
            -41.2296000,
            174.8829000,
            "Photon",
        ),
        make_candidate(
            "Jackson Street, Petone, Lower Hutt, 5012, New Zealand",
            -41.2240000,
            174.8780000,
            "GoogleV3",
        ),
    ]


@pytest.fixture(autouse=True)
def close_caches(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Closes every Cache a test opened. Left open, a cache's database is
    closed by the garbage collector some time later, which Python 3.13 and
    later report as a ResourceWarning in whichever test is running then."""
    from errorgeopy import cache as cache_module

    opened: list[cache_module.Cache] = []
    original = cache_module.Cache.__init__

    def tracking_init(self: cache_module.Cache, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        opened.append(self)

    monkeypatch.setattr(cache_module.Cache, "__init__", tracking_init)
    yield
    for c in opened:
        c.close()
