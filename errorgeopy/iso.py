"""ISO 3166 codes for the country and region of an address, so that answers
can be compared by code rather than by name: providers name the same place
differently ("Deutschland" and "Germany", "United States" and "United
States of America", "Wellington" and "Wellington Region"), but most of them
also send a code.

Codes are canonical as ISO 3166-1 alpha-2 for countries (``"DE"``) and ISO
3166-2 for regions (``"DE-BY"``). What each provider sends is read by its
components mapping (:mod:`errorgeopy.components`) and resolved here:

- With `pycountry <https://pypi.org/project/pycountry/>`_ installed (the
  ``countries`` extra), three-letter country codes become two-letter ones,
  short region codes (``"BY"``) are prefixed with the country, every code is
  checked against the ISO 3166 lists (Geocode.earth's ``"WG"`` for
  Wellington is not ISO, and is dropped), and a name without a code is looked
  up: a country by its ISO name or official name, a region by its ISO name
  among the country's top-level subdivisions.
- Without it, only codes that are already canonical are kept: two-letter
  country codes, and region codes in full (``"NZ-WGN"``) that start with the
  answer's country code.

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

__all__ = ["country_code", "region_code", "has_pycountry"]

_ALPHA2 = re.compile(r"^[A-Z]{2}$")
_ALPHA3 = re.compile(r"^[A-Z]{3}$")
_SUBDIVISION = re.compile(r"^([A-Z]{2})-([A-Z0-9]{1,3})$")
_SHORT = re.compile(r"^[A-Z0-9]{1,3}$")

_GENERIC = frozenset({"region", "state", "province", "county", "of", "the"})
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
    """The ISO 3166-2 code for a region within ``country`` (an alpha-2
    code), from the code a provider sent, in full (``"US-IL"``) or short
    (``"IL"``), or failing that and with pycountry installed, from its name.
    None if neither resolves, or if the code names a region of another
    country.

        >>> region_code("by", country="DE")  # doctest: +SKIP
        'DE-BY'
        >>> region_code(name="Wellington Region", country="NZ")  # doctest: +SKIP
        'NZ-WGN'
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
            return full
    if pc is not None and country is not None and isinstance(name, str):
        return _region_by_name(country, name)
    return None


@lru_cache(maxsize=4096)
def _region_by_name(country: str, name: str) -> str | None:
    """The code of the top-level subdivision of ``country`` whose ISO name
    is ``name`` (compared as tokens), or failing that the only one whose
    name contains every distinctive word of ``name`` ("Wellington" and
    "Wellington Region" are both in "Greater Wellington")."""
    pc = _pycountry()
    if pc is None:
        return None
    words = _utils.tokens(name)
    if not words:
        return None
    top = [
        s
        for s in pc.subdivisions.get(country_code=country) or ()
        if getattr(s, "parent_code", None) is None
    ]
    named = [(str(s.code), _utils.tokens(str(s.name))) for s in top]
    for code, tokens in named:
        if tokens == words:
            return code
    wanted = set(words) - _GENERIC
    if not wanted:
        return None
    found = [code for code, tokens in named if wanted <= set(tokens)]
    return found[0] if len(found) == 1 else None
