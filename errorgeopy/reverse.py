"""Contains the :class:`ReverseGeocode` class, the result of reverse geocoding
one point across many providers: a collection of
:class:`~errorgeopy.Candidate` objects whose addresses are the providers'
answers. It exposes methods that operate on this set of results, including:

- de-duplication
- extracting the results that best match a pre-expected outcome
- finding the longest common substring of candidate addresses

Fuzzy string matching is provided by rapidfuzz.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

from typing import Callable

from rapidfuzz import fuzz, process
from rapidfuzz.utils import default_process

from errorgeopy import _utils
from errorgeopy.candidate import Candidate, CandidateCollection

Scorer = Callable[..., float]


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

    def dedupe(self, threshold: float = 95) -> ReverseGeocode:
        """Produces a fuzzily de-duplicated version of the candidates.

        For each address, every other address that scores at least
        ``threshold`` (by ``rapidfuzz.fuzz.token_set_ratio``) is treated as a
        duplicate, and the longest member of each such group is kept. This
        method does not modify the collection.

        Args:
            threshold: the score (0-100) at or above which two addresses are
                considered duplicates. Defaults to 95, which is deliberately
                strict: "250 Main Street" and "150 Main Street" have a small
                edit distance but may be physically far apart.

        Returns:
            A new :class:`ReverseGeocode` of the surviving candidates, in
            their original order.
        """
        keep = _utils.fuzzy_dedupe(self.addresses, threshold)
        return self._new(self._candidates[i] for i in keep)

    def longest_common_substring(self, dedupe: bool = False) -> str:
        """Returns the longest common substring of the reverse geocoded
        addresses. If there is no common substring, or it is only whitespace, or
        there are no addresses, an empty string is returned.

        Args:
            dedupe: whether to first de-duplicate the set of addresses.
                Defaults to False.
        """
        addresses = self.dedupe().addresses if dedupe else self.addresses
        return _utils.longest_common_substring(addresses) or ""

    def extract(
        self, expectation: str, limit: int = 4, scorer: Scorer = fuzz.WRatio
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
            scorer: a rapidfuzz scorer. Defaults to ``rapidfuzz.fuzz.WRatio``.
                Strings are lower-cased and stripped of punctuation before
                scoring.

        Returns:
            A list of ``(Candidate, score)`` tuples, where ``score`` is a
            float between 0 and 100 (higher is a better match).
        """
        extractions = process.extract(
            expectation,
            self.addresses,
            scorer=scorer,
            processor=default_process,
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
