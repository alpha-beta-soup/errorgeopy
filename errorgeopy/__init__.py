"""
.. module:: errorgeopy
   :platform: Unix
   :synopsis: Python geocoding in a disagreeing world.

.. moduleauthor:: Richard Law <richard.m.law@gmail.com>
"""

__version__ = "2.0.0"

from errorgeopy.address import Address  # noqa: E402
from errorgeopy.geocoders import (  # noqa: E402
    ConfigError,
    Geocoder,
    GeocoderPool,
    default_geocoders,
    expand_env,
)
from errorgeopy.location import (  # noqa: E402
    Cluster,
    ClusterMethod,
    Location,
    LocationClusters,
)

__all__ = [
    "__version__",
    "Address",
    "Cluster",
    "ClusterMethod",
    "ConfigError",
    "Geocoder",
    "GeocoderPool",
    "Location",
    "LocationClusters",
    "default_geocoders",
    "expand_env",
]
