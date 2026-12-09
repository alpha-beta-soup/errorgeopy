"""A :class:`Candidate` is one answer from one geocoding provider: a
``geopy.location.Location`` together with the name of the provider that
produced it and its rank in that provider's own list of results. Every
result that errorgeopy returns is a collection of candidates, so the question
"which providers agree?" can always be answered.

:class:`CandidateCollection` is the common base of :class:`~errorgeopy.Geocode`
(forward geocoding results) and :class:`~errorgeopy.ReverseGeocode` (reverse
geocoding results).

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any, TypeVar, Union

from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint
from shapely.geometry import Point

from errorgeopy import _utils
from errorgeopy.precision import Precision, precision_of


@dataclass(frozen=True)
class Candidate:
    """One geocoding result and where it came from.

    Attributes:
        location: the parsed response, a ``geopy.location.Location``, with
            ``address``, ``point`` and ``raw`` attributes.
        provider: the name of the geocoding service that produced it, as
            :attr:`errorgeopy.Geocoder.name` (for example ``"Nominatim"``).
        rank: the position of this result in the provider's own list of
            results, counting from 0. Only ever greater than 0 when a
            provider was asked for more than one result
            (``exactly_one=False``).
        precision: how precisely the provider claims to have located the
            query, normalised to the :class:`~errorgeopy.Precision` scale.
            :class:`~errorgeopy.GeocoderPool` fills this in from the raw
            response; see :meth:`from_location` to do the same by hand.
    """

    location: GeopyLocation
    provider: str
    rank: int = 0
    precision: Precision = Precision.UNKNOWN

    def __post_init__(self) -> None:
        if not isinstance(self.location, GeopyLocation):
            raise TypeError(
                "Candidate.location must be a geopy.location.Location, "
                f"got {type(self.location).__name__}"
            )
        if not isinstance(self.provider, str) or not self.provider:
            raise TypeError("Candidate.provider must be a non-empty string")
        if not isinstance(self.rank, int) or self.rank < 0:
            raise TypeError("Candidate.rank must be a non-negative integer")
        if not isinstance(self.precision, Precision):
            raise TypeError("Candidate.precision must be a Precision")

    @classmethod
    def from_location(
        cls,
        location: GeopyLocation,
        provider: str,
        rank: int = 0,
        service: str | None = None,
    ) -> Candidate:
        """A candidate whose precision is read from the location's raw
        response by the mapping registered for ``service``, the name of the
        geopy geocoder class that produced it (defaults to ``provider``).
        """
        precision = precision_of(service or provider, location.raw)
        return cls(location, provider, rank, precision)

    def __str__(self) -> str:
        return self.address

    def __hash__(self) -> int:
        point = self.location.point
        return hash(
            (
                self.location.address,
                None if point is None else tuple(point),
                self.provider,
                self.rank,
                self.precision,
            )
        )

    @property
    def address(self) -> str:
        """The address string the provider returned."""
        address: str = self.location.address
        return address

    @property
    def point(self) -> GeopyPoint:
        """The ``geopy.point.Point`` (latitude, longitude, altitude) the
        provider returned."""
        point: GeopyPoint = self.location.point
        return point

    @property
    def raw(self) -> Any:
        """The provider's raw response, as parsed by geopy."""
        return self.location.raw

    @property
    def geometry(self) -> Point:
        """The point as a ``shapely.geometry.Point`` in WGS84 (x=longitude,
        y=latitude, z=altitude in kilometres)."""
        return _utils.geopy_point_to_shapely_point(self.point)

    @property
    def properties(self) -> dict[str, Any]:
        """The non-spatial attributes of the candidate, as used in GeoJSON
        output: ``provider``, ``rank``, ``address`` and ``precision`` (as a
        lower-case name, for example ``"street"``)."""
        return {
            "provider": self.provider,
            "rank": self.rank,
            "address": self.address,
            "precision": str(self.precision),
        }

    def feature(self, **extra: Any) -> dict[str, Any]:
        """The candidate as a GeoJSON Feature (a dictionary), with
        :attr:`properties` plus any ``extra`` keyword arguments as
        properties."""
        return {
            "type": "Feature",
            "geometry": self.geometry.__geo_interface__,
            "properties": {**self.properties, **extra},
        }

    @property
    def __geo_interface__(self) -> dict[str, Any]:
        return self.feature()


CandidatesLike = Union[None, Candidate, Iterable[Candidate]]
C = TypeVar("C", bound="CandidateCollection")


def coerce_candidates(candidates: CandidatesLike) -> list[Candidate]:
    """Normalises None, a single :class:`Candidate` or an iterable of them to
    a list, raising ``TypeError`` for anything else (including bare geopy
    locations, which carry no provenance).
    """
    if candidates is None:
        return []
    if isinstance(candidates, Candidate):
        return [candidates]
    result = list(candidates)
    bad = [type(c).__name__ for c in result if not isinstance(c, Candidate)]
    if bad:
        raise TypeError(
            f"expected errorgeopy.Candidate objects, got {bad}; wrap geopy "
            "locations as Candidate(location, provider)"
        )
    return result


class CandidateCollection:
    """An ordered collection of :class:`Candidate` objects: the answers of
    several providers to one query. Iterating yields candidates. The base of
    :class:`~errorgeopy.Geocode` and :class:`~errorgeopy.ReverseGeocode`.
    """

    def __init__(self, candidates: CandidatesLike = None, query: Any = None) -> None:
        self._candidates: list[Candidate] = coerce_candidates(candidates)
        self._query = query

    def __str__(self) -> str:
        return "\n".join(self.addresses)

    def __repr__(self) -> str:
        query = "" if self._query is None else f", query={self._query!r}"
        return f"{type(self).__name__}({self._candidates!r}{query})"

    @property
    def query(self) -> Any:
        """What was asked: the address string (forward) or point (reverse)
        the candidates answer, as set by :class:`~errorgeopy.GeocoderPool`,
        or None for a collection built by hand. Views such as
        :meth:`by_provider` keep it."""
        return self._query

    def __len__(self) -> int:
        return len(self._candidates)

    def __iter__(self) -> Iterator[Candidate]:
        return iter(self._candidates)

    def __getitem__(self, index: int) -> Candidate:
        return self._candidates[index]

    def __bool__(self) -> bool:
        return bool(self._candidates)

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return self._candidates == other._candidates

    def _new(self: C, candidates: Iterable[Candidate]) -> C:
        """A collection of the same type holding ``candidates``, for the
        same query."""
        return type(self)(candidates, query=self._query)

    # ------------------------------------------------------------------ #
    # Members
    # ------------------------------------------------------------------ #

    @property
    def candidates(self) -> list[Candidate]:
        """The candidates, in the order the providers are configured and, for
        a provider returning several results, in the provider's own order."""
        return self._candidates

    @property
    def locations(self) -> list[GeopyLocation]:
        """The ``geopy.location.Location`` of each candidate."""
        return [c.location for c in self._candidates]

    @property
    def addresses(self) -> list[str]:
        """The address string of each candidate."""
        return [c.address for c in self._candidates]

    @property
    def points(self) -> list[GeopyPoint]:
        """The ``geopy.point.Point`` of each candidate: geodetic points with
        latitude, longitude and altitude (kilometres, 0 when the provider
        gives none)."""
        return [c.point for c in self._candidates]

    @property
    def providers(self) -> list[str]:
        """The distinct providers that produced the candidates, in first-seen
        order. For a cluster, these are the providers that agree."""
        return list(dict.fromkeys(c.provider for c in self._candidates))

    def by_provider(self: C, provider: str) -> C:
        """The candidates produced by one provider, as a collection of the
        same type (empty if the provider produced none)."""
        return self._new(c for c in self._candidates if c.provider == provider)

    def first_choices(self: C) -> C:
        """Each provider's top-ranked result only, as a collection of the
        same type: one candidate per provider, which is the fair basis for
        measuring disagreement when some providers return several results."""
        return self._new(c for c in self._candidates if c.rank == 0)

    @property
    def precisions(self) -> list[Precision]:
        """The :class:`~errorgeopy.Precision` of each candidate."""
        return [c.precision for c in self._candidates]

    def at_least(self: C, precision: Precision) -> C:
        """The candidates located at least as precisely as ``precision``, as
        a collection of the same type. Candidates of unknown precision are
        excluded unless ``precision`` is :attr:`Precision.UNKNOWN`. For
        example, to measure disagreement without suburb-level matches::

            result.at_least(Precision.STREET).mbc_radius
        """
        return self._new(c for c in self._candidates if c.precision >= precision)

    # ------------------------------------------------------------------ #
    # GeoJSON
    # ------------------------------------------------------------------ #

    def features(self) -> list[dict[str, Any]]:
        """The candidates as GeoJSON Feature dictionaries, with ``provider``,
        ``rank``, ``address`` and ``precision`` properties, plus ``query``
        (as a string) when the collection has one."""
        return [c.feature(**self._query_property()) for c in self._candidates]

    def _query_property(self) -> dict[str, str]:
        return {} if self._query is None else {"query": str(self._query)}

    @property
    def __geo_interface__(self) -> dict[str, Any]:
        """A GeoJSON FeatureCollection of the candidates."""
        return {"type": "FeatureCollection", "features": self.features()}

    def to_geojson(self, **kwargs: Any) -> str:
        """The candidates as a GeoJSON FeatureCollection string. Keyword
        arguments go to ``json.dumps`` (for example ``indent=2``)."""
        return json.dumps(self.__geo_interface__, **kwargs)
