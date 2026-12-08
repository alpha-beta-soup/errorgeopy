import os

import pytest
from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint

HERE = os.path.dirname(os.path.realpath(__file__))


def make_location(address, lat, lon, raw=None):
    return GeopyLocation(address, GeopyPoint(lat, lon), raw or {"address": address})


@pytest.fixture
def configfile():
    return os.path.join(HERE, "config.yml")


@pytest.fixture
def high_street():
    """Seven plausible candidate results for "High Street, Lower Hutt", in two
    groups a few kilometres apart plus outliers, as recorded from real
    providers in the README."""
    return [
        make_location("High Street, Taita, Lower Hutt", -41.166847, 174.9673),
        make_location("High Street, Boulcott, Lower Hutt", -41.2034803, 174.9215726),
        make_location("High Street, Avalon, Lower Hutt", -41.1890827, 174.9522785),
        make_location("High Street, Manor Park, Lower Hutt", -41.1662641, 174.9716431),
        make_location(
            "High St, Lower Hutt, 5010", -41.20740676599962, 174.9066761100006
        ),
        make_location("High Street, Lower Hutt Central", -41.2067898, 174.9079979),
        make_location("High Street, Petone, Lower Hutt", -41.2250375, 174.8894697),
    ]


@pytest.fixture
def petone():
    """Three near-identical reverse geocodes of one address, plus one that is
    clearly somewhere else."""
    return [
        make_location(
            "10 Aurora Street, Petone, Lower Hutt 5012, New Zealand",
            -41.2296258,
            174.8828724,
        ),
        make_location(
            "10 Aurora St, Petone, Lower Hutt, 5012", -41.2296300, 174.8828700
        ),
        make_location(
            "Aurora Street, Petone, Lower Hutt, Wellington, 5012, New Zealand",
            -41.2296000,
            174.8829000,
        ),
        make_location(
            "Jackson Street, Petone, Lower Hutt, 5012, New Zealand",
            -41.2240000,
            174.8780000,
        ),
    ]
