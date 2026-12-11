"""
.. module:: errorgeopy
   :platform: Unix
   :synopsis: Python geocoding in a disagreeing world.

.. moduleauthor:: Richard Law <richard.m.law@gmail.com>
"""

__version__ = "2.0.0"

from errorgeopy._geometry import Ellipse  # noqa: E402
from errorgeopy.batch import (  # noqa: E402
    METRICS,
    BatchReport,
    Condition,
    ProviderPair,
    ProviderReport,
    batch_report,
)
from errorgeopy.bbox import BBox, bbox_of, register_bbox  # noqa: E402
from errorgeopy.cache import Cache  # noqa: E402
from errorgeopy.candidate import Candidate, CandidateCollection, Dissent  # noqa: E402
from errorgeopy.components import (  # noqa: E402
    COMPARED_COMPONENTS,
    COMPONENTS,
    components_of,
    register_components,
)
from errorgeopy.confidence import confidence_of, register_confidence  # noqa: E402
from errorgeopy.geocode import (  # noqa: E402
    Cluster,
    ClusterMethod,
    Geocode,
    GeocodeClusters,
)
from errorgeopy.geocoders import (  # noqa: E402
    CACHE_POLICIES,
    ConfigError,
    Geocoder,
    GeocoderPool,
    default_geocoders,
    expand_env,
)
from errorgeopy.precision import (  # noqa: E402
    TYPICAL_RADII,
    Precision,
    precision_of,
    register_precision,
)
from errorgeopy.reverse import ReverseGeocode  # noqa: E402

__all__ = [
    "METRICS",
    "__version__",
    "BatchReport",
    "Condition",
    "BBox",
    "bbox_of",
    "Cache",
    "Candidate",
    "components_of",
    "confidence_of",
    "CandidateCollection",
    "CACHE_POLICIES",
    "COMPARED_COMPONENTS",
    "COMPONENTS",
    "Cluster",
    "ClusterMethod",
    "ConfigError",
    "Dissent",
    "Ellipse",
    "Geocode",
    "GeocodeClusters",
    "Geocoder",
    "GeocoderPool",
    "Precision",
    "ProviderPair",
    "ProviderReport",
    "ReverseGeocode",
    "TYPICAL_RADII",
    "batch_report",
    "default_geocoders",
    "expand_env",
    "precision_of",
    "register_bbox",
    "register_components",
    "register_confidence",
    "register_precision",
]
