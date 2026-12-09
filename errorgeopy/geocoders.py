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
support both methods. Every result is wrapped as a `Candidate` carrying the
name of the geocoder that produced it and the precision it claims.

Configuration values may refer to environment variables as ``${NAME}`` or
``${NAME:-default}``, so that API keys can be kept out of configuration files.

A few providers need to be asked for the fields that reveal match precision;
``PROVIDER_DEFAULTS`` holds those keyword arguments, which the pool applies
unless the configuration overrides them.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import copy
import json
import os
import re
import warnings
from collections.abc import Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import IO, Any, Callable, TypeVar, Union

import geopy.exc
from geopy.geocoders import get_geocoder_for_service
from geopy.geocoders.base import Geocoder as GeopyGeocoder
from geopy.location import Location as GeopyLocation

from errorgeopy import __version__
from errorgeopy.candidate import Candidate
from errorgeopy.geocode import Geocode
from errorgeopy.reverse import ReverseGeocode

USER_AGENT = f"errorgeopy/{__version__}"

PROVIDER_DEFAULTS: dict[str, dict[str, dict[str, Any]]] = {
    "ArcGIS": {"geocode_kwargs": {"out_fields": ["Addr_type", "Type"]}},
}
"""Keyword arguments applied to ``geocode`` and ``reverse`` calls of
particular geopy geocoder classes when neither the configuration nor the call
sets them. ArcGIS only reports its ``Addr_type`` (the basis of
:class:`~errorgeopy.Precision` for that provider) when ``out_fields`` asks
for it."""

Config = Mapping[str, Any]
ConfigParser = Callable[[IO[str]], Any]
T = TypeVar("T")

_ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


class ConfigError(ValueError):
    """Raised for invalid geocoder configuration, including a reference to
    an environment variable that is not set."""


def expand_env(value: T) -> T:
    """Recursively replaces ``${NAME}`` and ``${NAME:-default}`` in the
    strings of a configuration structure with environment variables.

    A reference to an unset variable with no default raises
    :class:`ConfigError`. Non-string values are returned unchanged.
    """
    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise ConfigError(
                f"configuration refers to environment variable {name!r}, "
                "which is not set"
            )

        return _ENV_REFERENCE.sub(replace, value)  # type: ignore[return-value]
    if isinstance(value, Mapping):
        return {k: expand_env(v) for k, v in value.items()}  # type: ignore[return-value]
    if isinstance(value, list):
        return [expand_env(v) for v in value]  # type: ignore[return-value]
    return value


def default_geocoders() -> list[GeopyGeocoder]:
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


def _action(
    geocoder: GeopyGeocoder,
    query: Any,
    method: str,
    kwargs: Mapping[str, Any] | None = None,
    skip_errors: bool = True,
) -> list[GeopyLocation]:
    """Private function, performs a geocoding action.

    Args:
        geocoder: A geocoder to run a query against.
        query: The address (forward) or location (reverse) to geocode.
        method: The name of the method to call on the geocoder (e.g.
            "reverse", "geocode").
        kwargs: Keyword arguments for the method.
        skip_errors: If a service error (timeout, quota, unavailable,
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


def _geocode(
    geocoder: GeopyGeocoder,
    query: Any,
    kwargs: Mapping[str, Any] | None = None,
    skip_errors: bool = True,
) -> list[GeopyLocation]:
    """Private function, forward geocodes a string address."""
    return _action(geocoder, query, "geocode", kwargs, skip_errors)


def _reverse(
    geocoder: GeopyGeocoder,
    query: Any,
    kwargs: Mapping[str, Any] | None = None,
    skip_errors: bool = True,
) -> list[GeopyLocation]:
    """Private function, reverse geocodes a point."""
    return _action(geocoder, query, "reverse", kwargs, skip_errors)


class Geocoder:
    """A single geocoder exposing access to a geocoding web service with geopy.
    Thin wrapping over the geopy geocoders, holding the keyword arguments to
    use for ``geocode`` and ``reverse`` calls alongside the geopy instance.
    Used by :class:`GeocoderPool`. The base ``geopy.geocoders.base.Geocoder``
    object can be obtained via the ``geocoder`` attribute.
    """

    def __init__(
        self,
        name: str,
        config: Config | None = None,
        instance: GeopyGeocoder | None = None,
    ) -> None:
        """A single geocoding service with configuration.

        Args:
            name: Name of the geocoding service. Must be a name used by geopy
                (e.g. "Nominatim", "ArcGIS", "GoogleV3").
            config: Configuration for that geocoder, meeting the geopy API.
                The keys ``geocode`` and ``reverse`` are reserved for keyword
                arguments to those methods; all other keys are passed to the
                geopy geocoder's constructor. ``${NAME}`` references to
                environment variables are expanded.
            instance: an already-constructed geopy geocoder to use instead of
                building one from ``config``.
        """
        self._name = name
        expanded: dict[str, Any] = expand_env(dict(config or {}))
        self._geocode_kwargs: dict[str, Any] = dict(expanded.pop("geocode", None) or {})
        self._reverse_kwargs: dict[str, Any] = dict(expanded.pop("reverse", None) or {})
        self._config = expanded
        self._instance = instance

    @classmethod
    def from_instance(
        cls, geocoder: GeopyGeocoder, config: Config | None = None
    ) -> Geocoder:
        """Wraps an existing geopy geocoder instance, optionally with
        ``geocode`` and ``reverse`` keyword arguments in ``config``.
        """
        if not isinstance(geocoder, GeopyGeocoder):
            raise TypeError(
                "expected a geopy.geocoders.base.Geocoder, "
                f"got {type(geocoder).__name__}"
            )
        return cls(type(geocoder).__name__, config, instance=geocoder)

    def __repr__(self) -> str:
        return f"Geocoder({self._name!r})"

    @property
    def geocoder(self) -> GeopyGeocoder:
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
    def config(self) -> dict[str, Any]:
        """The configuration of the geocoder (less the kwargs for the
        ``geocode`` and ``reverse`` methods), as a dictionary, with
        environment variables expanded.
        """
        return self._config

    @property
    def geocode_kwargs(self) -> dict[str, Any]:
        """Keyword arguments used for ``geocode`` calls."""
        return self._geocode_kwargs

    @property
    def reverse_kwargs(self) -> dict[str, Any]:
        """Keyword arguments used for ``reverse`` calls."""
        return self._reverse_kwargs


GeocoderLike = Union[GeopyGeocoder, Geocoder]


class GeocoderPool:
    """A "pool" of geopy geocoders, with configuration specific to each
    service. Represents the inputs for geocoding operations that span across
    multiple providers. Queries are run in parallel across all configured
    geocoding providers, and results are intended to be a composition of
    multiple responses from different providers with coherent configuration
    (e.g. a universal ``country_codes``), although this is not enforced.
    """

    def __init__(
        self,
        config: Config | None = None,
        geocoders: Iterable[GeocoderLike] | None = None,
        skip_errors: bool = True,
    ) -> None:
        """Initialises a pool of geocoders to run queries over in parallel.

        Args:
            config: A dictionary representing configuration for a suite of
                geocoders to be used for geocoding queries, keyed by geopy
                geocoder name.
            geocoders: An iterable of ``geopy.geocoders.base.Geocoder``
                instances (or :class:`Geocoder` wrappers) to use instead of
                ``config``. If neither is given, :func:`default_geocoders` is
                used.
            skip_errors: whether a failing service is skipped with a warning
                (default) or raises.

        Notes:
            The structure of the configuration file (``GeocoderPool.fromfile``)
            or dictionary (``GeocoderPool.__init__``) must match the names of
            geopy geocoders, their instantiation options, and method signatures
            for ``geocode`` and ``reverse``. See the `geopy documentation`_ for
            possible options. Note in particular that for a large number of
            possible geocoders, authentication tokens are required. Refer to
            them as ``${NAME}`` to read them from environment variables, so
            that the configuration can be shared without the secrets. The
            default arguments used by geopy will be used if any keyword
            arguments are absent in the configuration.

        .. _`geopy documentation`: https://geopy.readthedocs.io/en/stable/
        """
        self._skip_errors = skip_errors
        self._config: dict[str, Any] | None
        if config is not None and geocoders is not None:
            raise TypeError("give either config or geocoders, not both")
        if config is not None:
            if not isinstance(config, Mapping):
                raise TypeError("GeocoderPool configuration must be a mapping")
            self._config = dict(config)
            cfg = copy.deepcopy(self._config)
            wrapped = [Geocoder(name, cfg[name]) for name in cfg]
        else:
            self._config = None
            if geocoders is None:
                geocoders = default_geocoders()
            if isinstance(geocoders, (str, bytes)) or not isinstance(
                geocoders, Iterable
            ):
                raise TypeError("GeocoderPool member geocoders must be an iterable")
            wrapped = [
                g if isinstance(g, Geocoder) else Geocoder.from_instance(g)
                for g in geocoders
            ]
        self._geocoders = self._dedupe(wrapped)

    def __str__(self) -> str:
        return "\n".join(g.name for g in self._geocoders)

    def __repr__(self) -> str:
        return f"GeocoderPool({[g.name for g in self._geocoders]!r})"

    def __len__(self) -> int:
        return len(self._geocoders)

    def __iter__(self) -> Iterator[Geocoder]:
        return iter(self._geocoders)

    @staticmethod
    def _dedupe(geocoders: Iterable[Geocoder]) -> list[Geocoder]:
        """Removes geocoders with duplicate names, preserving order, with a
        warning.
        """
        seen: set[str] = set()
        unique: list[Geocoder] = []
        for g in geocoders:
            if g.name in seen:
                warnings.warn(f"Duplicate geocoder {g.name!r} ignored", stacklevel=3)
                continue
            seen.add(g.name)
            unique.append(g)
        return unique

    @property
    def config(self) -> dict[str, Any] | None:
        """The configuration dictionary the pool was built from, as given
        (environment variable references unexpanded), or None if it was built
        from geocoder instances.
        """
        return self._config

    @property
    def geocoders(self) -> list[Geocoder]:
        """The list of unique :class:`Geocoder` wrappers that will be used when
        geocoding.
        """
        return self._geocoders

    @classmethod
    def fromfile(
        cls,
        config: str | os.PathLike[str],
        caller: ConfigParser | None = None,
        **kwargs: Any,
    ) -> GeocoderPool:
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
            GoogleV3:
              api_key: ${GOOGLE_API_KEY}

        Then you could use this classmethod as follows:

            >>> from errorgeopy.geocoders import GeocoderPool
            >>> gpool = GeocoderPool.fromfile('./config.yml')  # doctest: +SKIP

        Args:
            config: path to a configuration file on your system.
            caller: optional function that will parse the open config file
                into a Python dictionary. If omitted, the file is parsed as
                JSON if its suffix is ``.json`` and as YAML otherwise.
            **kwargs: passed to :class:`GeocoderPool`.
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

    def _pool_query(
        self,
        query: Any,
        func: Callable[..., list[GeopyLocation]],
        attr: str,
        extra_kwargs: Mapping[str, Any],
    ) -> list[Candidate]:
        """Uses ``query`` to perform ``func`` with the kwargs held in the
        ``attr`` attribute of each geocoder, in parallel against all configured
        geocoders, returning the flattened list of results as candidates
        that know their provider and their rank within that provider's
        results.
        """
        geocoders = self.geocoders
        if not geocoders:
            return []

        def run(g: Geocoder) -> list[Candidate]:
            service = type(g.geocoder).__name__
            defaults = PROVIDER_DEFAULTS.get(service, {}).get(attr, {})
            kwargs = {**defaults, **getattr(g, attr), **extra_kwargs}
            results = func(g.geocoder, query, kwargs, self._skip_errors)
            return [
                Candidate.from_location(loc, g.name, rank, service)
                for rank, loc in enumerate(results)
            ]

        with ThreadPoolExecutor(max_workers=len(geocoders)) as pool:
            results = list(pool.map(run, geocoders))
        return [item for sublist in results for item in sublist]

    def geocode(self, query: str, **kwargs: Any) -> Geocode:
        """Forward geocoding: given a string address, return candidate point
        locations from every configured provider, with ways to interrogate the
        spatial error in the result.

        Args:
            query: Address you want to find the location of.
            **kwargs: passed to every provider's ``geocode`` method, on top
                of any configured for that provider.
        """
        return Geocode(self._pool_query(query, _geocode, "geocode_kwargs", kwargs))

    def reverse(self, query: Any, **kwargs: Any) -> ReverseGeocode:
        """Reverse geocoding: given a point location, return candidate string
        addresses from every configured provider, with ways to interrogate the
        uncertainty in the result.

        Args:
            query: ``geopy.point.Point``, iterable of (lat, lon), or string as
                "%(latitude)s, %(longitude)s": the coordinates for which you
                wish to obtain the closest human-readable addresses.
            **kwargs: passed to every provider's ``reverse`` method, on top
                of any configured for that provider.
        """
        return ReverseGeocode(
            self._pool_query(query, _reverse, "reverse_kwargs", kwargs)
        )
