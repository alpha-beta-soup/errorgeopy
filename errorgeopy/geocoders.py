"""Contains the `Geocoder` and `GeocoderPool` classes, representing one, and a
pool of pre-configured geocoders, respectively.

`Geocoder` is a very thin piece of wrapping over
`geopy.geocoders.base.Geocoder` that primarily just initialises a geopy
geocoder by referring to it by name and passing configuration.

`GeocoderPool` coordinates reading of configuration (file or dictionary) of a
suite of geocoders that you should configure, although a small number are
available with no configuration. The pool then coordinates requests via
individual `Geocoder` objects, handling failures and geocoding in parallel for
the sake of efficiency. Both forward and backward ("reverse") geocoding are
supported, but note that not all geocoding services exposed via `errorgeopy`
support both methods.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

import copy
import json
import warnings
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import geopy
import geopy.exc
from geopy.geocoders import get_geocoder_for_service
from geopy.geocoders.base import Geocoder as GeopyGeocoder

from errorgeopy import __version__
from errorgeopy.address import Address
from errorgeopy.location import Location

USER_AGENT = f"errorgeopy/{__version__}"


def default_geocoders() -> list:
    """The geocoders used by a :class:`GeocoderPool` when none are configured:
    the free, no-sign-up services supported by geopy (Nominatim, ArcGIS and
    Photon). Built on demand rather than at import time.

    Note that each of these services has a usage policy; in particular
    Nominatim asks for a descriptive user agent and at most one request per
    second. Pass your own configured geocoders for anything beyond light use.
    """
    from geopy.geocoders import ArcGIS, Nominatim, Photon

    return [
        Nominatim(user_agent=USER_AGENT),
        ArcGIS(user_agent=USER_AGENT),
        Photon(user_agent=USER_AGENT),
    ]


def _action(geocoder, query, method, kwargs=None, skip_errors=True):
    """Private function, performs a geocoding action.

    Args:
        geocoder (geopy.geocoders.base.Geocoder): A geocoder to run a query
            against.
        query (str, tuple): The address (forward) or location (reverse) you
            wish to geocode.
        method (str): The name of the method to call on the geocoder (e.g.
            "reverse", "geocode").

    Kwargs:
        kwargs (dict): Kwargs for the method.
        skip_errors (bool): If a service error (timeout, quota, unavailable,
            authentication) is encountered, controls whether the exception is
            raised, or whether a warning is emitted and the service's result
            is treated as empty.
    """
    func = getattr(geocoder, method, None)
    if not callable(func):
        raise AttributeError(f"{type(geocoder).__name__} has no method {method!r}")
    try:
        result = func(query, **(kwargs or {}))
    except geopy.exc.GeocoderServiceError as exc:
        if not skip_errors:
            raise
        warnings.warn(
            f"{type(geocoder).__name__}.{method} failed and was skipped: {exc!r}",
            stacklevel=2,
        )
        return []
    except NotImplementedError:
        return []
    if not result:
        return []
    return list(result) if isinstance(result, list) else [result]


def _geocode(geocoder, query, kwargs=None, skip_errors=True):
    """Private function, forward geocodes a string address."""
    return _action(geocoder, query, "geocode", kwargs, skip_errors)


def _reverse(geocoder, query, kwargs=None, skip_errors=True):
    """Private function, reverse geocodes a point."""
    return _action(geocoder, query, "reverse", kwargs, skip_errors)


class Geocoder:
    """A single geocoder exposing access to a geocoding web service with geopy.
    Thin wrapping over the geopy geocoders, holding the keyword arguments to
    use for ``geocode`` and ``reverse`` calls alongside the geopy instance.
    Used by :class:`GeocoderPool`. The base ``geopy.geocoders.base.Geocoder``
    object can be obtained via the ``geocoder`` attribute.
    """

    def __init__(self, name: str, config: Optional[dict] = None, instance=None):
        """A single geocoding service with configuration.

        Args:
            name (str): Name of the geocoding service. Must be a name used by
                geopy (e.g. "Nominatim", "ArcGIS", "GoogleV3").
            config (dict): Configuration for that geocoder, meeting the geopy
                API. The keys ``geocode`` and ``reverse`` are reserved for
                keyword arguments to those methods; all other keys are passed
                to the geopy geocoder's constructor.
            instance (geopy.geocoders.base.Geocoder): an already-constructed
                geopy geocoder to use instead of building one from ``config``.
        """
        self._name = name
        config = dict(config or {})
        self._geocode_kwargs = dict(config.pop("geocode", None) or {})
        self._reverse_kwargs = dict(config.pop("reverse", None) or {})
        self._config = config
        self._instance = instance

    @classmethod
    def from_instance(cls, geocoder, config: Optional[dict] = None) -> "Geocoder":
        """Wraps an existing geopy geocoder instance, optionally with
        ``geocode`` and ``reverse`` keyword arguments in ``config``.
        """
        if not isinstance(geocoder, GeopyGeocoder):
            raise TypeError(
                "expected a geopy.geocoders.base.Geocoder, "
                f"got {type(geocoder).__name__}"
            )
        return cls(type(geocoder).__name__, config, instance=geocoder)

    def __repr__(self):
        return f"Geocoder({self._name!r})"

    @property
    def geocoder(self):
        """The ``geopy.geocoders.base.Geocoder`` instance, built on first
        access from the name and configuration.
        """
        if self._instance is None:
            cls = get_geocoder_for_service(self.name)
            self._instance = cls(**self._config)
        return self._instance

    @property
    def name(self) -> str:
        """The string name of the geocoder."""
        return self._name

    @property
    def config(self) -> dict:
        """The configuration of the geocoder (less the kwargs for the
        ``geocode`` and ``reverse`` methods), as a dictionary.
        """
        return self._config

    @property
    def geocode_kwargs(self) -> dict:
        """Keyword arguments used for ``geocode`` calls."""
        return self._geocode_kwargs

    @property
    def reverse_kwargs(self) -> dict:
        """Keyword arguments used for ``reverse`` calls."""
        return self._reverse_kwargs


class GeocoderPool:
    """A "pool" of geopy geocoders, with configuration specific to each
    service. Represents the inputs for geocoding operations that span across
    multiple providers. Queries are run in parallel across all configured
    geocoding providers, and results are intended to be a composition of
    multiple responses from different providers with coherent configuration
    (e.g. a universal ``country_codes``), although this is not enforced.
    """

    def __init__(self, config: Optional[dict] = None, geocoders=None, skip_errors=True):
        """Initialises a pool of geocoders to run queries over in parallel.

        Args:
            config (dict): A dictionary representing configuration for a suite
                of geocoders to be used for geocoding queries, keyed by geopy
                geocoder name.
            geocoders: An iterable of ``geopy.geocoders.base.Geocoder``
                instances (or :class:`Geocoder` wrappers) to use instead of
                ``config``. If neither is given, :func:`default_geocoders` is
                used.
            skip_errors (bool): whether a failing service is skipped with a
                warning (default) or raises.

        Notes:
            The structure of the configuration file (``GeocoderPool.fromfile``)
            or dictionary (``GeocoderPool.__init__``) must match the names of
            geopy geocoders, their instantiation options, and method signatures
            for ``geocode`` and ``reverse``. See the `geopy documentation`_ for
            possible options. Note in particular that for a large number of
            possible geocoders, authentication tokens are required. They must
            be included in your configuration; so be careful with including
            this file in source control or generally sharing it. The default
            arguments used by geopy will be used if any keyword arguments are
            absent in the configuration.

        .. _`geopy documentation`: https://geopy.readthedocs.io/en/stable/
        """
        self._skip_errors = skip_errors
        if config is not None and geocoders is not None:
            raise TypeError("give either config or geocoders, not both")
        if config is not None:
            if not isinstance(config, dict):
                raise TypeError("GeocoderPool configuration must be a dictionary")
            self._config = config
            cfg = copy.deepcopy(config)
            self._geocoders = [Geocoder(name, cfg[name]) for name in cfg]
        else:
            self._config = None
            if geocoders is None:
                geocoders = default_geocoders()
            if not isinstance(geocoders, Iterable) or isinstance(geocoders, str):
                raise TypeError("GeocoderPool member geocoders must be an iterable")
            self._geocoders = [
                g if isinstance(g, Geocoder) else Geocoder.from_instance(g)
                for g in geocoders
            ]
        self._geocoders = self._dedupe(self._geocoders)

    def __str__(self):
        return "\n".join(g.name for g in self._geocoders)

    def __repr__(self):
        return f"GeocoderPool({[g.name for g in self._geocoders]!r})"

    def __len__(self):
        return len(self._geocoders)

    def __iter__(self):
        return iter(self._geocoders)

    @staticmethod
    def _dedupe(geocoders):
        """Removes geocoders with duplicate names, preserving order, with a
        warning.
        """
        seen, unique = set(), []
        for g in geocoders:
            if g.name in seen:
                warnings.warn(f"Duplicate geocoder {g.name!r} ignored", stacklevel=3)
                continue
            seen.add(g.name)
            unique.append(g)
        return unique

    @property
    def config(self) -> Optional[dict]:
        """The (unmodified) configuration dictionary the pool was built from,
        or None if it was built from geocoder instances.
        """
        return self._config

    @property
    def geocoders(self) -> list:
        """The list of unique :class:`Geocoder` wrappers that will be used when
        geocoding.
        """
        return self._geocoders

    @classmethod
    def fromfile(cls, config, caller=None, **kwargs) -> "GeocoderPool":
        """Instantiates a GeocoderPool from a configuration file. For example,
        a ``config.yml`` file may look like::

            ArcGIS:
              geocode:
                exactly_one: true
              reverse:
                distance: 1000
            Nominatim:
              user_agent: my-application
              geocode:
                country_codes: nz
                addressdetails: true
                language: en
                exactly_one: false
              reverse:
                exactly_one: true
                language: en

        Then you could use this classmethod as follows:

            >>> from errorgeopy.geocoders import GeocoderPool
            >>> gpool = GeocoderPool.fromfile('./config.yml')  # doctest: +SKIP

        Args:
            config (str or Path): path to a configuration file on your system.

        Kwargs:
            caller (function): optional function that will parse the open
                config file into a Python dictionary. If omitted, the file is
                parsed as JSON if its suffix is ``.json`` and as YAML otherwise.
            Remaining keyword arguments are passed to :class:`GeocoderPool`.
        """
        path = Path(config)
        if caller is None:
            if path.suffix.lower() == ".json":
                caller = json.load
            else:
                import yaml

                caller = yaml.safe_load
        with open(path, encoding="utf-8") as cfg:
            return cls(config=caller(cfg), **kwargs)

    def _pool_query(self, query, func, attr, callback, extra_kwargs):
        """Uses ``query`` to perform ``func`` with the kwargs held in the
        ``attr`` attribute of each geocoder, in parallel against all configured
        geocoders. Performs ``callback`` on the flattened list of results.
        """
        geocoders = self.geocoders
        if not geocoders:
            return callback([])

        def run(g):
            kwargs = {**getattr(g, attr), **extra_kwargs}
            return func(g.geocoder, query, kwargs, self._skip_errors)

        with ThreadPoolExecutor(max_workers=len(geocoders)) as pool:
            results = list(pool.map(run, geocoders))
        flattened = [item for sublist in results for item in sublist]
        return callback(flattened)

    def geocode(self, query, **kwargs) -> Location:
        """Forward geocoding: given a string address, return candidate point
        locations from every configured provider, with ways to interrogate the
        spatial error in the result.

        Args:
            query (str): Address you want to find the location of.

        Kwargs:
            Keyword arguments passed to every provider's ``geocode`` method, on
            top of any configured for that provider.

        Returns:
            An ``errorgeopy.location.Location`` instance.
        """
        return self._pool_query(query, _geocode, "geocode_kwargs", Location, kwargs)

    def reverse(self, query, **kwargs) -> Address:
        """Reverse geocoding: given a point location, return candidate string
        addresses from every configured provider, with ways to interrogate the
        uncertainty in the result.

        Args:
            query (``geopy.point.Point``, iterable of (lat, lon), or string as
                "%(latitude)s, %(longitude)s"): The coordinates for which you
                wish to obtain the closest human-readable addresses.

        Kwargs:
            Keyword arguments passed to every provider's ``reverse`` method, on
            top of any configured for that provider.

        Returns:
            An ``errorgeopy.address.Address`` instance.
        """
        return self._pool_query(query, _reverse, "reverse_kwargs", Address, kwargs)
