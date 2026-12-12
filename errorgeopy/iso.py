"""ISO 3166 codes for the country and region of an address, so that answers
can be compared by code rather than by name: providers name the same place
differently ("Deutschland" and "Germany", "United States" and "United
States of America", "Wellington" and "Wellington Region"), but most of them
also send a code.

Codes are canonical as ISO 3166-1 alpha-2 for countries (``"DE"``) and, for
regions, the first-level ISO 3166-2 subdivision (``"DE-BY"``): the state,
province, region or constituent country directly below the country.
Providers do not agree on the level they call a region (Geocode.earth gives
London where the rest give England; Mapbox gives the province of Barcelona
where the rest give Catalonia), so a code or name for a lower level is
rolled up to the first level that contains it. What each provider sends is read by its
components mapping (:mod:`errorgeopy.components`) and resolved here:

- With `pycountry <https://pypi.org/project/pycountry/>`_ installed (the
  ``countries`` extra), three-letter country codes become two-letter ones,
  short region codes (``"BY"``) are prefixed with the country, every code is
  checked against the ISO 3166 lists (Geocode.earth's ``"WG"`` for
  Wellington is not ISO, and is dropped) and lower-level region codes are
  rolled up (``"ES-B"``, the province of Barcelona, to ``"ES-CT"``). A name
  without a code is looked up: a country by its ISO name or official name, a
  region by its ISO name at any level, rolled up likewise ("Rhône", the
  department, is in ``"FR-ARA"``).
- Without it, only codes that are already canonical are kept: two-letter
  country codes, and region codes in full (``"NZ-WGN"``) that start with the
  answer's country code, unchecked and not rolled up.

pycountry's lists come from Debian's ``iso-codes`` package, so errorgeopy
keeps no list of its own.

.. moduleauthor Richard Law <richard.m.law@gmail.com>
"""

from __future__ import annotations

import importlib
import re
from functools import lru_cache
from types import ModuleType

from errorgeopy import _utils

__all__ = ["country_code", "region_code", "subregion_code", "has_pycountry"]

_ALPHA2 = re.compile(r"^[A-Z]{2}$")
_ALPHA3 = re.compile(r"^[A-Z]{3}$")
_SUBDIVISION = re.compile(r"^([A-Z]{2})-([A-Z0-9]{1,3})$")
_SHORT = re.compile(r"^[A-Z0-9]{1,3}$")

_GENERIC = frozenset(
    {"region", "state", "province", "county", "prefecture", "of", "the"}
)
"""Words that providers add to a region's name ("Wellington Region") and
that say nothing about which region it is."""


@lru_cache(maxsize=1)
def _pycountry() -> ModuleType | None:
    try:
        return importlib.import_module("pycountry")
    except ImportError:
        return None


def has_pycountry() -> bool:
    """Whether pycountry is installed, so that codes are checked and names
    looked up."""
    return _pycountry() is not None


def _clean(code: object) -> str | None:
    if not isinstance(code, str):
        return None
    text = code.strip().upper()
    return text or None


def country_code(code: object = None, name: object = None) -> str | None:
    """The ISO 3166-1 alpha-2 code for a country, from the code a provider
    sent (two or three letters, any case) or, failing that and with
    pycountry installed, from its name. None if neither resolves.

        >>> country_code("deu")  # doctest: +SKIP
        'DE'
        >>> country_code(name="United States of America")  # doctest: +SKIP
        'US'
    """
    pc = _pycountry()
    text = _clean(code)
    if text is not None:
        if pc is None:
            if _ALPHA2.match(text):
                return text
        elif _ALPHA2.match(text):
            if pc.countries.get(alpha_2=text) is not None:
                return text
        elif _ALPHA3.match(text):
            found = pc.countries.get(alpha_3=text)
            if found is not None:
                return str(found.alpha_2)
    if pc is not None and isinstance(name, str) and name.strip():
        try:
            return str(pc.countries.lookup(name.strip()).alpha_2)
        except LookupError:
            return None
    return None


def region_code(
    code: object = None, name: object = None, country: str | None = None
) -> str | None:
    """The first-level ISO 3166-2 code for a region within ``country`` (an
    alpha-2 code), from the code a provider sent, in full (``"US-IL"``) or
    short (``"IL"``), or failing that and with pycountry installed, from its
    name. A lower-level code or name is rolled up to the first-level
    subdivision that contains it. None if neither resolves, or if the code
    names a region of another country.

        >>> region_code("by", country="DE")  # doctest: +SKIP
        'DE-BY'
        >>> region_code(name="Wellington Region", country="NZ")  # doctest: +SKIP
        'NZ-WGN'
        >>> region_code("FR-69")  # the Rhône department  # doctest: +SKIP
        'FR-ARA'
    """
    pc = _pycountry()
    text = _clean(code)
    full: str | None = None
    if text is not None:
        match = _SUBDIVISION.match(text)
        if match:
            if country is None or match.group(1) == country:
                full = text
        elif country is not None and _SHORT.match(text):
            full = f"{country}-{text}"
    if full is not None:
        if pc is None:
            # Unchecked, so only a code the provider sent in full.
            if text == full:
                return full
        elif pc.subdivisions.get(code=full) is not None:
            return _first_level(full)
    if pc is not None and country is not None and isinstance(name, str):
        return _region_by_name(country, name)
    return None


def subregion_code(code: object = None, country: str | None = None) -> str | None:
    """The ISO 3166-2 code for a subdivision below the first level within
    ``country``, from the code a provider sent, in full (``"IT-FI"``) or short
    (``"FI"``, with ``country``). With pycountry, the code must be in the ISO
    lists and not first-level (Geocode.earth's ``"RH"`` for the Rhône
    department is not ISO, which is ``"FR-69"``); without it, only a code
    sent in full is kept, unchecked. Not looked up from names: below the
    first level, names repeat too often.

        >>> subregion_code("FI", "IT")  # doctest: +SKIP
        'IT-FI'
    """
    pc = _pycountry()
    text = _clean(code)
    if text is None:
        return None
    match = _SUBDIVISION.match(text)
    if match:
        if country is not None and match.group(1) != country:
            return None
        full = text
    elif country is not None and _SHORT.match(text):
        full = f"{country}-{text}"
    else:
        return None
    if pc is None:
        return full if full == text else None
    if pc.subdivisions.get(code=full) is None or _first_level(full) == full:
        return None
    return full


def _first_level(code: str) -> str:
    """The first-level subdivision that contains subdivision ``code``,
    following pycountry's parent links; ``code`` itself if it is one."""
    pc = _pycountry()
    if pc is None:
        return code
    seen = {code}
    while True:
        found = pc.subdivisions.get(code=code)
        parent = getattr(found, "parent_code", None) if found is not None else None
        if not parent or parent in seen:
            return code
        seen.add(parent)
        code = str(parent)


_BRACKETS = re.compile(r"\s*\[(.*?)\]")


def _iso_names(name: str) -> list[str]:
    """The names in a pycountry subdivision name: the name itself and any
    alternatives in brackets, without the codes that may come with them
    ("Wales [Cymru GB-CYM]" is Wales and Cymru)."""
    names = [_BRACKETS.sub("", name)]
    for inner in _BRACKETS.findall(name):
        words = [w for w in inner.split() if not _SUBDIVISION.match(w)]
        names.append(" ".join(words))
    return [n for n in names if n.strip()]


def _provider_names(name: str) -> list[str]:
    """The name as given, then each part of a bilingual name ("Cymru /
    Wales", "Alba / Scotland")."""
    parts = [p for p in (part.strip() for part in name.split("/")) if p]
    return [name] + (parts if len(parts) > 1 else [])


@lru_cache(maxsize=4096)
def _region_by_name(country: str, name: str) -> str | None:
    """The first-level subdivision of ``country`` named ``name``: the one
    whose ISO name (at any level, rolled up) is ``name`` compared as tokens;
    failing that the only first-level one whose name contains every
    distinctive word of ``name`` ("Wellington" and "Wellington Region" are
    both in "Greater Wellington"); failing that the only one at any level.
    Each part of a bilingual name is tried in turn."""
    pc = _pycountry()
    if pc is None:
        return None
    named = [
        (
            str(s.code),
            getattr(s, "parent_code", None) is None,
            [_utils.folded_tokens(n) for n in _iso_names(str(s.name))],
        )
        for s in pc.subdivisions.get(country_code=country) or ()
    ]
    for candidate in _provider_names(name):
        words = _utils.folded_tokens(candidate)
        if not words:
            continue
        exact = {_first_level(c) for c, _, names in named if words in names}
        if len(exact) == 1:
            return exact.pop()
        if exact:
            continue  # the name is ambiguous
        wanted = set(words) - _GENERIC
        if not wanted:
            continue
        for first_only in (True, False):
            found = {
                _first_level(c)
                for c, first, names in named
                if (first or not first_only) and any(wanted <= set(n) for n in names)
            }
            if len(found) == 1:
                return found.pop()
            if found:
                break
    return None
