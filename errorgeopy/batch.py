"""How each provider fares across a batch of results: how often it answers,
how far its first choice typically lies from the others', how often it is
the odd one out, how precisely it claims to have matched and how sure it
says it is. The numbers behind "which provider should I trust for these
addresses?", and nothing more: errorgeopy measures providers, it does not
correct them.

::

    results = list(pool.geocode_many(addresses))
    report = batch_report(results)
    report.providers["Photon"].median_distance  # metres from the medoid
    report.providers["Photon"].odd_one_out_rate  # share of comparable queries
    report.median_distance("Photon", "ArcGIS")  # between their first choices

Each provider counts once per query: everything about answers is measured
on each result's :meth:`~errorgeopy.CandidateCollection.first_choices`.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import numpy as np

from errorgeopy.candidate import CandidateCollection
from errorgeopy.precision import Precision
from errorgeopy.reverse import ReverseGeocode

COMPARABLE = 3
"""The fewest providers' first choices a result needs before a provider's
distance from their medoid, and whether it is the odd one out, are
counted. With two, the medoid is whichever came first, so one provider
would always be 0 m away and the other the whole distance; and
:meth:`~errorgeopy.CandidateCollection.odd_one_out` needs three."""


@dataclass(frozen=True)
class ProviderReport:
    """One provider across a batch of results, as returned by
    :func:`batch_report`.

    Attributes:
        provider: the provider's name.
        results: the results in which it was asked or has a candidate.
        asked: the results whose :attr:`~errorgeopy.CandidateCollection.asked`
            names it. Results built by hand without ``asked`` add nothing
            here, nor to ``answered``, ``no_match`` and ``failed``.
        answered: of those, how many it answered with at least one candidate.
        no_match: ... answered with nothing.
        failed: ... failed (an error, and skipped).
        first_choices: the results in which it has a candidate: its first
            choice is what the rest of the report measures. Fewer than
            ``answered`` when a filter removed all of its answers.
        compared: the results in which its first choice stood among at
            least :data:`COMPARABLE` providers' first choices, so that its
            distance from their medoid and whether it is the odd one out
            were counted.
        median_distance: the median distance in metres from its first
            choice to the medoid of the first choices, over the ``compared``
            results; None if there are none. 0 when it is the medoid.
        p90_distance: ... the 90th percentile of the same.
        odd_one_out: the ``compared`` results of which it was
            :meth:`~errorgeopy.CandidateCollection.odd_one_out`.
        precisions: how many of its first choices claimed each
            :class:`~errorgeopy.Precision`, every level present, most
            precise first.
        confidence: the mean match confidence of its first choices that
            report one; None if none do.
        confidences: how many of its first choices report a confidence.
    """

    provider: str
    results: int
    asked: int
    answered: int
    no_match: int
    failed: int
    first_choices: int
    compared: int
    median_distance: float | None
    p90_distance: float | None
    odd_one_out: int
    precisions: Mapping[Precision, int]
    confidence: float | None
    confidences: int

    @property
    def answer_rate(self) -> float | None:
        """``answered / asked``, or None when it was never known to be asked."""
        return _rate(self.answered, self.asked)

    @property
    def no_match_rate(self) -> float | None:
        """``no_match / asked``, or None when it was never known to be asked."""
        return _rate(self.no_match, self.asked)

    @property
    def failure_rate(self) -> float | None:
        """``failed / asked``, or None when it was never known to be asked."""
        return _rate(self.failed, self.asked)

    @property
    def odd_one_out_rate(self) -> float | None:
        """``odd_one_out / compared``, or None when never compared."""
        return _rate(self.odd_one_out, self.compared)


@dataclass(frozen=True)
class ProviderPair:
    """How far apart two providers' first choices are across a batch, as
    returned by :func:`batch_report`.

    Attributes:
        first: one provider, the one seen first in the batch.
        second: the other.
        shared: the results in which both have a first choice.
        median_distance: the median distance in metres between their first
            choices over those results.
        p90_distance: ... the 90th percentile of the same.
    """

    first: str
    second: str
    shared: int
    median_distance: float
    p90_distance: float


@dataclass(frozen=True)
class BatchReport:
    """The providers across a batch of results, from :func:`batch_report`.

    Attributes:
        results: how many results the batch held.
        distance: the distance in metres given to
            :meth:`~errorgeopy.CandidateCollection.odd_one_out`.
        providers: a :class:`ProviderReport` per provider, in the order the
            providers were first seen (pool order, for a pool's results).
        pairs: a :class:`ProviderPair` per pair of providers that both had
            a first choice in at least one result, keyed by the pair in the
            order the providers were first seen.
    """

    results: int
    distance: float
    providers: Mapping[str, ProviderReport]
    pairs: Mapping[tuple[str, str], ProviderPair]

    def pair(self, a: str, b: str) -> ProviderPair | None:
        """The :class:`ProviderPair` for two providers, in either order, or
        None if they never both had a first choice."""
        return self.pairs.get((a, b)) or self.pairs.get((b, a))

    def median_distance(self, a: str, b: str) -> float | None:
        """The median distance in metres between two providers' first
        choices, in either order; 0 for a provider with itself; None if
        they never both had a first choice."""
        if a == b:
            return 0.0 if a in self.providers else None
        pair = self.pair(a, b)
        return None if pair is None else pair.median_distance


def batch_report(
    results: Iterable[CandidateCollection], distance: float = 1000.0
) -> BatchReport:
    """Summarises each provider across a batch of results, in one pass, so
    ``results`` may be a generator such as
    :meth:`~errorgeopy.GeocoderPool.geocode_many`.

    Each result is taken as given, so a view summarises what the view
    holds: ``batch_report(r.at_least(Precision.STREET) for r in results)``
    measures the providers' street-level answers. Each provider's answers
    are then narrowed to its first choice. Which providers were asked, and
    how they responded, are facts of each query that views keep (see
    :attr:`~errorgeopy.CandidateCollection.asked`). Results built by hand
    without ``asked`` contribute their candidates but no response counts.

    Args:
        results: forward or reverse results.
        distance: as for :meth:`~errorgeopy.CandidateCollection.odd_one_out`.
    """
    if distance < 0:
        raise ValueError("distance must be non-negative")
    tallies: dict[str, _Tally] = {}
    pair_distances: dict[tuple[str, str], list[float]] = {}
    count = 0

    def tally(provider: str) -> _Tally:
        if provider not in tallies:
            tallies[provider] = _Tally()
        return tallies[provider]

    for result in results:
        count += 1
        asked = result.asked or []
        no_match = set(result.no_match or [])
        failed = set(result.failed or [])
        for provider in asked:
            t = tally(provider)
            t.asked += 1
            if provider in no_match:
                t.no_match += 1
            elif provider in failed:
                t.failed += 1
            else:
                t.answered += 1
        first = result.first_choices()
        for c in first:
            t = tally(c.provider)
            t.first_choices += 1
            t.precisions[c.precision] = t.precisions.get(c.precision, 0) + 1
            if c.confidence is not None:
                t.confidences.append(c.confidence)
        for provider in {*asked, *first.providers}:
            tallies[provider].results += 1
        if len(first) >= 2:
            # One candidate per provider, so rows and columns are providers.
            matrix = first._distances()
            names = [c.provider for c in first]
            seen = list(tallies)
            for i, a in enumerate(names):
                for j in range(i + 1, len(names)):
                    b = names[j]
                    key = (a, b) if seen.index(a) < seen.index(b) else (b, a)
                    pair_distances.setdefault(key, []).append(float(matrix[i, j]))
        if len(first) >= COMPARABLE:
            odd = first.odd_one_out(distance)
            for c, metres in zip(first, first.medoid_distances, strict=True):
                t = tallies[c.provider]
                t.distances.append(metres)
                t.odd_one_out += c.provider == odd

    order = {name: i for i, name in enumerate(tallies)}
    pairs = {
        key: ProviderPair(
            key[0],
            key[1],
            len(values),
            _percentile(values, 50),
            _percentile(values, 90),
        )
        for key, values in sorted(
            pair_distances.items(), key=lambda kv: (order[kv[0][0]], order[kv[0][1]])
        )
    }
    return BatchReport(
        results=count,
        distance=distance,
        providers={name: t.report(name) for name, t in tallies.items()},
        pairs=pairs,
    )


class _Tally:
    """Running counts for one provider."""

    def __init__(self) -> None:
        self.results = 0
        self.asked = 0
        self.answered = 0
        self.no_match = 0
        self.failed = 0
        self.first_choices = 0
        self.distances: list[float] = []
        self.odd_one_out = 0
        self.precisions: dict[Precision, int] = {}
        self.confidences: list[float] = []

    def report(self, provider: str) -> ProviderReport:
        distances = self.distances
        return ProviderReport(
            provider=provider,
            results=self.results,
            asked=self.asked,
            answered=self.answered,
            no_match=self.no_match,
            failed=self.failed,
            first_choices=self.first_choices,
            compared=len(distances),
            median_distance=_percentile(distances, 50) if distances else None,
            p90_distance=_percentile(distances, 90) if distances else None,
            odd_one_out=self.odd_one_out,
            precisions={
                p: self.precisions.get(p, 0) for p in sorted(Precision, reverse=True)
            },
            confidence=(
                sum(self.confidences) / len(self.confidences)
                if self.confidences
                else None
            ),
            confidences=len(self.confidences),
        )


def _percentile(values: list[float], q: float) -> float:
    """The ``q``-th percentile of ``values``, interpolating linearly between
    the values either side, as numpy does by default."""
    return float(np.percentile(values, q))


def _rate(count: int, total: int) -> float | None:
    return count / total if total else None


# --------------------------------------------------------------------------- #
# Triage conditions
# --------------------------------------------------------------------------- #

METRICS: dict[str, str] = {
    "agreement": "share of candidates within --distance of the medoid, 0 to 1",
    "contradiction": "share of pairs further apart than their providers allow",
    "entropy": "cluster entropy at the natural cut, 0 all together to 1 all "
    "apart; answers closer than their claimed precision count as one cluster",
    "radius": "radius of the minimum bounding circle, metres",
    "response": "share of the providers asked that answered, 0 to 1",
    "providers": "how many providers have a candidate in the view",
    "similarity": "how alike the addresses are, 0 to 1 (reverse only)",
}
"""The measures a :class:`Condition` can test (and so ``--flag`` on the
command line), with a description of each."""

_CONDITION = re.compile(r"^\s*([A-Za-z_]+)\s*(<=|>=|<|>)\s*(\S+)\s*$")


@dataclass(frozen=True)
class Condition:
    """A triage condition: a metric (one of :data:`METRICS`), a comparison
    and a value, such as ``contradiction>0.3``. The command line's
    ``--flag`` takes these; :meth:`parse` reads one from text and
    :meth:`met` tests a result.

        >>> Condition.parse("agreement < 0.6")
        Condition(metric='agreement', operator='<', value=0.6)
    """

    metric: str
    operator: str
    value: float

    def __str__(self) -> str:
        return f"{self.metric}{self.operator}{self.value:g}"

    @classmethod
    def parse(cls, text: str) -> Condition:
        """Reads ``METRIC<VALUE`` or ``METRIC>VALUE`` (also ``<=``,
        ``>=``), case and spaces ignored. Raises ValueError, with a message
        saying what is wrong, for anything else, an unknown metric or a
        value that is not a finite number."""
        return _parse(text)

    def met(self, result: CandidateCollection, distance: float) -> bool:
        """Whether ``result`` meets the condition; never when the metric is
        undefined for it."""
        measured = _measure(result, self.metric, distance)
        if measured is None:
            return False
        if self.operator == "<":
            return measured < self.value
        if self.operator == "<=":
            return measured <= self.value
        if self.operator == ">":
            return measured > self.value
        return measured >= self.value


def _measure(result: CandidateCollection, metric: str, distance: float) -> float | None:
    if metric == "agreement":
        return result.agreement(distance)
    if metric == "contradiction":
        return result.contradiction()
    if metric == "entropy":
        return result.cluster_entropy()
    if metric == "radius":
        return result.mbc_radius
    if metric == "response":
        return result.response_rate
    if metric == "similarity":
        # Forward results have no address set to compare, so never flag.
        return result.similarity() if isinstance(result, ReverseGeocode) else None
    return float(len(result.providers))


def _parse(text: str) -> Condition:
    match = _CONDITION.match(text)
    metrics = ", ".join(METRICS)
    if match is None:
        hint = (
            "; quote the condition, as the shell reads < and > as redirection"
            if text.strip().lower() in METRICS
            else ""
        )
        raise ValueError(
            f"{text!r} is not METRIC<VALUE or METRIC>VALUE (also <=, >=), "
            f"such as 'contradiction>0.3'{hint}"
        )
    metric, operator, number = match.groups()
    metric = metric.lower()
    if metric not in METRICS:
        raise ValueError(f"{metric!r} is not a metric; choose from {metrics}")
    try:
        value = float(number)
    except ValueError:
        raise ValueError(f"{number!r} in {text!r} is not a number") from None
    if not math.isfinite(value):
        raise ValueError(f"{number!r} in {text!r} is not finite")
    return Condition(metric, operator, value)
