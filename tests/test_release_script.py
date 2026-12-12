"""The pure parts of scripts/release.py: version bumps and CHANGES.txt edits."""

import datetime
import doctest
import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parent.parent / "scripts" / "release.py"
_SPEC = importlib.util.spec_from_file_location("release", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
release = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(release)

CHANGES = """\
v2.1.0, unreleased -- Small things.

  Fixes
  - One.
    Continued.

v2.0.0, 2026-12-20 -- Modernisation.
  - Old.
"""


def test_doctests():
    assert doctest.testmod(release).failed == 0


def test_read_and_set_version():
    text = '"""Doc."""\n\n__version__ = "2.0.0"\n'
    assert release.read_version(text) == (2, 0, 0)
    assert release.set_version(text, (2, 1, 0)) == text.replace("2.0.0", "2.1.0")
    with pytest.raises(ValueError, match="__version__"):
        release.read_version("nothing here")


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("major", (3, 0, 0)),
        ("minor", (2, 2, 0)),
        ("patch", (2, 1, 4)),
        ("2.5.0", (2, 5, 0)),
    ],
)
def test_next_version(spec, expected):
    assert release.next_version((2, 1, 3), spec) == expected


@pytest.mark.parametrize(
    ("spec", "message"), [("2.0.9", "older"), ("v2.2.0", "X.Y.Z"), ("2.2", "X.Y.Z")]
)
def test_next_version_rejects(spec, message):
    with pytest.raises(ValueError, match=message):
        release.next_version((2, 1, 3), spec)


def test_date_changes_rewrites_only_the_top_heading():
    dated = release.date_changes(CHANGES, (2, 0, 1), datetime.date(2027, 3, 4))
    assert dated.splitlines()[0] == "v2.0.1, 2027-03-04 -- Small things."
    assert dated.splitlines()[1:] == CHANGES.splitlines()[1:]


def test_date_changes_needs_an_unreleased_entry():
    released = CHANGES.split("\n\n", 2)[2]
    with pytest.raises(ValueError, match="unreleased"):
        release.date_changes(released, (2, 0, 1), datetime.date(2027, 3, 4))


def test_release_notes_are_the_top_entry():
    assert (
        release.release_notes(CHANGES)
        == "Small things.\n\nFixes\n- One.\n  Continued.\n"
    )


def test_release_notes_of_the_real_changelog():
    text = (_PATH.parent.parent / "CHANGES.txt").read_text()
    notes = release.release_notes(text)
    assert notes.startswith("Modernisation.")
    assert "v1.0.1" not in notes
