"""A :class:`Candidate` is one answer from one geocoding provider: a
``geopy.location.Location`` together with the name of the provider that
produced it, its rank in that provider's own list of results, the precision
it claims and the components of its address. Every result that errorgeopy
returns is a collection of candidates, so the question "which providers
agree?" can always be answered.

:class:`CandidateCollection` is the common base of :class:`~errorgeopy.Geocode`
(forward geocoding results) and :class:`~errorgeopy.ReverseGeocode` (reverse
geocoding results). It holds the geometry of the answers: hulls, bounding
circle, centroid and medoid, the agreement score and clustering, all
computed in a local azimuthal equidistant projection in metres and returned
in WGS84 longitude/latitude. A shape that crosses the 180° meridian is
returned split there, as a ``MultiPolygon`` (or ``MultiLineString``) with
every longitude from -180 to 180, as GeoJSON (RFC 7946) asks.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeVar, cast

import numpy as np
import shapely
from geopy.location import Location as GeopyLocation
from geopy.point import Point as GeopyPoint
from numpy.typing import NDArray
from shapely.geometry import MultiPoint, MultiPolygon, Point, Polygon, box, shape
from shapely.geometry.base import BaseGeometry

from errorgeopy import _clustering, _geometry, _utils
from errorgeopy._geometry import Ellipse
from errorgeopy._utils import CoordinateTransform
from errorgeopy.bbox import BBox, as_bbox, bbox_of
from errorgeopy.components import (
    COMPARED_COMPONENTS,
    COMPONENTS,
    Components,
    components_of,
    empty_components,
)
from errorgeopy.confidence import confidence_of
from errorgeopy.precision import TYPICAL_RADII, Precision, precision_of

if TYPE_CHECKING:
    import folium
    from geopandas import GeoDataFrame

    from errorgeopy._clustering import LinkageMethod
    from errorgeopy.geocode import ClusterMethod, GeocodeClusters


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
        components: the parts of the address as the provider reports them,
            a dictionary with every key of
            :data:`~errorgeopy.COMPONENTS` and None where the provider gave
            nothing. Filled in from the raw response like ``precision``.
        confidence: how sure the provider says it is of the match, from 0
            to 1, or None for providers that report no such score (see
            :mod:`errorgeopy.confidence`). Distinct from ``precision``:
            a provider can be certain of the suburb and unsure of the house.
        bbox: the bounding box the provider sent with the answer, as
            ``(west, south, east, north)`` in WGS84 degrees, or None for
            providers and answers without one (see :mod:`errorgeopy.bbox`
            for what each provider's box means). Filled in like
            ``precision``.
    """

    location: GeopyLocation
    provider: str
    rank: int = 0
    precision: Precision = Precision.UNKNOWN
    components: Components = field(default_factory=empty_components)
    confidence: float | None = None
    bbox: BBox | None = None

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
        if not isinstance(self.components, dict):
            raise TypeError("Candidate.components must be a dict")
        if self.confidence is not None and (
            isinstance(self.confidence, bool)
            or not isinstance(self.confidence, (int, float))
            or not 0 <= self.confidence <= 1
        ):
            raise TypeError("Candidate.confidence must be between 0 and 1, or None")
        if self.bbox is not None:
            valid = as_bbox(self.bbox)
            if valid is None or any(isinstance(v, (str, bool)) for v in self.bbox):
                raise TypeError(
                    "Candidate.bbox must be (west, south, east, north) degrees "
                    "with west < east and south < north, or None"
                )
            object.__setattr__(self, "bbox", valid)
        unknown = set(self.components) - set(COMPONENTS)
        if unknown:
            raise TypeError(f"unknown address components: {sorted(unknown)}")
        # A copy, so the caller's dict is neither filled in nor shared.
        object.__setattr__(
            self, "components", {key: self.components.get(key) for key in COMPONENTS}
        )

    @classmethod
    def from_location(
        cls,
        location: GeopyLocation,
        provider: str,
        rank: int = 0,
        service: str | None = None,
    ) -> Candidate:
        """A candidate whose precision, address components, match
        confidence and bounding box are read from the location's raw response by the
        mappings registered for ``service``, the name of the geopy geocoder
        class that produced it (defaults to ``provider``).
        """
        key = service or provider
        return cls(
            location,
            provider,
            rank,
            precision_of(key, location.raw),
            components_of(key, location.raw),
            confidence_of(key, location.raw),
            bbox_of(key, location.raw),
        )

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
                self.confidence,
                self.bbox,
            )
        )

    @property
    def address(self) -> str:
        """The address string the provider returned."""
        address: str = self.location.address
        return address

    @property
    def subregion(self) -> str | None:
        """The level below the region, as the provider names it: a county,
        province, department or council area ("Firenze", "King County",
        "Lower Hutt City"). Kept for reading only; it is not compared in
        component agreement, since providers' levels below the region
        differ in kind. None where the provider gave none."""
        return self.components.get("subregion")

    @property
    def subregion_code(self) -> str | None:
        """The ISO 3166-2 code of the :attr:`subregion` (``"IT-FI"``), where
        the provider sent one that is in the ISO lists below the first
        level; None otherwise."""
        return self.components.get("subregion_code")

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
        output: ``provider``, ``rank``, ``address``, ``precision`` (as a
        lower-case name, for example ``"street"``) and ``confidence``."""
        return {
            "provider": self.provider,
            "rank": self.rank,
            "address": self.address,
            "precision": str(self.precision),
            "confidence": self.confidence,
        }  # keys as PROPERTY_COLUMNS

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


CandidatesLike = None | Candidate | Iterable[Candidate]
C = TypeVar("C", bound="CandidateCollection")


PROPERTY_COLUMNS: tuple[str, ...] = (
    "provider",
    "rank",
    "address",
    "precision",
    "confidence",
)
"""The keys of :attr:`Candidate.properties`, in order: the columns of
:meth:`CandidateCollection.to_geodataframe`."""


def _geodataframe(
    features: list[dict[str, Any]], empty_columns: Iterable[str]
) -> GeoDataFrame:
    """A ``geopandas.GeoDataFrame`` in WGS84 from candidate Feature
    dictionaries: properties as columns, in the order of the first feature
    (every feature has the same keys), or ``empty_columns`` when there are
    no features."""
    gpd = _utils.optional_import("geopandas", "geopandas")
    columns = list(features[0]["properties"]) if features else list(empty_columns)
    return gpd.GeoDataFrame(
        [f["properties"] for f in features],
        columns=columns,
        geometry=[shape(f["geometry"]) for f in features],
        crs=_utils.WGS84_NAME,
    )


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


@dataclass(frozen=True)
class Dissent:
    """How the measures of disagreement change when one provider's
    candidates are left out of a collection, as returned by
    :meth:`CandidateCollection.dissent`. Each change is signed so that a
    positive value means the rest agree better without the provider: it was
    pulling against them. Each is None where the measure is undefined with
    or without the provider (for example, fewer than two candidates left).

    Attributes:
        provider: the provider left out.
        removed: how many candidates it had in the collection.
        mbc_shrink: how much smaller :attr:`~CandidateCollection.mbc_radius`
            is without it, in metres.
        agreement_gain: how much higher
            :meth:`~CandidateCollection.agreement` is without it, at the
            distance given to :meth:`~CandidateCollection.dissent`.
        contradiction_drop: how much lower
            :meth:`~CandidateCollection.contradiction` is without it.
    """

    provider: str
    removed: int
    mbc_shrink: float | None
    agreement_gain: float | None
    contradiction_drop: float | None


def _names(names: Iterable[str], what: str) -> tuple[str, ...]:
    if isinstance(names, str):
        raise TypeError(f"{what} must be a list of provider names, not a string")
    result = tuple(names)
    if not all(isinstance(n, str) and n for n in result):
        raise TypeError(f"{what} must hold non-empty provider names")
    if len(set(result)) != len(result):
        raise ValueError(f"{what} names a provider twice: {list(result)}")
    return result


def _responses(
    candidates: Sequence[Candidate],
    asked: Iterable[str] | None,
    no_match: Iterable[str] | None,
    failed: Iterable[str] | None,
) -> tuple[tuple[str, ...] | None, tuple[str, ...], tuple[str, ...]]:
    """Checks ``asked``, ``no_match`` and ``failed`` against each other and
    the candidates, and fills in ``no_match`` when it is not given: the
    providers asked that neither produced a candidate nor failed."""
    if asked is None:
        if no_match is not None or failed is not None:
            raise ValueError("no_match and failed need asked")
        return None, (), ()
    asked_ = _names(asked, "asked")
    failed_ = () if failed is None else _names(failed, "failed")
    answering = {c.provider for c in candidates}
    if no_match is None:
        no_match_ = tuple(p for p in asked_ if p not in answering and p not in failed_)
    else:
        no_match_ = _names(no_match, "no_match")
    for what, names in (("no_match", no_match_), ("failed", failed_)):
        stray = [p for p in names if p not in asked_]
        if stray:
            raise ValueError(f"{what} names providers not asked: {stray}")
    both = set(no_match_) & set(failed_)
    if both:
        raise ValueError(f"providers both without a match and failed: {sorted(both)}")
    unasked = sorted(answering - set(asked_))
    if unasked:
        raise ValueError(f"candidates from providers not asked: {unasked}")
    silent = sorted(answering & {*no_match_, *failed_})
    if silent:
        raise ValueError(
            f"candidates from providers listed as no match or failed: {silent}"
        )
    # Keep pool order, whatever order no_match and failed were given in.
    return (
        asked_,
        tuple(p for p in asked_ if p in no_match_),
        tuple(p for p in asked_ if p in failed_),
    )


class CandidateCollection:
    """An ordered collection of :class:`Candidate` objects: the answers of
    several providers to one query. Iterating yields candidates. The base of
    :class:`~errorgeopy.Geocode` and :class:`~errorgeopy.ReverseGeocode`.

    Args:
        candidates: the candidates, a single one, or None for none.
        query: what was asked (see :attr:`query`).
        asked: the names of the providers the query was sent to, in pool
            order, or None (the default) when unknown.
        no_match: those of ``asked`` that answered with nothing. When not
            given, the providers asked with no candidate here that are not
            in ``failed``.
        failed: those of ``asked`` that raised an error and were skipped.

    :class:`~errorgeopy.GeocoderPool` fills in ``asked``, ``no_match`` and
    ``failed``; see :attr:`asked` for how views treat them.

    Two collections of the same type are equal when they hold equal
    candidates in the same order. The query and the record of which
    providers were asked, found no match or failed are not compared, so
    equal collections can differ in :attr:`query` and
    :attr:`response_rate`; compare those too when they matter.
    """

    def __init__(
        self,
        candidates: CandidatesLike = None,
        query: Any = None,
        *,
        asked: Iterable[str] | None = None,
        no_match: Iterable[str] | None = None,
        failed: Iterable[str] | None = None,
    ) -> None:
        self._candidates: list[Candidate] = coerce_candidates(candidates)
        self._query = query
        self._asked, self._no_match, self._failed = _responses(
            self._candidates, asked, no_match, failed
        )
        self._cache: dict[str, Any] = {}

    def __str__(self) -> str:
        return "\n".join(self.addresses)

    def __repr__(self) -> str:
        query = "" if self._query is None else f", query={self._query!r}"
        responses = (
            ""
            if self._asked is None
            else f", asked={list(self._asked)!r}, no_match={list(self._no_match)!r}"
            f", failed={list(self._failed)!r}"
        )
        return f"{type(self).__name__}({self._candidates!r}{query}{responses})"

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
        same query, with the same record of which providers were asked,
        found no match and failed."""
        if self._asked is None:
            return type(self)(candidates, query=self._query)
        return type(self)(
            candidates,
            query=self._query,
            asked=self._asked,
            no_match=self._no_match,
            failed=self._failed,
        )

    # ------------------------------------------------------------------ #
    # Members
    # ------------------------------------------------------------------ #

    @property
    def candidates(self) -> list[Candidate]:
        """The candidates, in the order the providers are configured and, for
        a provider returning several results, in the provider's own order.
        A copy: changing it does not change the collection."""
        return list(self._candidates)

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
        order. For a cluster, these are the providers that agree. This
        follows the view: after ``at_least(Precision.STREET)`` it lists
        only the providers with a candidate that passed, whereas
        :attr:`answered` lists every provider that answered the query."""
        return list(dict.fromkeys(c.provider for c in self._candidates))

    # Which providers were asked, and how each responded. These are facts
    # about the query as it was sent, so every view carries them unchanged.

    @property
    def asked(self) -> list[str] | None:
        """The providers the query was sent to, in pool order, as set by
        :class:`~errorgeopy.GeocoderPool`; None when unknown (a collection
        built by hand without ``asked``).

        Like :attr:`answered`, :attr:`no_match`, :attr:`failed` and
        :attr:`response_rate`, this describes the query as sent, not the
        candidates held: views (:meth:`by_provider`, :meth:`first_choices`,
        :meth:`at_least`, :meth:`confident`, a cluster's members, and the
        rest) keep it unchanged. A provider whose answers were all filtered
        out of a view is still among :attr:`answered`, not :attr:`no_match`;
        compare :attr:`providers`, which follows the view, with
        :attr:`asked` to see how many providers a view still represents."""
        return None if self._asked is None else list(self._asked)

    @property
    def answered(self) -> list[str] | None:
        """The providers asked that returned at least one candidate, in pool
        order; None when :attr:`asked` is unknown. The same for every view
        (see :attr:`asked`)."""
        if self._asked is None:
            return None
        silent = {*self._no_match, *self._failed}
        return [p for p in self._asked if p not in silent]

    @property
    def no_match(self) -> list[str] | None:
        """The providers asked that answered with nothing: no match, a
        cached no match, or a method the service does not implement. None
        when :attr:`asked` is unknown. The same for every view (see
        :attr:`asked`)."""
        return None if self._asked is None else list(self._no_match)

    @property
    def failed(self) -> list[str] | None:
        """The providers asked that raised a service error (timeout, quota,
        unavailable, authentication) and were skipped, as
        :class:`~errorgeopy.GeocoderPool` does unless ``skip_errors`` is
        False. None when :attr:`asked` is unknown. The same for every view
        (see :attr:`asked`)."""
        return None if self._asked is None else list(self._failed)

    @property
    def response_rate(self) -> float | None:
        """The share of the providers asked that returned at least one
        candidate, from 0 to 1: ``len(answered) / len(asked)``. None when
        :attr:`asked` is unknown or empty. A perfect :meth:`agreement` with a
        response rate of 0.2 is one provider agreeing with itself. The same
        for every view (see :attr:`asked`)."""
        if not self._asked:
            return None
        answered = self.answered
        assert answered is not None
        return len(answered) / len(self._asked)

    def by_provider(self: C, provider: str) -> C:
        """The candidates produced by one provider, as a collection of the
        same type (empty if the provider produced none)."""
        return self._new(c for c in self._candidates if c.provider == provider)

    def first_choices(self: C, precision: Precision | None = None) -> C:
        """Each provider's best-ranked candidate in this collection, as a
        collection of the same type: one candidate per provider, which is
        the fair basis for measuring disagreement when some providers return
        several results.

        After a filter, this is each provider's best-ranked candidate that
        passed it, so filters compose: ``result.confident(0.9).first_choices()``
        is each provider's top confident answer, and a provider whose top
        answer is not confident is represented by its next one.

        Args:
            precision: if given, each provider's best-ranked candidate of
                exactly this precision, to compare like with like. For
                "Petone", Photon ranks the railway station (a point) above
                the suburb; ``first_choices(Precision.LOCALITY)`` takes the
                suburb. A provider with no candidate of that precision is
                left out. For a range, filter first:
                ``result.at_most(Precision.STREET).first_choices()``.
        """
        best: dict[str, Candidate] = {}
        for c in self._candidates:
            if precision is not None and c.precision is not precision:
                continue
            current = best.get(c.provider)
            if current is None or c.rank < current.rank:
                best[c.provider] = c
        chosen = {id(c) for c in best.values()}
        return self._new(c for c in self._candidates if id(c) in chosen)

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

    def exactly(self: C, precision: Precision) -> C:
        """The candidates located at exactly ``precision``, as a collection of
        the same type. ``result.exactly(p).first_choices()`` is
        ``result.first_choices(p)``."""
        return self._new(c for c in self._candidates if c.precision is precision)

    def at_most(self: C, precision: Precision) -> C:
        """The candidates located no more precisely than ``precision``, as a
        collection of the same type: the counterpart of :meth:`at_least`.
        Candidates of unknown precision are excluded. For example, the place
        names among the answers, without streets or addresses::

            result.at_most(Precision.LOCALITY).first_choices()
        """
        return self._new(
            c
            for c in self._candidates
            if c.precision is not Precision.UNKNOWN and c.precision <= precision
        )

    @property
    def confidences(self) -> list[float | None]:
        """The match confidence of each candidate, 0 to 1, or None where
        the provider reports none."""
        return [c.confidence for c in self._candidates]

    @property
    def subregions(self) -> list[str | None]:
        """The :attr:`~Candidate.subregion` of each candidate, as each
        provider names it, or None where it gave none. Not compared in
        :meth:`component_agreement`."""
        return [c.subregion for c in self._candidates]

    @property
    def subregion_codes(self) -> list[str | None]:
        """The :attr:`~Candidate.subregion_code` of each candidate."""
        return [c.subregion_code for c in self._candidates]

    @property
    def bboxes(self) -> list[BBox | None]:
        """The bounding box of each candidate as ``(west, south, east,
        north)``, or None where the provider sent none."""
        return [c.bbox for c in self._candidates]

    def confident(self: C, threshold: float = 0.5) -> C:
        """The candidates whose provider reports a match confidence of at
        least ``threshold``, as a collection of the same type. Candidates
        from providers that report no confidence are excluded, so combine
        with :meth:`by_provider` or :meth:`at_least` with that in mind.

            result.confident(0.9).first_choices()
        """
        if not 0 <= threshold <= 1:
            raise ValueError("threshold must be between 0 and 1")
        return self._new(
            c
            for c in self._candidates
            if c.confidence is not None and c.confidence >= threshold
        )

    # ------------------------------------------------------------------ #
    # GeoJSON
    # ------------------------------------------------------------------ #

    def features(self) -> list[dict[str, Any]]:
        """The candidates as GeoJSON Feature dictionaries, with ``provider``,
        ``rank``, ``address``, ``precision`` and ``confidence`` properties,
        plus ``query``
        (as a string) when the collection has one."""
        return [c.feature(**self._query_property()) for c in self._candidates]

    def _query_property(self) -> dict[str, str]:
        return {} if self._query is None else {"query": str(self._query)}

    def _columns(self, *extra: str) -> list[str]:
        """The property names of :meth:`features`, in order, plus ``extra``
        before ``query``: the columns of :meth:`to_geodataframe`."""
        return [*PROPERTY_COLUMNS, *extra, *self._query_property()]

    def _response_members(self) -> dict[str, list[str]]:
        """:attr:`asked`, :attr:`answered`, :attr:`no_match` and
        :attr:`failed` as GeoJSON foreign members, or nothing when
        :attr:`asked` is unknown."""
        if self._asked is None:
            return {}
        return {
            "asked": list(self._asked),
            "answered": self.answered or [],
            "no_match": list(self._no_match),
            "failed": list(self._failed),
        }

    @property
    def __geo_interface__(self) -> dict[str, Any]:
        """A GeoJSON FeatureCollection of the candidates. When :attr:`asked`
        is known, the collection also carries ``asked``, ``answered``,
        ``no_match`` and ``failed`` as top-level members (foreign members,
        in RFC 7946's terms)."""
        return {
            "type": "FeatureCollection",
            "features": self.features(),
            **self._response_members(),
        }

    def to_geojson(self, **kwargs: Any) -> str:
        """The candidates as a GeoJSON FeatureCollection string. Keyword
        arguments go to ``json.dumps`` (for example ``indent=2``)."""
        return json.dumps(self.__geo_interface__, **kwargs)

    def to_geodataframe(self) -> GeoDataFrame:
        """The candidates as a ``geopandas.GeoDataFrame`` in WGS84, one row
        per candidate in candidate order, with the columns of the GeoJSON
        properties (``provider``, ``rank``, ``address``, ``precision``,
        ``confidence`` and ``query`` when there is one) and the point as
        ``geometry``. Needs geopandas: ``pip install "errorgeopy[geopandas]"``.
        """
        return _geodataframe(self.features(), self._columns())

    def explore(
        self,
        *,
        tiles: str | None = _utils.DEFAULT_TILES,
        hull: bool = True,
        circle: bool = True,
        ellipse: bool = True,
        medoid_circle: bool = True,
        boxes: bool = True,
        m: folium.Map | None = None,
    ) -> folium.Map:
        """A ``folium.Map`` of the candidates coloured by provider, with the
        medoid ringed, and layers for the bounding circle, convex hull, 95%
        covariance ellipse, medoid circle and the providers' own boxes (the
        boxes start hidden; pass False to leave a layer out); for a reverse
        result, the point asked about and a line to each answer.
        For a notebook, or ``.save("map.html")`` and serve the file (the
        default tiles are refused to a page opened from disk; see
        :mod:`errorgeopy.explore`). Needs folium:
        ``pip install "errorgeopy[map]"``. See
        :func:`errorgeopy.explore.explore` for the arguments; ``tiles`` is
        the basemap, OpenStreetMap in greyscale by default, None for none.
        """
        from errorgeopy import explore

        return explore.explore(
            self,
            tiles=tiles,
            hull=hull,
            circle=circle,
            ellipse=ellipse,
            medoid_circle=medoid_circle,
            boxes=boxes,
            m=m,
        )

    # ------------------------------------------------------------------ #
    # Projection
    # ------------------------------------------------------------------ #

    def _projection(self) -> tuple[CoordinateTransform, CoordinateTransform]:
        """``(forward, inverse)`` functions between WGS84 and a local
        azimuthal equidistant projection centred on the candidates.
        """
        if "projection" not in self._cache:
            lats = [p.latitude for p in self.points]
            crs = _utils.local_crs(self._centre_longitude(), sum(lats) / len(lats))
            self._cache["projection"] = _utils.projection_functions(crs)
        forward, inverse = self._cache["projection"]
        return forward, inverse

    def _centre_longitude(self) -> float:
        """The longitude the local projection is centred on: the circular
        mean of the candidates' longitudes. The collection must not be
        empty."""
        return _utils.mean_longitude([p.longitude for p in self.points])

    def _to_local(self, geom: _utils.Geometry) -> _utils.Geometry:
        return _utils.project(geom, self._projection()[0])

    def _to_wgs84(self, geom: BaseGeometry) -> BaseGeometry:
        """``geom`` turned back from the local projection into WGS84, and
        split at the 180° meridian if it crosses it (a ``Polygon`` becomes a
        ``MultiPolygon``, a ``LineString`` a ``MultiLineString``), so that
        every longitude is from -180 to 180 as GeoJSON requires. Shapes that
        do not cross are left as they are."""
        wgs84 = _utils.project(geom, self._projection()[1])
        return _utils.antimeridian_safe(wgs84, self._centre_longitude())

    def _shapely_points(self) -> list[Point]:
        """Candidate points as 3D ``shapely.geometry.Point`` objects in
        WGS84 (x=longitude, y=latitude, z=altitude).
        """
        return [c.geometry for c in self._candidates]

    def _projected_points(self) -> list[Point]:
        """Candidate points as 2D ``shapely.geometry.Point`` objects in the
        local projection, in metres.
        """
        if "projected" not in self._cache:
            self._cache["projected"] = [
                self._to_local(Point(p.longitude, p.latitude)) for p in self.points
            ]
        projected: list[Point] = self._cache["projected"]
        return projected

    def _projected_xy(self) -> NDArray[np.float64]:
        """Candidate points as an ``(n, 2)`` array in the local projection,
        in metres.
        """
        return _utils.xy_array(self._projected_points())

    # ------------------------------------------------------------------ #
    # Geometry
    # ------------------------------------------------------------------ #

    @property
    def multipoint(self) -> MultiPoint | None:
        """A ``shapely.geometry.MultiPoint`` of the candidates, in WGS84, or
        None if there are no candidates.
        """
        if not self._candidates:
            return None
        return MultiPoint(self._shapely_points())

    @property
    def centroid(self) -> Point | None:
        """A ``shapely.geometry.Point`` at the geometric centre of all
        candidates, computed in metres and returned in WGS84, or None if
        there are no candidates.
        """
        if not self._candidates:
            return None
        centroid = MultiPoint(self._projected_points()).centroid
        return cast(Point, self._to_wgs84(centroid))

    @property
    def medoid(self) -> Candidate | None:
        """The candidate with the least total distance to all of the others
        (the first such, on ties), or None if there are no candidates. Unlike
        :attr:`centroid` this is an actual answer from an actual provider,
        and unlike the answer nearest the centroid it sits among the answers
        rather than between groups of them: one stray answer midway between
        two groups is nearest their centroid, but far from most answers.
        """
        if not self._candidates:
            return None
        return self._candidates[self._medoid_index()]

    @property
    def central(self) -> Candidate | None:
        """The candidate nearest the :attr:`centroid` (the first such, on
        ties), or None if there are no candidates. Often the
        :attr:`medoid`; when the answers form groups it can be a stray answer
        between them, and that difference is itself a sign of a split."""
        if not self._candidates:
            return None
        projected = self._projected_points()
        index = _utils.index_of_nearest(projected, MultiPoint(projected).centroid)
        return self._candidates[index]

    def _medoid_index(self) -> int:
        """The index of the :attr:`medoid`; the collection must not be
        empty."""
        if "medoid" not in self._cache:
            self._cache["medoid"] = int(np.argmin(self._distances().sum(1)))
        index: int = self._cache["medoid"]
        return index

    def _distances(self) -> NDArray[np.float64]:
        """The ``(n, n)`` matrix of distances in metres between candidates,
        in the local projection."""
        if "distances" not in self._cache:
            xy = self._projected_xy()
            self._cache["distances"] = np.hypot(
                *(xy[:, None, :] - xy[None, :, :]).transpose(2, 0, 1)
            )
        distances: NDArray[np.float64] = self._cache["distances"]
        return distances

    @property
    def medoid_distances(self) -> list[float]:
        """The distance in metres from each candidate to the :attr:`medoid`,
        in candidate order (so the medoid's own entry is 0). Empty if there
        are no candidates.
        """
        if not self._candidates:
            return []
        projected = self._projected_points()
        centre = projected[self._medoid_index()]
        return [float(centre.distance(p)) for p in projected]

    def agreement(self, distance: float = 1000.0) -> float | None:
        """How much the candidates agree, as the share of them that lie
        within ``distance`` metres of the :attr:`medoid`: 1 when every answer
        is within that distance of the medoid, down to ``1 / n``
        when none of the others is. A dimensionless companion to
        :attr:`mbc_radius`. Needs at least two candidates, or else None.

        When some providers return several results, measure agreement among
        their first choices so that each provider counts once::

            result.first_choices().agreement(500)

        Args:
            distance: the radius in metres within which two answers are
                taken to agree. Defaults to 1000, as for :meth:`clusters`.
        """
        if len(self) < 2:
            return None
        if distance < 0:
            raise ValueError("distance must be non-negative")
        distances = self.medoid_distances
        return sum(d <= distance for d in distances) / len(distances)

    @property
    def mbc(self) -> Polygon | MultiPolygon | None:
        """The minimum bounding circle of the candidates as a
        ``shapely.geometry.Polygon`` in WGS84 (a ``MultiPolygon`` if it
        crosses the 180° meridian, split there). Needs at least two
        candidates, or else this property is None. If all candidates
        coincide the result is an empty polygon (see :attr:`mbc_radius`,
        which is then 0).
        """
        if len(self) < 2:
            return None
        circle = shapely.minimum_bounding_circle(MultiPoint(self._projected_points()))
        return cast("Polygon | MultiPolygon", self._to_wgs84(Polygon(circle)))

    @property
    def mbc_radius(self) -> float | None:
        """The radius in metres of the minimum bounding circle of the
        candidates: a single-number summary of how far apart the geocoders'
        answers are. Needs at least two candidates, or else None.
        """
        if len(self) < 2:
            return None
        return float(
            shapely.minimum_bounding_radius(MultiPoint(self._projected_points()))
        )

    def concave_hull(
        self, ratio: float = 0.3, allow_holes: bool = False
    ) -> BaseGeometry | None:
        """A concave hull of the candidates as a ``shapely.geometry.Polygon``
        in WGS84, computed with ``shapely.concave_hull`` in the local
        projection. Needs at least four candidates, or else returns None. If
        the candidates are collinear the result degenerates to a
        ``LineString``. Split at the 180° meridian if it crosses it.

        Args:
            ratio: between 0 and 1. Higher values are closer to the convex
                hull; 1 is the convex hull. Defaults to 0.3.
            allow_holes: whether the hull may contain holes.
        """
        if len(self) < 4:
            return None
        hull = shapely.concave_hull(
            MultiPoint(self._projected_points()), ratio=ratio, allow_holes=allow_holes
        )
        return self._to_wgs84(hull)

    @property
    def convex_hull(self) -> BaseGeometry | None:
        """A convex hull of the candidates as a ``shapely.geometry.Polygon``
        in WGS84. Needs at least three candidates, or else this property is
        None. If the candidates are collinear the result degenerates to a
        ``LineString``, and if they coincide, to a ``Point``. Split at the
        180° meridian if it crosses it.
        """
        if len(self) < 3:
            return None
        return self._to_wgs84(MultiPoint(self._projected_points()).convex_hull)

    def ellipse(self, p: float = 0.95) -> BaseGeometry | None:
        """The covariance (standard deviational) ellipse of the candidates
        as a ``shapely.geometry.Polygon`` in WGS84: centred on the
        :attr:`centroid`, stretched along the direction in which the
        answers spread most, and sized to hold share ``p`` of a bivariate
        normal with the answers' covariance. Unlike a hull or the bounding
        circle it shows which way the answers disagree, for example along a
        street. See :meth:`ellipse_axes` for its size and bearing as
        numbers.

        With the handful of answers a pool returns this describes their
        spread rather than giving a calibrated interval, and like the
        centroid it is pulled by outliers; filter first (``first_choices``,
        ``confident``, a cluster's members) to describe a subset. Needs at
        least three candidates, or else returns None. Degenerates to a
        ``LineString`` if the candidates are collinear, and to an empty
        polygon if they coincide. Split at the 180° meridian if it crosses
        it.

        Args:
            p: between 0 and 1, exclusive. Defaults to 0.95.
        """
        if len(self) < 3:
            _geometry.ellipse_scale(p)  # validate p regardless
            return None
        return self._to_wgs84(_geometry.ellipse_geometry(self._projected_xy(), p))

    def ellipse_axes(self, p: float = 0.95) -> Ellipse | None:
        """The size and orientation of :meth:`ellipse`: an
        :class:`~errorgeopy.Ellipse` of ``semi_major`` and ``semi_minor``
        axes in metres and the ``bearing`` of the major axis in degrees
        clockwise from north (0 to 180). A ``semi_minor`` much smaller than
        ``semi_major`` means the answers lie along a line. Needs at least
        three candidates, or else None.

        Args:
            p: between 0 and 1, exclusive. Defaults to 0.95.
        """
        if len(self) < 3:
            _geometry.ellipse_scale(p)
            return None
        return _geometry.covariance_ellipse(self._projected_xy(), p)

    def medoid_radius(self, share: float = 0.75) -> float | None:
        """The radius in metres of the smallest circle about the
        :attr:`medoid` that takes in share ``share`` of the candidates (the
        medoid itself included): with the default, three answers in four.
        Unlike :attr:`mbc_radius`, which the two furthest-apart answers
        decide, the answers left outside cannot move it, so one wild answer
        does not; ``share=1`` gives the furthest answer from the medoid.
        Needs at least two candidates, or else None.

        Args:
            share: greater than 0 and at most 1. Defaults to 0.75.
        """
        if len(self) < 2:
            _geometry.share_radius([0.0], share)  # validate share regardless
            return None
        return _geometry.share_radius(self.medoid_distances, share)

    def medoid_circle(self, share: float = 0.75) -> Polygon | MultiPolygon | None:
        """The circle of :meth:`medoid_radius` about the :attr:`medoid`, as
        a ``shapely.geometry.Polygon`` in WGS84 (a ``MultiPolygon`` if it
        crosses the 180° meridian, split there). An empty polygon when the
        radius is 0. Needs at least two candidates, or else None.

        Args:
            share: greater than 0 and at most 1. Defaults to 0.75.
        """
        radius = self.medoid_radius(share)
        if radius is None:
            return None
        if radius == 0:
            return Polygon()
        projected = self._projected_points()
        centre = projected[self._medoid_index()]
        circle: Polygon = centre.buffer(radius, quad_segs=32)
        return cast("Polygon | MultiPolygon", self._to_wgs84(circle))

    def bbox_coverage(self, at_least: int = 1) -> BaseGeometry | None:
        """The area covered by at least ``at_least`` of the candidates'
        :attr:`~Candidate.bbox` boxes, in WGS84: where that many providers
        place the answer, each by its own reckoning of its extent. With
        ``at_least=1`` it is :attr:`bbox_union`, and with as many as there
        are boxes, :attr:`bbox_intersection`. Candidates without a box take
        no part, so ``at_least`` counts boxes, not candidates. An empty
        polygon if no point is covered that many times, and None if no
        candidate has a box.

        Boxes are combined in longitude and latitude, in which they are
        rectangles; see :mod:`errorgeopy.bbox` for which providers' boxes
        are the place's own extent and which a map view about it.

        Args:
            at_least: how many boxes must cover a point, at least 1.
        """
        if isinstance(at_least, bool) or not isinstance(at_least, int) or at_least < 1:
            raise ValueError("at_least must be a positive integer")
        boxes = [box(*b) for b in self.bboxes if b is not None]
        if not boxes:
            return None
        if at_least == 1:
            return shapely.union_all(boxes)
        if at_least > len(boxes):
            return Polygon()
        faces = shapely.get_parts(
            shapely.polygonize(
                shapely.get_parts(shapely.union_all([b.boundary for b in boxes]))
            )
        )
        kept = [
            face
            for face in faces
            if sum(b.contains(face.representative_point()) for b in boxes) >= at_least
        ]
        return shapely.union_all(kept) if kept else Polygon()

    # ------------------------------------------------------------------ #
    # Disagreement relative to what the providers claim
    # ------------------------------------------------------------------ #

    def claimed_radii(
        self, typical: Mapping[Precision, float] | None = TYPICAL_RADII
    ) -> list[float | None]:
        """How vague each provider says its answer is, as a radius in metres:
        the larger of half the diagonal of the candidate's
        :attr:`~Candidate.bbox` and ``typical[candidate.precision]``, or
        whichever of the two there is. None where neither is available.

        The typical radius is a floor because a box can be far smaller than
        the place matched: OpenStreetMap maps a street as many short
        segments, so Nominatim and Photon match one segment of a long
        street, with a box tens of metres across, although any point on the
        street would answer the query as well.

        Args:
            typical: a radius in metres for each :class:`Precision`.
                Defaults to :data:`~errorgeopy.TYPICAL_RADII`, a rule of
                thumb; None uses boxes only.
        """
        radii: list[float | None] = []
        for c in self._candidates:
            floor = None
            if typical is not None and c.precision in typical:
                floor = float(typical[c.precision])
            if c.bbox is not None:
                west, south, east, north = c.bbox
                sw = self._to_local(Point(west, south))
                ne = self._to_local(Point(east, north))
                box = float(sw.distance(ne)) / 2
                radii.append(box if floor is None else max(box, floor))
            else:
                radii.append(floor)
        return radii

    def displacement_ratios(
        self, typical: Mapping[Precision, float] | None = TYPICAL_RADII
    ) -> NDArray[np.float64]:
        """An ``(n, n)`` matrix of the distance between each pair of
        candidates divided by the sum of their :meth:`claimed_radii`: below
        1, the two answers are within their providers' stated vagueness of
        each other (their circles overlap) and need not disagree at all;
        well above 1, they contradict each other. Two answers 2 km apart
        score 0.4 as suburb matches and 100 as rooftops. Unitless. NaN where
        either radius is unknown; 0 on the diagonal; infinite for two
        distinct answers that both claim a radius of 0.

        Args:
            typical: as for :meth:`claimed_radii`.
        """
        n = len(self._candidates)
        if n == 0:
            return np.zeros((0, 0))
        distances = self._distances()
        radii = np.array(
            [np.nan if r is None else r for r in self.claimed_radii(typical)]
        )
        sums = radii[:, None] + radii[None, :]
        with np.errstate(divide="ignore", invalid="ignore"):
            ratios = np.where(
                sums > 0, distances / sums, np.where(distances > 0, np.inf, 0.0)
            )
        ratios[np.isnan(sums)] = np.nan
        np.fill_diagonal(ratios, 0.0)
        return np.asarray(ratios, dtype=np.float64)

    def contradiction(
        self, typical: Mapping[Precision, float] | None = TYPICAL_RADII
    ) -> float | None:
        """The share of pairs of candidates that contradict each other: whose
        :meth:`displacement_ratios` exceed 1, so that they are further apart
        than both providers' stated vagueness allows. 0 when every answer is
        compatible with every other, 1 when none is. Unitless, and needs no
        distance to be chosen. Pairs with an unknown radius take no part.
        None with fewer than two candidates or no pair to compare.

        When some providers return several results, ask of their first
        choices so that each provider counts once::

            result.first_choices().contradiction()

        Args:
            typical: as for :meth:`claimed_radii`.
        """
        return _share_contradicting(self.displacement_ratios(typical))

    @property
    def bbox_union(self) -> BaseGeometry | None:
        """Everywhere any provider's box takes in, in WGS84: the extent of
        all the providers' answers, each counted with its own vagueness.
        None if no candidate has a box. See :meth:`bbox_coverage`.
        """
        return self.bbox_coverage(1)

    @property
    def bbox_intersection(self) -> BaseGeometry | None:
        """The area every candidate's box takes in, in WGS84: where all the
        providers that sent a box agree the answer could be. An empty
        polygon if two boxes do not overlap, and None if no candidate has a
        box. See :meth:`bbox_coverage`.
        """
        count = sum(b is not None for b in self.bboxes)
        return None if count == 0 else self.bbox_coverage(count)

    # ------------------------------------------------------------------ #
    # Leaving each provider out
    # ------------------------------------------------------------------ #

    def _without_each_provider(self) -> dict[str, NDArray[np.bool_]]:
        """For each provider, a mask of the candidates left without it."""
        return {
            provider: np.array(
                [c.provider != provider for c in self._candidates], dtype=bool
            )
            for provider in self.providers
        }

    def _mbc_shrinks(self) -> dict[str, float | None]:
        """For each provider, how much :attr:`mbc_radius` shrinks without
        it, in metres; None with fewer than two candidates either way."""
        if "mbc_shrinks" not in self._cache:
            full = self.mbc_radius
            points = self._projected_points()
            shrinks: dict[str, float | None] = {}
            for provider, keep in self._without_each_provider().items():
                rest = [p for p, k in zip(points, keep, strict=True) if k]
                if full is None or len(rest) < 2:
                    shrinks[provider] = None
                else:
                    radius = shapely.minimum_bounding_radius(MultiPoint(rest))
                    shrinks[provider] = max(0.0, full - float(radius))
            self._cache["mbc_shrinks"] = shrinks
        result: dict[str, float | None] = self._cache["mbc_shrinks"]
        return result

    def dissent(
        self,
        distance: float = 1000.0,
        typical: Mapping[Precision, float] | None = TYPICAL_RADII,
    ) -> dict[str, Dissent]:
        """How much each provider is at odds with the others: for each
        provider, how :attr:`mbc_radius`, :meth:`agreement` and
        :meth:`contradiction` change when all of its candidates are left
        out, as a :class:`Dissent`. Keyed by provider and ordered by how
        much leaving the provider out shrinks the bounding circle, most
        dissenting first (providers in collection order on ties, and those
        whose shrink is undefined last). Empty if there are no candidates.

        Where :attr:`medoid_distances` say how far each answer is from the
        representative one, dissent says how much each provider shapes the
        measures of the whole set. One stray answer shrinks the bounding
        circle by kilometres when left out; when the answers split into two
        groups, the minority's answers are all far from the medoid, but
        leaving out any one provider changes little, since the rest of its
        group still holds the circle open.

        Measure the dissent among first choices, so that each provider
        counts once and a provider's own scattered results do not count as
        dissent from the others::

            result.first_choices().dissent()

        Every change is computed in this collection's projection. With two
        providers, leaving either out leaves one provider's answers, so
        their dissent is about that provider's own spread (None if it gave
        one answer).

        Args:
            distance: as for :meth:`agreement`.
            typical: as for :meth:`claimed_radii`.
        """
        if distance < 0:
            raise ValueError("distance must be non-negative")
        if not self._candidates:
            return {}
        distances = self._distances()
        ratios = self.displacement_ratios(typical)
        agreement = _agreement_of(distances, distance)
        contradiction = _share_contradicting(ratios)
        shrinks = self._mbc_shrinks()
        dissents = []
        for provider, keep in self._without_each_provider().items():
            rest = np.ix_(keep, keep)
            dissents.append(
                Dissent(
                    provider=provider,
                    removed=int((~keep).sum()),
                    mbc_shrink=shrinks[provider],
                    agreement_gain=_difference(
                        _agreement_of(distances[rest], distance), agreement
                    ),
                    contradiction_drop=_difference(
                        contradiction, _share_contradicting(ratios[rest])
                    ),
                )
            )
        dissents.sort(key=lambda d: (d.mbc_shrink is None, -(d.mbc_shrink or 0.0)))
        return {d.provider: d for d in dissents}

    def odd_one_out(self, distance: float = 1000.0) -> str | None:
        """The provider whose answers, left out, shrink :attr:`mbc_radius`
        the most: the one the others agree without. It must stand out:
        leaving it out must shrink the circle by more than ``distance / 2``
        metres more than leaving out any other provider does (and by at
        least a metre more, so that rounding in the projection cannot break
        a tie). An answer ``distance`` metres beyond a tight group of the
        others widens the circle by about half that, so this is about the
        scale at which :meth:`agreement` with the same ``distance`` counts
        it out.

        None with fewer than three providers, and when no provider stands
        out: when the answers agree, when they form groups (leaving out one
        member leaves the rest of its group to hold the circle open), or
        when two providers dissent about equally, such as answers at both
        ends of a line or two strays in opposite directions.

        As with :meth:`dissent`, ask of first choices::

            result.first_choices().odd_one_out()

        Args:
            distance: as for :meth:`agreement`.
        """
        if distance < 0:
            raise ValueError("distance must be non-negative")
        if len(self.providers) < 3:
            return None
        ranked = sorted(
            ((s, p) for p, s in self._mbc_shrinks().items() if s is not None),
            key=lambda sp: -sp[0],
        )
        if not ranked:
            return None
        runner_up = ranked[1][0] if len(ranked) > 1 else 0.0
        if ranked[0][0] - runner_up <= max(distance / 2, 1.0):
            return None
        return ranked[0][1]

    # ------------------------------------------------------------------ #
    # Clustering
    # ------------------------------------------------------------------ #

    def clusters(
        self: C, method: ClusterMethod = "dbscan", **kwargs: Any
    ) -> GeocodeClusters[C]:
        """Clusters identified in the candidates, as a
        :class:`~errorgeopy.GeocodeClusters` object whose clusters' members
        are collections of this type. With no arguments: DBSCAN with a 1 km
        neighbourhood.

        Args:
            method: ``"dbscan"`` (default), ``"hierarchical"``, or a function
                taking an ``(n, 2)`` array of coordinates in metres and
                returning ``(n,)`` integer labels, ``-1`` for noise.
            **kwargs: passed to the clustering function. Distances are in
                metres. For ``"dbscan"``: ``epsilon`` (default 1000) and
                ``min_samples`` (default 1). For ``"hierarchical"``:
                ``linkage`` (default ``"complete"``) and either ``distance``
                or ``n_clusters``; with neither, the tree is cut at
                :meth:`natural_distance` (1 km with fewer than three
                candidates), whose noise floor ``min_distance`` may be
                given too.
        """
        from errorgeopy.geocode import GeocodeClusters

        return GeocodeClusters(self, method=method, **kwargs)

    # ------------------------------------------------------------------ #
    # Hierarchical structure: the tree behind "hierarchical" clustering,
    # read as numbers rather than cut at one distance
    # ------------------------------------------------------------------ #

    def linkage(self, method: LinkageMethod = "complete") -> NDArray[np.float64]:
        """The scipy linkage matrix of the candidates' points, computed in
        the local projection so that merge heights (the third column) are
        in metres; see :func:`scipy.cluster.hierarchy.linkage`. This is the
        tree that ``clusters("hierarchical")`` cuts, and what a dendrogram
        would draw. Needs at least two candidates.

        ``"complete"`` linkage (the default) merges two groups at the
        distance between their furthest members, so the height of a group
        is its diameter: the distance within which all of its members
        agree. ``"single"`` merges at the nearest members and chains.
        """
        key = f"linkage:{method}"
        if key not in self._cache:
            self._cache[key] = _clustering.linkage_matrix(self._projected_xy(), method)
        Z: NDArray[np.float64] = self._cache[key]
        return Z

    def merge_distances(self, linkage: LinkageMethod = "complete") -> list[float]:
        """The distances, in metres and ascending, at which groups of
        candidates merged into one: one for each merge, so one fewer than
        the number of candidates, and empty with fewer than two. Each is a
        scale at which the disagreement has structure, and the complete
        set of distances at which ``clusters("hierarchical", distance=...)``
        changes its answer. Read directly: ``[3, 450, 4200]`` says two
        answers agree to 3 m, a third is within 450 m of both, and the last
        is 4.2 km from the rest.
        """
        if len(self._candidates) < 2:
            return []
        return [float(h) for h in _clustering.merge_heights(self.linkage(linkage))]

    def cluster_entropy(
        self,
        distance: float | None = None,
        linkage: LinkageMethod = "complete",
        min_distance: float | None = None,
    ) -> float | None:
        """How split the candidates are, from 0 when they all fall in one
        cluster to 1 when each is a cluster of its own: the Shannon entropy
        of the cluster sizes of ``clusters("hierarchical")``, divided by its
        largest possible value, ``log n``. Unitless; with the default cut at
        :meth:`natural_distance` it needs no distance to be chosen either.
        Seven answers split four and three score 0.35; split four, one, one,
        one, 0.59.

        Needs at least two candidates, and with no ``distance`` at least
        three (for a natural distance), or else None. Answers within the
        noise floor of :meth:`natural_distance` of each other count as one
        cluster: three rooftop answers a metre apart score 0, not 0.58.

        Args:
            distance: the cut distance in metres, or None (default) for the
                natural distance.
            linkage: as for :meth:`linkage`.
            min_distance: the noise floor for the natural distance, as for
                :meth:`natural_distance`; ignored with ``distance``.
        """
        n = len(self._candidates)
        if n < 2:
            return None
        cut = (
            self.natural_distance(linkage, min_distance)
            if distance is None
            else distance
        )
        if cut is None:
            return None
        labels = _clustering.hierarchical_labels(
            self._projected_xy(), method=linkage, distance=cut
        )
        counts = np.unique(labels, return_counts=True)[1]
        p = counts / n
        return float(-(p * np.log(p)).sum() / np.log(n)) + 0.0

    def natural_distance(
        self, linkage: LinkageMethod = "complete", min_distance: float | None = None
    ) -> float | None:
        """A distance, in metres, at which to cut the tree: the middle of
        the largest gap between consecutive :meth:`merge_distances`, where
        the structure of the disagreement changes most. Any distance within
        that gap gives the same clusters. A heuristic, and one that tends to
        favour few clusters under complete linkage, since merge heights grow
        with group diameters; look at the merge distances themselves before
        trusting it. None with fewer than three candidates.

        Differences smaller than the providers claim to resolve are not
        structure. Merges at or below ``min_distance`` are treated as noise:
        if every merge is, the answer is ``min_distance`` (cut there, all
        the candidates are one cluster); otherwise the largest gap is sought
        from ``min_distance`` up. Without it, a tree always has a largest
        gap, so even answers a metre apart would be split.

        Args:
            linkage: as for :meth:`linkage`.
            min_distance: the noise floor in metres. None (default) takes
                twice the smallest of the candidates' :meth:`claimed_radii`:
                two answers each within that radius of the truth can be that
                far apart and both be right (20 m when the most precise
                answer is a rooftop, 1 km when it is a street). 0 when no
                candidate claims a radius. Pass 0 to count every merge.
        """
        if len(self._candidates) < 3:
            return None
        floor = self.noise_floor() if min_distance is None else min_distance
        if floor < 0:
            raise ValueError("min_distance must be non-negative")
        return _clustering.natural_cut(self.linkage(linkage), floor)

    def noise_floor(self) -> float:
        """The default ``min_distance`` of :meth:`natural_distance`, in
        metres: twice the smallest of the :meth:`claimed_radii`, or 0 when
        no candidate claims one."""
        radii = [r for r in self.claimed_radii() if r is not None]
        return 2 * min(radii) if radii else 0.0

    def join_distances(
        self, linkage: LinkageMethod = "complete"
    ) -> dict[tuple[str, str], float]:
        """The distance, in metres, at which each pair of providers first
        shares a cluster: for two providers, the lowest merge height joining
        any answer of one with any answer of the other (their cophenetic
        distance). Keyed by the pair of provider names, in the order the
        providers first appear; empty with fewer than two providers.

        This is the dendrogram as numbers: ``{("Nominatim", "Photon"): 3,
        ("ArcGIS", "Nominatim"): 820}`` says the first two agree to 3 m
        and ArcGIS joins them at 820 m. On :meth:`first_choices` it is one
        number per pair of providers.
        """
        providers = self.providers
        if len(providers) < 2 or len(self._candidates) < 2:
            return {}
        order = {name: i for i, name in enumerate(providers)}
        names = [c.provider for c in self._candidates]
        matrix = _clustering.cophenetic_matrix(self.linkage(linkage), len(names))
        joins: dict[tuple[str, str], float] = {}
        for i, a in enumerate(names):
            for j in range(i + 1, len(names)):
                b = names[j]
                if a == b:
                    continue
                pair = (a, b) if order[a] < order[b] else (b, a)
                height = float(matrix[i, j])
                if pair not in joins or height < joins[pair]:
                    joins[pair] = height
        return dict(
            sorted(joins.items(), key=lambda kv: (order[kv[0][0]], order[kv[0][1]]))
        )

    # ------------------------------------------------------------------ #
    # Address components
    # ------------------------------------------------------------------ #

    @property
    def components(self) -> dict[str, list[str | None]]:
        """Each address component across the candidates: a dictionary keyed
        by :data:`~errorgeopy.COMPONENTS`, each value a list in candidate
        order with None where a provider gave nothing."""
        return {
            key: [c.components[key] for c in self._candidates] for key in COMPONENTS
        }

    def component_agreement(self) -> dict[str, float | None]:
        """How much the candidates agree on each part of the address: for
        each component, the share of candidates whose value matches the most
        common one (compared as normalised tokens, so ``2A`` and ``2a``
        agree), counting a missing value as disagreement. The ``country``
        and ``region`` of a candidate that has an ISO code (``country_code``,
        ``region_code``) are compared by code, so "Deutschland" and
        "Germany" agree; one without a code joins the code of the candidates
        that use the same name, if they all have one code. None for a
        component no candidate reports, and for everything when there are
        fewer than two candidates.

            >>> result.component_agreement()  # doctest: +SKIP
            {'house_number': 1.0, 'street': 1.0, 'locality': 0.67, ...}
        """
        n = len(self._candidates)
        result: dict[str, float | None] = dict.fromkeys(COMPARED_COMPONENTS)
        if n < 2:
            return result
        for key in COMPARED_COMPONENTS:
            counts: dict[tuple[str, str], int] = {}
            for value in _comparables(self._candidates, key):
                if value is not None:
                    counts[value] = counts.get(value, 0) + 1
            if counts:
                result[key] = max(counts.values()) / n
        return result

    @property
    def agreed_components(self) -> dict[str, str]:
        """The parts of the address that every candidate reports with the
        same value (compared as normalised tokens), with the value as the
        first candidate wrote it: what the providers agree the place is.
        Unlike a comparison of whole address strings, a shared word in
        different parts (every answer on some "Road") never counts. Country
        and region are compared by ISO code where a candidate has one, as
        in :meth:`component_agreement`. Empty
        if there are fewer than two candidates.

            >>> result.agreed_components  # doctest: +SKIP
            {'city': 'Lower Hutt', 'region': 'Wellington', 'postcode': '5010'}
        """
        if len(self._candidates) < 2:
            return {}
        agreed: dict[str, str] = {}
        for key in COMPARED_COMPONENTS:
            first = self._candidates[0].components[key]
            if first is None:
                continue
            values = set(_comparables(self._candidates, key))
            if len(values) == 1:
                agreed[key] = first
        return agreed


_CODED = {"country": "country_code", "region": "region_code"}
"""Components compared by their ISO code where a candidate has one."""


def _comparables(
    candidates: Sequence[Candidate], key: str
) -> list[tuple[str, str] | None]:
    """The value of component ``key`` for each candidate, as compared across
    them: normalised tokens of the name, or for a country or region the ISO
    code where the candidate has one. A candidate with a name but no code
    takes the code of the candidates that use the same name, if they all
    have one code, so that a code missing from one provider (or unresolved
    without pycountry) does not count as disagreement. None if missing."""

    def name(c: Candidate) -> str | None:
        value = c.components.get(key)
        return None if value is None else " ".join(_utils.tokens(value))

    code_key = _CODED.get(key)
    codes_by_name: dict[str, set[str]] = {}
    if code_key is not None:
        for c in candidates:
            code, n = c.components.get(code_key), name(c)
            if code is not None and n is not None:
                codes_by_name.setdefault(n, set()).add(code)
    result: list[tuple[str, str] | None] = []
    for c in candidates:
        code = None if code_key is None else c.components.get(code_key)
        n = name(c)
        if code is None and n is not None and len(codes_by_name.get(n, ())) == 1:
            code = next(iter(codes_by_name[n]))
        if code is not None:
            result.append(("code", code))
        elif n is not None:
            result.append(("name", n))
        else:
            result.append(None)
    return result


def _agreement_of(distances: NDArray[np.float64], distance: float) -> float | None:
    """:meth:`CandidateCollection.agreement` from a matrix of distances:
    the share of candidates within ``distance`` of the medoid (the first
    with least total distance). None with fewer than two candidates."""
    if len(distances) < 2:
        return None
    medoid = int(np.argmin(distances.sum(1)))
    return float(np.mean(distances[medoid] <= distance))


def _share_contradicting(ratios: NDArray[np.float64]) -> float | None:
    """:meth:`CandidateCollection.contradiction` from a matrix of
    displacement ratios. None if no pair has a ratio."""
    pairs = ratios[np.triu_indices(len(ratios), k=1)]
    pairs = pairs[~np.isnan(pairs)]
    if len(pairs) == 0:
        return None
    return float(np.mean(pairs > 1))


def _difference(a: float | None, b: float | None) -> float | None:
    """``a - b``, or None if either is None."""
    return None if a is None or b is None else a - b
