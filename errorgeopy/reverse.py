"""Contains the :class:`ReverseGeocode` class, the result of reverse geocoding
one point across many providers: a collection of
:class:`~errorgeopy.Candidate` objects whose addresses are the providers'
answers. It exposes methods that operate on this set of results, including:

- de-duplication
- extracting the results that best match a pre-expected outcome
- finding the words common to every candidate address
- a consensus address, and how similar the addresses are to it
- how far each provider's answer lies from the point that was asked about

All of the geometry of :class:`~errorgeopy.Geocode` (centroid, medoid,
bounding circle, hulls, clusters) is available too, through the shared base
class, over the points of the features the providers matched.

Fuzzy string matching is provided by rapidfuzz.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Callable

from geopy.point import Point as GeopyPoint
from rapidfuzz import fuzz, process
from rapidfuzz.utils import default_process
from shapely.geometry import Point

from errorgeopy import _utils
from errorgeopy.candidate import Candidate, CandidateCollection

Scorer = Callable[..., float]
Processor = Callable[[str], str]


def _echoes_input(candidate: Candidate) -> bool:
    """Whether the candidate's position is the input point sent back by the
    provider rather than a position of the feature it names.

    ArcGIS's ``reverseGeocode`` reports the coordinates it was asked about
    as ``InputX``/``InputY`` and the answer's as ``X``/``Y``. When the
    point falls on the matched address (seen for ``PointAddress`` matches
    at the default ``rooftop`` location type, for points on the building)
    the two are identical: the response holds no other position for the
    address. Asking with ``locationType=street`` moves the answer to the
    street-side access point, and ``featureTypes=PointAddress`` returns
    the rooftop point only for inputs off the building; geopy sends
    neither, and neither gives the address's own position for a point on
    it. Other providers send no input coordinates, so this is False for
    them.
    """
    raw = candidate.raw
    if not isinstance(raw, Mapping):
        return False
    x, y = _utils.finite_number(raw.get("X")), _utils.finite_number(raw.get("Y"))
    if x is None or y is None:
        return False
    return (x, y) == (
        _utils.finite_number(raw.get("InputX")),
        _utils.finite_number(raw.get("InputY")),
    )


class ReverseGeocode(CandidateCollection):
    """The result of reverse geocoding one point: a collection of
    :class:`~errorgeopy.Candidate` objects, one per answer per provider,
    whose address strings are considered as a related set. The raw responses
    can be obtained with:

        >>> [c.raw for c in result]  # doctest: +SKIP

    Notes:
        Depending on configuration, a provider may return more than one
        result for a given query. All results from all providers are
        available, in a *flat* (not nested) structure, with each candidate's
        ``rank`` giving its position in its provider's list. The collection
        may be empty if no provider could match an address.
    """

    def dedupe(
        self, threshold: float = 95, scorer: Scorer = fuzz.token_sort_ratio
    ) -> ReverseGeocode:
        """Produces a fuzzily de-duplicated version of the candidates.

        For each address, every other address that scores at least
        ``threshold`` (by ``scorer``, ``token_sort_ratio`` by default) is
        treated as a duplicate, and the longest member of each such group is
        kept. This method does not modify the collection.

        ``token_sort_ratio`` merges wordings that differ only in word order,
        case and punctuation. ``token_set_ratio`` would also merge an
        address into any longer one containing all its words ("2A Tory
        Street, Petone" into "2A Tory Street, Petone, Lower Hutt 5012"),
        hiding differences in how much detail providers give; pass it as
        ``scorer`` if that is what you want.

        Args:
            threshold: the score (0-100) at or above which two addresses are
                considered duplicates. Defaults to 95, which is deliberately
                strict: "250 Main Street" and "150 Main Street" have a small
                edit distance but may be physically far apart.
            scorer: a rapidfuzz scorer returning 0-100.

        Returns:
            A new :class:`ReverseGeocode` of the surviving candidates, in
            their original order.
        """
        keep = _utils.fuzzy_dedupe(self.addresses, threshold, scorer)
        return self._new(self._candidates[i] for i in keep)

    def common_tokens(self) -> list[str]:
        """The words that every candidate address contains. Addresses are
        compared token by token after lower-casing and dropping punctuation, so
        differences of formatting between providers (``355 High`` against
        ``355, High``) do not matter, but spelling does: abbreviations
        (``St`` against ``Street``) and diacritics (``Taitā`` against
        ``Taita``) are kept, since how providers write a place is part of
        what is being measured. Tokens come in the order of their
        first appearance in the first address, without repeats. Empty if
        there are no candidates or nothing in common.

        A shared word is not a shared place: "Cornwall Road" and "Queens
        Road" have ``road`` in common. Prefer :attr:`agreed_components`
        and :meth:`component_agreement`, which compare the parts of the
        address, whenever the providers supply components; this is the
        fallback for those that return only a string.
        """
        return _utils.common_tokens(self.addresses)

    # ------------------------------------------------------------------ #
    # Consensus
    # ------------------------------------------------------------------ #

    def _similarity_matrix(
        self, scorer: Scorer = fuzz.token_sort_ratio
    ) -> list[list[float]]:
        """Pairwise similarity of the addresses by ``scorer``, 0 to 1, after
        lower-casing and replacing punctuation."""
        by_scorer: dict[Scorer, list[list[float]]] = self._cache.setdefault(
            "similarity", {}
        )
        if scorer not in by_scorer:
            processed = [default_process(a) for a in self.addresses]
            by_scorer[scorer] = [
                [1.0 if i == j else scorer(a, b) / 100 for j, b in enumerate(processed)]
                for i, a in enumerate(processed)
            ]
        return by_scorer[scorer]

    @property
    def consensus(self) -> Candidate | None:
        """The candidate whose address is most similar to all the others
        (the first such, on ties): a representative wording, as
        :attr:`medoid` is a representative position. None if there are no
        candidates. Similarity is ``rapidfuzz.fuzz.token_sort_ratio``, which
        counts words missing from either address, so neither the longest
        address (a point of interest, neighbourhood and district ahead of
        the street) nor the shortest (``"2A Tory Street"``) wins by
        containing, or being contained in, the rest; see
        :meth:`consensus_by` for another scorer.

        It is the most typical wording, not necessarily the right address:
        filter first, so that each provider votes once and areas and points
        of interest do not vote at all::

            result.first_choices().at_least(Precision.STREET).consensus
        """
        return self.consensus_by()

    def consensus_by(self, scorer: Scorer = fuzz.token_sort_ratio) -> Candidate | None:
        """:attr:`consensus` by another rapidfuzz scorer, for example
        ``fuzz.token_set_ratio``, under which an address containing all the
        others' words is as similar to them as they are to each other."""
        if not self._candidates:
            return None
        totals = [sum(row) for row in self._similarity_matrix(scorer)]
        return self._candidates[totals.index(max(totals))]

    @property
    def similarities(self) -> list[float]:
        """How similar each candidate's address is to the :attr:`consensus`
        (by ``token_sort_ratio``), between 0 and 1, in candidate order (so
        the consensus's own entry is 1). Empty if there are no candidates.
        """
        if not self._candidates:
            return []
        matrix = self._similarity_matrix()
        totals = [sum(row) for row in matrix]
        return list(matrix[totals.index(max(totals))])

    def similarity(self, scorer: Scorer = fuzz.token_sort_ratio) -> float | None:
        """How alike the addresses are overall: the mean pairwise similarity
        between them (by ``scorer``, ``token_sort_ratio`` by default), from 0
        (nothing in common) to 1 (the same words). Needs at least two
        candidates, or else None. Compare :meth:`agreement`, which measures
        position.
        """
        n = len(self._candidates)
        if n < 2:
            return None
        matrix = self._similarity_matrix(scorer)
        pairs = [matrix[i][j] for i in range(n) for j in range(i + 1, n)]
        return sum(pairs) / len(pairs)

    # ------------------------------------------------------------------ #
    # Displacement from the query
    # ------------------------------------------------------------------ #

    @property
    def displacements(self) -> list[float]:
        """The distance in metres from the point that was asked about
        (:attr:`query`) to each candidate, in candidate order: how far each
        provider moved to find something to name. Empty if there is no query
        or there are no candidates; raises ``ValueError`` if the query cannot
        be read as a point.

        ArcGIS's 0 m is usually not a distance. When the point asked about
        falls on the address ArcGIS matches (a ``PointAddress``, at the
        default ``rooftop`` location type), it returns the point asked about
        as the answer's position: ``X`` and ``Y`` in its raw response equal
        ``InputX`` and ``InputY``. It sends no other position for the
        address, so the 0 m says "this point is on that address" rather
        than how far away the address is. Its points of interest and street
        addresses do carry their own positions. :attr:`nearest` passes over
        such echoed answers.
        """
        if self._query is None or not self._candidates:
            return []
        try:
            origin = GeopyPoint(self._query)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"query is not a point: {self._query!r}") from exc
        local = self._to_local(Point(origin.longitude, origin.latitude))
        return [float(local.distance(p)) for p in self._projected_points()]

    @property
    def nearest(self) -> Candidate | None:
        """The candidate nearest the point that was asked about (the first
        such on ties), or None if there is no query or no candidates.

        Answers whose position is the point asked about, sent back by the
        provider in place of one of its own (ArcGIS on a matched address;
        see :attr:`displacements`), are passed over: they would always be
        nearest, at 0 m, whichever address they named. None if every answer
        is one of those.
        """
        displacements = self.displacements
        ranked = [
            (metres, i)
            for i, metres in enumerate(displacements)
            if not _echoes_input(self._candidates[i])
        ]
        if not ranked:
            return None
        return self._candidates[min(ranked)[1]]

    def extract(
        self,
        expectation: str,
        limit: int = 4,
        scorer: Scorer = fuzz.token_set_ratio,
        processor: Processor | None = default_process,
    ) -> list[tuple[Candidate, float]]:
        """Returns the candidates whose addresses best match an expected
        result, with their scores, best first.

        Args:
            expectation: the string indicating your expected result for a
                reverse geocoding operation. It should probably look like an
                address.
            limit: the maximum number of distinct address strings to retrieve.
                The returned list may be longer if several providers resolved
                to an identical address string.
            scorer: a rapidfuzz scorer. Defaults to
                ``rapidfuzz.fuzz.token_set_ratio``, which ignores word order
                and the extra words one provider adds and another leaves out
                (a country, a district), so that addresses formatted
                differently can still match fully. House numbers count for
                little: "10 Downing Street" scores 90 against
                "11 Downing Street, London".
            processor: applied to the expectation and to each address before
                scoring. Defaults to ``rapidfuzz.utils.default_process``,
                which lower-cases and replaces punctuation with spaces, so
                that how a provider separates the parts of an address
                ("2A, Tory Street" against "2A Tory Street") does not count,
                at the cost of reading "1/23" as two numbers. Nothing more is
                done: diacritics are kept and abbreviations deliberately not
                expanded ("St James St" defeats any rule), so the score shows
                how differently providers wrote the address. ``None`` scores
                the strings as given.

        Returns:
            A list of ``(Candidate, score)`` tuples, where ``score`` is a
            float between 0 and 100 (higher is a better match). Scores rank
            the answers against one expectation; they are not a pass mark.
            Expected words an answer leaves out count for little: against
            "2A Tory Street, Lower Hutt, Wellington 5012, NZL", "Cuba Street,
            Wellington" scores 87 and "2A Tory Street, Petone" 80.
        """
        extractions = process.extract(
            expectation,
            list(dict.fromkeys(self.addresses)),  # limit counts distinct strings
            scorer=scorer,
            processor=processor,
            limit=limit,
        )
        result: list[tuple[Candidate, float]] = []
        seen: set[str] = set()
        for choice, score, _ in extractions:
            if choice in seen:
                continue
            seen.add(choice)
            result.extend(
                (candidate, float(score))
                for candidate in self._candidates
                if candidate.address == choice
            )
        return result
