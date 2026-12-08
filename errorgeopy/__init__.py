"""
.. module:: errorgeopy
   :platform: Unix
   :synopsis: Python geocoding in a disagreeing world.

.. moduleauthor:: Richard Law <richard.m.law@gmail.com>
"""

__version__ = "2.0.0"

from errorgeopy.address import Address  # noqa: E402
from errorgeopy.geocoders import Geocoder, GeocoderPool, default_geocoders  # noqa: E402
from errorgeopy.location import Location, LocationClusters  # noqa: E402

__all__ = [
    "__version__",
    "Address",
    "Geocoder",
    "GeocoderPool",
    "Location",
    "LocationClusters",
    "default_geocoders",
]
