"""Contains the `Geocoder` and `GeocoderPool` classes, representing one, and a
pool of pre-configured geocoders, respectively.

`Geocoder` is a thin piece of wrapping over `geopy.geocoders.base.Geocoder`
that initialises a geopy geocoder by referring to it by name and passing
configuration, and applies a rate limit and retries to its calls.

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

A provider is normally named after its geopy class, but a configuration block
may carry a ``geocoder`` field naming the class, in which case the block's key
is a name of your choosing. That lets two instances of the same software (say
the public Nominatim and a self-hosted one, or two Pelias servers) sit in one
pool and be told apart in every result's provenance.

A few providers need particular settings to behave well: Nominatim asks for
at most one request per second, and ArcGIS only reports match precision when
asked. ``PROVIDER_DEFAULTS`` holds those settings, which apply unless the
configuration overrides them.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import copy
import json
import os
import queue
import re
import threading
import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import IO, Any, TypeAlias, TypeVar, Union

import geopy.exc
from geopy.extra.rate_limiter import RateLimiter
from geopy.geocoders import get_geocoder_for_service
from geopy.geocoders.base import Geocoder as GeopyGeocoder
from geopy.location import Location as GeopyLocation

from errorgeopy import __version__
from errorgeopy.cache import Cache, canonical
from errorgeopy.candidate import Candidate
from errorgeopy.geocode import Geocode
from errorgeopy.reverse import ReverseGeocode

USER_AGENT = f"errorgeopy/{__version__}"

Config = Mapping[str, Any]
ConfigParser = Callable[[IO[str]], Any]
T = TypeVar("T")
R = TypeVar("R", Geocode, ReverseGeocode)

_ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_RESERVED_KEYS = ("geocode", "reverse", "limits")
CACHE_POLICIES = ("full", "point", "off")
"""What a :class:`~errorgeopy.Cache` may keep of a provider's answers:
``"full"`` (address, point and raw response), ``"point"`` (coordinates only,
so a cached candidate has no address, precision, confidence, components or
box) or ``"off"`` (nothing: every query goes to the provider). Under
``"point"`` an answer is complete when fetched and bare when it comes from
the cache, so a query can measure differently the second time."""

DEFAULT_CACHE: dict[str, Any] = {"policy": "full", "max_age": None}
"""The ``cache`` setting applied to every provider beneath
:data:`PROVIDER_DEFAULTS` and the configuration: keep everything, for as
long as the :class:`~errorgeopy.Cache` itself allows."""

_ARCGIS_FIELDS = (
    "Addr_type",
    "Type",
    "AddNum",
    "StPreDir",
    "StPreType",
    "StName",
    "StType",
    "StDir",
    "StAddr",
    "District",
    "Nbrhd",
    "City",
    "Subregion",
    "Region",
    "RegionAbbr",
    "Postal",
    "CntryName",
    "Country",
)

PROVIDER_DEFAULTS: dict[str, dict[str, dict[str, Any]]] = {
    "Nominatim": {
        "limits": {"min_delay_seconds": 1.0},
        "geocode": {"addressdetails": True},
    },
    "OpenMapQuest": {"geocode": {"addressdetails": True}},
    "PickPoint": {"geocode": {"addressdetails": True}},
    "ArcGIS": {
        "geocode": {"out_fields": list(_ARCGIS_FIELDS)},
        "cache": {"policy": "off"},
    },
    "GoogleV3": {"cache": {"policy": "point", "max_age": 30 * 86400}},
    "MapBox": {"cache": {"policy": "off"}},
    "HereV7": {"cache": {"policy": "full", "max_age": 30 * 86400}},
    # Open data, so kept in full. BANFrance: the Base Adresse Nationale is
    # published under the Licence Ouverte / Open Licence 2.0 (Etalab), which
    # allows reuse, storage and redistribution with attribution
    # (https://www.data.gouv.fr/fr/datasets/base-adresse-nationale/); its
    # API asks only that callers stay under 50 requests a second per IP
    # (https://adresse.data.gouv.fr/outils/api-doc/adresse). DataBC: the BC
    # Address Geocoder is listed under the Open Government Licence - British
    # Columbia 2.0 (https://open.canada.ca/data/dataset/8f4a016f-14db-4def-
    # 8ef9-7c797de1cdd9), which allows copying, publishing and any other
    # lawful use, with the attribution "Contains information licensed under
    # the Open Government Licence - British Columbia"; it says nothing
    # against storing results. Read December 2026.
    "BANFrance": {"cache": {"policy": "full"}},
    "DataBC": {"cache": {"policy": "full"}},
}
"""Per-service defaults for the ``geocode``, ``reverse``, ``limits`` and
``cache`` configuration blocks, keyed by geopy geocoder class name, applied
beneath whatever the configuration sets.

The ``cache`` defaults follow the providers' published terms as of late
2026, which you should check for yourself before keeping a cache on disk:
the ArcGIS World Geocoding Service forbids storing results unless the
request sets ``forStorage`` (a billed option geopy does not expose), so it is
not cached at all; Google permits caching coordinates only, for up to 30
days, so only the point is kept and it expires; Mapbox forbids caching
results from its temporary ``mapbox.places`` endpoint, which is the one
geopy calls, so it is not cached; HERE allows keeping results for up to 30
days; the Base Adresse Nationale (BANFrance) and the BC Address Geocoder
(DataBC) are open data, under the Licence Ouverte 2.0 and the Open
Government Licence - British Columbia, which allow results to be kept and
reused with attribution, so they are cached in full; Nominatim asks that
results *be* cached. Nominatim's usage policy asks for at most
one request per second, and it (like the Nominatim-based OpenMapQuest and
PickPoint) only returns address components for forward geocoding when
``addressdetails`` is requested. ArcGIS only reports its ``Addr_type`` (the
basis of :class:`~errorgeopy.Precision` for that provider) and the address
components when ``out_fields`` asks for them."""

DEFAULT_LIMITS: dict[str, Any] = {
    "min_delay_seconds": 0.0,
    "max_retries": 2,
    "error_wait_seconds": 5.0,
    "concurrency": 1,
}
"""The ``limits`` applied to every provider beneath :data:`PROVIDER_DEFAULTS`
and the configuration: no delay between requests, two retries, five
seconds apart, on service errors (timeouts, quota, unavailability), and one
request in flight at a time in batches."""

_RATE_LIMITER_LIMITS = ("min_delay_seconds", "max_retries", "error_wait_seconds")
"""The ``limits`` that configure geopy's ``RateLimiter``; ``concurrency`` is
errorgeopy's own."""

_WINDOW = 256
"""How far ahead of the slowest provider a faster one may run in a batch."""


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
    second (which :data:`PROVIDER_DEFAULTS` applies). Pass your own
    configured geocoders for anything beyond light use.
    """
    from geopy.geocoders import ArcGIS, Nominatim, Photon

    return [
        Nominatim(user_agent=USER_AGENT),
        ArcGIS(user_agent=USER_AGENT),
        Photon(user_agent=USER_AGENT),
    ]


def _cache_block(name: str, *settings: Any) -> dict[str, Any]:
    """The effective ``cache`` setting from :data:`DEFAULT_CACHE` and then
    each of ``settings`` in turn: a policy name, or a mapping with
    ``policy`` and ``max_age`` (seconds, or None) keys."""
    result = dict(DEFAULT_CACHE)
    for setting in settings:
        if setting is None:
            continue
        if isinstance(setting, str):
            setting = {"policy": setting}
        if not isinstance(setting, Mapping):
            raise ConfigError(f"{name!r}: cache must be a policy name or a mapping")
        unknown = set(setting) - set(DEFAULT_CACHE)
        if unknown:
            raise ConfigError(
                f"{name!r}: unknown cache settings {sorted(unknown)}; "
                f"choose from {sorted(DEFAULT_CACHE)}"
            )
        result.update(setting)
    if result["policy"] not in CACHE_POLICIES:
        raise ConfigError(
            f"{name!r}: unknown cache policy {result['policy']!r}; "
            f"choose from {list(CACHE_POLICIES)}"
        )
    age = result["max_age"]
    if age is not None and (
        isinstance(age, bool) or not isinstance(age, (int, float)) or age < 0
    ):
        raise ConfigError(f"{name!r}: cache max_age must be a non-negative number")
    return result


def _service_name(name: str) -> str:
    """The geopy geocoder class name for a service name, without building
    the geocoder; the name itself if geopy does not know it."""
    try:
        cls: type[GeopyGeocoder] = get_geocoder_for_service(name)
    except geopy.exc.GeocoderNotFound:
        return name
    return cls.__name__


class Geocoder:
    """A single geocoder exposing access to a geocoding web service with geopy.
    Thin wrapping over the geopy geocoders, holding the keyword arguments to
    use for ``geocode`` and ``reverse`` calls alongside the geopy instance,
    and applying a rate limit and retries to every call through
    ``geopy.extra.rate_limiter.RateLimiter``. Used by :class:`GeocoderPool`.
    The base ``geopy.geocoders.base.Geocoder`` object can be obtained via the
    ``geocoder`` attribute.
    """

    def __init__(
        self,
        name: str,
        config: Config | None = None,
        instance: GeopyGeocoder | None = None,
    ) -> None:
        """A single geocoding service with configuration.

        Args:
            name: Name of the provider, as it will appear in
                :attr:`Candidate.provider <errorgeopy.Candidate.provider>`.
                Must be a name used by geopy (e.g. "Nominatim", "ArcGIS",
                "GoogleV3") unless ``config`` has a ``geocoder`` key or
                ``instance`` is given, in which case it is free text.
            config: Configuration for that geocoder, meeting the geopy API.
                The key ``geocoder`` names the geopy geocoder class to build
                when ``name`` is not one; ``geocode`` and ``reverse`` are
                reserved for keyword arguments to those methods, and
                ``limits`` for ``min_delay_seconds`` (between requests),
                ``max_retries`` and ``error_wait_seconds`` (on service
                errors) and ``concurrency`` (requests in flight at once in
                a batch), and ``cache`` for what a
                :class:`~errorgeopy.Cache` may keep of this provider's
                answers (a policy from :data:`CACHE_POLICIES`, or a mapping
                of ``policy`` and ``max_age`` in seconds); all other keys
                are passed to the geopy geocoder's constructor. ``${NAME}``
                references to environment variables are expanded.
                :data:`PROVIDER_DEFAULTS` applies beneath.
            instance: an already-constructed geopy geocoder to use instead of
                building one from ``config``.
        """
        self._name = name
        self._instance = instance
        expanded: dict[str, Any] = expand_env(dict(config or {}))
        chosen = expanded.pop("geocoder", None)
        if instance is not None:
            if chosen is not None:
                raise ConfigError(
                    f"{name!r}: 'geocoder' cannot be given alongside an instance"
                )
            self._service = type(instance).__name__
        elif chosen is not None:
            if not isinstance(chosen, str):
                raise ConfigError(f"{name!r}: 'geocoder' must be a string")
            try:
                cls: type[GeopyGeocoder] = get_geocoder_for_service(chosen)
            except geopy.exc.GeocoderNotFound:
                raise ConfigError(
                    f"{name!r}: unknown geocoder {chosen!r}; "
                    "it must be the name of a geopy geocoder"
                ) from None
            self._service = cls.__name__
        else:
            self._service = _service_name(name)
        defaults = PROVIDER_DEFAULTS.get(self._service, {})
        blocks = {
            key: {**defaults.get(key, {}), **(expanded.pop(key, None) or {})}
            for key in _RESERVED_KEYS
        }
        self._geocode_kwargs = blocks["geocode"]
        self._reverse_kwargs = blocks["reverse"]
        self._limits = {**DEFAULT_LIMITS, **blocks["limits"]}
        unknown = set(self._limits) - set(DEFAULT_LIMITS)
        if unknown:
            raise ConfigError(
                f"unknown limits for {name!r}: {sorted(unknown)}; "
                f"choose from {sorted(DEFAULT_LIMITS)}"
            )
        concurrency = self._limits["concurrency"]
        if (
            isinstance(concurrency, bool)
            or not isinstance(concurrency, int)
            or concurrency < 1
        ):
            raise ConfigError(
                f"limits.concurrency for {name!r} must be a whole number of at "
                f"least 1, not {concurrency!r}"
            )
        self._cache_policy = _cache_block(
            name, defaults.get("cache"), expanded.pop("cache", None)
        )
        self._config = expanded
        self._limiter: RateLimiter | None = None
        self._limiter_lock = threading.Lock()

    @classmethod
    def from_instance(
        cls,
        geocoder: GeopyGeocoder,
        config: Config | None = None,
        name: str | None = None,
    ) -> Geocoder:
        """Wraps an existing geopy geocoder instance, optionally with
        ``geocode``, ``reverse`` and ``limits`` blocks in ``config``, under
        ``name`` (default: the geopy class name).
        """
        if not isinstance(geocoder, GeopyGeocoder):
            raise TypeError(
                "expected a geopy.geocoders.base.Geocoder, "
                f"got {type(geocoder).__name__}"
            )
        return cls(name or type(geocoder).__name__, config, instance=geocoder)

    def __repr__(self) -> str:
        if self._service != self._name:
            return f"Geocoder({self._name!r}, service={self._service!r})"
        return f"Geocoder({self._name!r})"

    @property
    def geocoder(self) -> GeopyGeocoder:
        """The ``geopy.geocoders.base.Geocoder`` instance, built on first
        access from the name and configuration.
        """
        if self._instance is None:
            cls = get_geocoder_for_service(self.service)
            self._instance = cls(**self._config)
        return self._instance

    @property
    def name(self) -> str:
        """The provider's name, as it appears in
        :attr:`Candidate.provider <errorgeopy.Candidate.provider>`: the
        configuration key, or the geopy class name."""
        return self._name

    @property
    def service(self) -> str:
        """The geopy geocoder class name (for example ``"Nominatim"``), which
        selects the provider defaults and the precision mapping. Several
        providers in a pool may share a service under different names."""
        return self._service

    @property
    def config(self) -> dict[str, Any]:
        """The configuration of the geocoder (less the ``geocode``,
        ``reverse`` and ``limits`` blocks), as a dictionary, with
        environment variables expanded.
        """
        return self._config

    @property
    def geocode_kwargs(self) -> dict[str, Any]:
        """Keyword arguments used for ``geocode`` calls, provider defaults
        included."""
        return self._geocode_kwargs

    @property
    def reverse_kwargs(self) -> dict[str, Any]:
        """Keyword arguments used for ``reverse`` calls, provider defaults
        included."""
        return self._reverse_kwargs

    @property
    def concurrency(self) -> int:
        """How many requests to this provider :meth:`GeocoderPool.geocode_many`
        and :meth:`GeocoderPool.reverse_many` keep in flight at once: the
        ``concurrency`` limit, 1 unless configured."""
        concurrency: int = self._limits["concurrency"]
        return concurrency

    @property
    def limits(self) -> dict[str, Any]:
        """The effective ``min_delay_seconds``, ``max_retries``,
        ``error_wait_seconds`` and ``concurrency``."""
        return self._limits

    @property
    def cache_policy(self) -> dict[str, Any]:
        """The effective cache setting: ``policy`` (one of
        :data:`CACHE_POLICIES`) and ``max_age`` (seconds, or None)."""
        return self._cache_policy

    def _dispatch(self, method: str, query: Any, **kwargs: Any) -> Any:
        return getattr(self.geocoder, method)(query, **kwargs)

    @property
    def limiter(self) -> RateLimiter:
        """The ``RateLimiter`` through which every call to this geocoder
        passes: one per geocoder, shared by ``geocode`` and ``reverse``, so
        the delay applies to the service, not the method."""
        with self._limiter_lock:
            if self._limiter is None:
                self._limiter = RateLimiter(
                    self._dispatch,
                    swallow_exceptions=False,
                    **{k: self._limits[k] for k in _RATE_LIMITER_LIMITS},
                )
            return self._limiter

    def call(
        self,
        method: str,
        query: Any,
        kwargs: Mapping[str, Any] | None = None,
        skip_errors: bool = True,
    ) -> list[GeopyLocation] | None:
        """Performs ``method`` (``"geocode"`` or ``"reverse"``) on the
        geocoder with the rate limit and retries applied, returning its
        results as a list.

        Args:
            method: the name of the method to call on the geopy geocoder.
            query: the address (forward) or location (reverse) to geocode.
            kwargs: keyword arguments for the method; these replace, rather
                than add to, :attr:`geocode_kwargs` or :attr:`reverse_kwargs`.
            skip_errors: if a service error (timeout, quota, unavailable,
                authentication) persists after the retries, controls whether
                the exception is raised, or whether a warning is emitted and
                None is returned.

        Returns:
            The results as a list (empty for no match), or None if the
            service failed and the error was skipped. A method the service
            does not implement (or, for ``geocode`` and ``reverse``, that its
            geopy class lacks, as DataBC lacks ``reverse``) counts as no
            match.
        """
        if not callable(getattr(self.geocoder, method, None)):
            if method in ("geocode", "reverse"):
                # Some geopy geocoders (DataBC) have no reverse at all.
                return []
            raise AttributeError(f"{self.service} has no method {method!r}")
        try:
            result = self.limiter(method, query, **(kwargs or {}))
        except geopy.exc.GeocoderServiceError as exc:
            if not skip_errors:
                raise
            warnings.warn(
                f"{self.service}.{method} failed and was skipped: {exc!r}",
                stacklevel=2,
            )
            return None
        except NotImplementedError:
            return []
        if not result:
            return []
        return list(result) if isinstance(result, list) else [result]


GeocoderLike: TypeAlias = GeopyGeocoder | Geocoder
CacheLike = Union[None, str, "os.PathLike[str]", Cache]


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
        cache: CacheLike = None,
    ) -> None:
        """Initialises a pool of geocoders to run queries over in parallel.

        Args:
            config: A dictionary representing configuration for a suite of
                geocoders to be used for geocoding queries, keyed by geopy
                geocoder name, or by a name of your own for a block with a
                ``geocoder`` field (see :class:`Geocoder`).
            geocoders: An iterable of ``geopy.geocoders.base.Geocoder``
                instances (or :class:`Geocoder` wrappers) to use instead of
                ``config``. If neither is given, :func:`default_geocoders` is
                used.
            skip_errors: whether a failing service is skipped with a warning
                (default) or raises. A skipped provider is listed in the
                result's :attr:`~errorgeopy.CandidateCollection.failed`.
            cache: a :class:`~errorgeopy.Cache`, or the path of a SQLite
                file to keep one in (created if missing), in which
                providers' answers are stored so that repeated queries send
                no requests. What is kept of each provider's answers
                follows its ``cache`` setting (see :class:`Geocoder` and
                :data:`PROVIDER_DEFAULTS`). None (the default) caches
                nothing.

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
        self._cache: Cache | None
        # A cache opened here from a path is the pool's to close; a Cache
        # passed in is the caller's.
        self._owns_cache = not (cache is None or isinstance(cache, Cache))
        if cache is None or isinstance(cache, Cache):
            self._cache = cache
        else:
            self._cache = Cache(cache)

    def close(self) -> None:
        """Closes the cache if the pool opened it from a path. A
        :class:`~errorgeopy.Cache` passed in is left open, for its owner to
        close. The pool can also be used as a context manager::

            with GeocoderPool(cache="geocodes.sqlite") as pool:
                results = list(pool.geocode_many(addresses))
        """
        if self._owns_cache and self._cache is not None:
            self._cache.close()

    def __enter__(self) -> GeocoderPool:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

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

    @property
    def cache(self) -> Cache | None:
        """The :class:`~errorgeopy.Cache` answers are kept in, or None."""
        return self._cache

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
              cache: full          # only with a licence to store results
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
              limits:
                min_delay_seconds: 1.0
            GoogleV3:
              api_key: ${GOOGLE_API_KEY}
            nominatim-local:
              geocoder: Nominatim
              domain: nominatim.example.internal
              limits:
                min_delay_seconds: 0
                concurrency: 4

        A block whose key is not a geopy geocoder names one in its
        ``geocoder`` field; the key is then the provider's name in results.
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

    # ------------------------------------------------------------------ #
    # Queries
    # ------------------------------------------------------------------ #

    def _candidates(
        self, g: Geocoder, method: str, query: Any, extra_kwargs: Mapping[str, Any]
    ) -> list[Candidate] | None:
        """One provider's answers to one query, as candidates: from the
        cache if possible, otherwise from the service (and into the cache,
        unless the service failed). An empty list is no match (cached or
        not); None is a failure that was skipped."""
        kwargs = {**getattr(g, f"{method}_kwargs"), **extra_kwargs}
        policy = g.cache_policy["policy"]
        key = None
        if self._cache is not None and policy != "off":
            key = Cache.key(g.name, g.config, method, kwargs, query, policy)
            cached = self._cache.get(key, g.cache_policy["max_age"])
            if cached is not None:
                return self._wrap(g, cached)
        results = g.call(method, query, kwargs, self._skip_errors)
        if results is None:
            return None
        if key is not None and self._cache is not None:
            self._cache.put(key, results, point_only=policy == "point")
        return self._wrap(g, results)

    @staticmethod
    def _wrap(g: Geocoder, results: Iterable[GeopyLocation]) -> list[Candidate]:
        return [
            Candidate.from_location(loc, g.name, rank, g.service)
            for rank, loc in enumerate(results)
        ]

    @staticmethod
    def _assemble(
        factory: Callable[..., R],
        query: Any,
        geocoders: Iterable[Geocoder],
        outcomes: Iterable[list[Candidate] | None],
    ) -> R:
        """A result from each provider's outcome, in provider order: its
        candidates, an empty list for no match, or None for a failure that
        was skipped."""
        asked: list[str] = []
        failed: list[str] = []
        no_match: list[str] = []
        candidates: list[Candidate] = []
        for g, outcome in zip(geocoders, outcomes, strict=True):
            asked.append(g.name)
            if outcome is None:
                failed.append(g.name)
            elif not outcome:
                no_match.append(g.name)
            else:
                candidates.extend(outcome)
        return factory(
            candidates, query=query, asked=asked, no_match=no_match, failed=failed
        )

    def _pool_query(
        self,
        query: Any,
        method: str,
        extra_kwargs: Mapping[str, Any],
        factory: Callable[..., R],
    ) -> R:
        """Runs ``method`` for ``query`` in parallel against all configured
        geocoders, returning a result of the candidates in provider order,
        with which providers were asked, found no match and failed."""
        geocoders = self.geocoders
        if not geocoders:
            return factory(query=query, asked=[])
        with ThreadPoolExecutor(max_workers=len(geocoders)) as pool:
            outcomes = list(
                pool.map(
                    lambda g: self._candidates(g, method, query, extra_kwargs),
                    geocoders,
                )
            )
        return self._assemble(factory, query, geocoders, outcomes)

    def geocode(self, query: str, **kwargs: Any) -> Geocode:
        """Forward geocoding: given a string address, return candidate point
        locations from every configured provider, with ways to interrogate the
        spatial error in the result. The result also records which providers
        were asked, which found no match and which failed
        (:attr:`~errorgeopy.CandidateCollection.asked`, ``no_match``,
        ``failed`` and ``response_rate``).

        Args:
            query: Address you want to find the location of.
            **kwargs: passed to every provider's ``geocode`` method, on top
                of any configured for that provider.
        """
        return self._pool_query(query, "geocode", kwargs, Geocode)

    def reverse(self, query: Any, **kwargs: Any) -> ReverseGeocode:
        """Reverse geocoding: given a point location, return candidate string
        addresses from every configured provider, with ways to interrogate the
        uncertainty in the result. The result records which providers were
        asked and how each responded, as :meth:`geocode` does.

        Args:
            query: ``geopy.point.Point``, iterable of (lat, lon), or string as
                "%(latitude)s, %(longitude)s": the coordinates for which you
                wish to obtain the closest human-readable addresses.
            **kwargs: passed to every provider's ``reverse`` method, on top
                of any configured for that provider.
        """
        return self._pool_query(query, "reverse", kwargs, ReverseGeocode)

    def geocode_many(self, queries: Iterable[str], **kwargs: Any) -> Iterator[Geocode]:
        """Forward geocodes many addresses, yielding one :class:`Geocode`
        per query, in order, as each is complete.

        Each provider works through the list in its own threads at its own
        rate limit, so a slow provider (Nominatim at one request per second)
        never holds the others back, and the whole run takes about as long
        as the slowest provider needs. A provider configured with
        ``limits: {concurrency: n}`` keeps up to ``n`` requests in flight,
        which shortens a run when its responses are slow; the rate limit
        still spaces the start of each request by ``min_delay_seconds``.
        Results are yielded lazily, so a large list starts producing at once
        and the loop may be wrapped in a progress bar. Identical queries are
        geocoded once. Each result carries its query as
        :attr:`Geocode.query <errorgeopy.CandidateCollection.query>`.

        Args:
            queries: the addresses to find.
            **kwargs: passed to every provider's ``geocode`` method, on top
                of any configured for that provider.
        """
        return self._pool_many(queries, "geocode", kwargs, Geocode)

    def reverse_many(
        self, queries: Iterable[Any], **kwargs: Any
    ) -> Iterator[ReverseGeocode]:
        """Reverse geocodes many points, yielding one :class:`ReverseGeocode`
        per query, in order, as each is complete. See :meth:`geocode_many`.

        Args:
            queries: the points to find addresses for, each as for
                :meth:`reverse`.
            **kwargs: passed to every provider's ``reverse`` method, on top
                of any configured for that provider.
        """
        return self._pool_many(queries, "reverse", kwargs, ReverseGeocode)

    def _pool_many(
        self,
        queries: Iterable[Any],
        method: str,
        extra_kwargs: Mapping[str, Any],
        factory: Callable[..., R],
    ) -> Iterator[R]:
        queries = list(queries)
        # Distinct queries, in first-seen order, and each query's index among them.
        unique: list[Any] = []
        index_of: list[int] = []
        seen: dict[str, int] = {}
        for query in queries:
            token = json.dumps(canonical(query), sort_keys=True)
            if token not in seen:
                seen[token] = len(unique)
                unique.append(query)
            index_of.append(seen[token])
        geocoders = self.geocoders
        if not geocoders or not unique:
            for query in queries:
                yield factory(query=query, asked=[])
            return

        done = threading.Event()
        progress = threading.Condition()
        yielded = 0  # how many distinct queries have been assembled
        answers: queue.Queue[tuple[int, int, Any]] = queue.Queue()

        # Each provider's workers take the next query from a shared counter,
        # so with concurrency above 1 several queries are in flight at once.
        claim = threading.Lock()
        claimed = [0] * len(geocoders)

        def work(provider: int, g: Geocoder) -> None:
            try:
                while True:
                    with claim:
                        i = claimed[provider]
                        claimed[provider] += 1
                    if i >= len(unique):
                        return
                    with progress:
                        while not done.is_set() and i - yielded > _WINDOW:
                            progress.wait()
                    if done.is_set():
                        return
                    query = unique[i]
                    answers.put(
                        (i, provider, self._candidates(g, method, query, extra_kwargs))
                    )
            except BaseException as exc:
                answers.put((-1, provider, exc))

        threads = [
            threading.Thread(
                target=work,
                args=(p, g),
                daemon=True,
                name=f"errorgeopy-{g.name}-{n}",
            )
            for p, g in enumerate(geocoders)
            for n in range(min(g.concurrency, len(unique)))
        ]
        for t in threads:
            t.start()
        try:
            pending: dict[int, dict[int, list[Candidate] | None]] = {}
            results: dict[int, R] = {}
            next_query = 0
            for u in index_of:
                while u >= next_query:
                    # Collect answers until every provider has answered next_query.
                    while len(pending.get(next_query, {})) < len(geocoders):
                        i, provider, payload = answers.get()
                        if i < 0:
                            raise payload
                        pending.setdefault(i, {})[provider] = payload
                    by_provider = pending.pop(next_query)
                    results[next_query] = self._assemble(
                        factory,
                        unique[next_query],
                        geocoders,
                        (by_provider[p] for p in range(len(geocoders))),
                    )
                    next_query += 1
                    with progress:
                        yielded = next_query
                        progress.notify_all()
                yield results[u]
        finally:
            done.set()
            with progress:
                progress.notify_all()
            for t in threads:
                t.join(timeout=1.0)
