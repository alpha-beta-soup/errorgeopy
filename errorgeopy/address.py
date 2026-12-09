"""Contains the :code:`Address` class, representing a collection of reverse
geocoding results. Primarily, this functions as a container for a set of
:code:`geopy.location.Location` objects after a successful reverse geocode, and
exposes methods that operate on this set of results, including:

- de-duplication
- extracting the results that best match a pre-expected outcome
- finding the longest common substring of candidate addresses

Fuzzy string matching is provided by rapidfuzz.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Callable

from geopy.location import Location as GeopyLocation
from rapidfuzz import fuzz, process
from rapidfuzz.utils import default_process

from errorgeopy import _utils
from errorgeopy._utils import LocationsLike

Scorer = Callable[..., float]


class Address:
    """Represents a collection of parsed reverse geocoder responses (parsed with
    geopy). Each member of the :code:`addresses` property is a
    :code:`geopy.location.Location` object. The raw responses can therefore be
    obtained with:

        >>> [a.raw for a in address.addresses]  # doctest: +SKIP

    :code:`errorgeopy` adds methods that operate on the collection of addresses
    that consider the set of addresses as a related set.
    """

    def __init__(self, addresses: LocationsLike = None) -> None:
        self._addresses: list[GeopyLocation] = _utils.coerce_locations(addresses)

    def __str__(self) -> str:
        return "\n".join(str(a) for a in self.addresses)

    def __repr__(self) -> str:
        return f"Address({self._addresses!r})"

    def __len__(self) -> int:
        return len(self._addresses)

    def __iter__(self) -> Iterator[GeopyLocation]:
        return iter(self._addresses)

    def __getitem__(self, index: int) -> GeopyLocation:
        return self._addresses[index]

    def __bool__(self) -> bool:
        return bool(self._addresses)

    @property
    def addresses(self) -> list[GeopyLocation]:
        """A list of reverse geocoding results from all configured providers.
        The single central property of the Address object.

        Notes:
            Depending on configuration, a provider may return more than one
            result for a given query. All results from all providers are
            available in this property, in a *flat* (not nested) structure.
            The list may be empty if no provider could match an address.
        """
        return self._addresses

    def dedupe(self, threshold: float = 95) -> list[GeopyLocation]:
        """Produces a fuzzily de-duplicated version of the candidate addresses.

        For each address, every other address that scores at least
        ``threshold`` (by ``rapidfuzz.fuzz.token_set_ratio``) is treated as a
        duplicate, and the longest member of each such group is kept. This
        method does not modify :code:`Address.addresses`.

        Args:
            threshold: the score (0-100) at or above which two addresses are
                considered duplicates. Defaults to 95, which is deliberately
                strict: "250 Main Street" and "150 Main Street" have a small
                edit distance but may be physically far apart.

        Returns:
            A list of :code:`geopy.location.Location` objects (a filtered
            version of the original set, in original order).
        """
        keep = _utils.fuzzy_dedupe([str(a) for a in self.addresses], threshold)
        return [self.addresses[i] for i in keep]

    def longest_common_substring(self, dedupe: bool = False) -> str:
        """Returns the longest common substring of the reverse geocoded
        addresses. If there is no common substring, or it is only whitespace, or
        there are no addresses, an empty string is returned.

        Args:
            dedupe: whether to first de-duplicate the set of addresses.
                Defaults to False.
        """
        addresses = self.dedupe() if dedupe else self.addresses
        return _utils.longest_common_substring([str(a) for a in addresses]) or ""

    def extract(
        self, expectation: str, limit: int = 4, scorer: Scorer = fuzz.WRatio
    ) -> list[tuple[GeopyLocation, float]]:
        """Returns the addresses within the set of reverse geocoded addresses
        that best match an expected result, with their scores, best first.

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
            A list of ``(geopy.location.Location, score)`` tuples, where
            ``score`` is a float between 0 and 100 (higher is a better match).
        """
        extractions = process.extract(
            expectation,
            [str(a) for a in self.addresses],
            scorer=scorer,
            processor=default_process,
            limit=limit,
        )
        result: list[tuple[GeopyLocation, float]] = []
        seen: set[str] = set()
        for choice, score, _ in extractions:
            if choice in seen:
                continue
            seen.add(choice)
            result.extend(
                (address, float(score))
                for address in self.addresses
                if str(address) == choice
            )
        return result
