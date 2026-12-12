"""Bump the version, date CHANGES.txt and draft a GitHub release.

Usage::

    python scripts/release.py 2.0.0      # an explicit version
    python scripts/release.py patch      # or major, minor, patch
    python scripts/release.py patch --dry-run

Run it on an up-to-date, clean master. It sets ``__version__`` in
errorgeopy/__init__.py, replaces "unreleased" in the top entry of CHANGES.txt
with today's date, commits, pushes master, and creates a draft release tagged
vX.Y.Z at that commit, with the CHANGES.txt entry as its notes.

A draft creates no tag and triggers nothing. Publishing it (on GitHub, or with
``gh release edit vX.Y.Z --draft=false``) creates the tag and starts the
Release workflow, which uploads to PyPI.
"""

from __future__ import annotations

import argparse
import datetime
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT = ROOT / "errorgeopy" / "__init__.py"
CHANGES = ROOT / "CHANGES.txt"
BRANCH = "master"

_VERSION = re.compile(r'^__version__ = "(\d+)\.(\d+)\.(\d+)"$', re.MULTILINE)
_HEADING = re.compile(r"^v\d+\.\d+\.\d+, ")
_UNRELEASED = re.compile(r"^v\d+\.\d+\.\d+, unreleased( -- .*)?$")

Version = tuple[int, int, int]


def read_version(init_text: str) -> Version:
    """The ``__version__`` in the text of errorgeopy/__init__.py."""
    match = _VERSION.search(init_text)
    if match is None:
        raise ValueError('no __version__ = "X.Y.Z" line found')
    return (int(match[1]), int(match[2]), int(match[3]))


def show(version: Version) -> str:
    return "{}.{}.{}".format(*version)


def next_version(current: Version, spec: str) -> Version:
    """``spec`` is major, minor, patch, or an explicit X.Y.Z.

    >>> next_version((2, 0, 3), "minor")
    (2, 1, 0)
    >>> next_version((2, 0, 3), "2.0.3")
    (2, 0, 3)
    """
    major, minor, patch = current
    if spec == "major":
        return (major + 1, 0, 0)
    if spec == "minor":
        return (major, minor + 1, 0)
    if spec == "patch":
        return (major, minor, patch + 1)
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", spec)
    if match is None:
        raise ValueError(f"{spec!r} is not major, minor, patch or X.Y.Z")
    new = (int(match[1]), int(match[2]), int(match[3]))
    if new < current:
        raise ValueError(f"{show(new)} is older than the current {show(current)}")
    return new


def set_version(init_text: str, version: Version) -> str:
    return _VERSION.sub(f'__version__ = "{show(version)}"', init_text, count=1)


def date_changes(changes_text: str, version: Version, date: datetime.date) -> str:
    """Rewrite the top entry's "vX.Y.Z, unreleased" heading as version and date.

    >>> date_changes("v1.1.0, unreleased -- Fixes.\\n  - a\\n", (1, 0, 1),
    ...              datetime.date(2027, 1, 2))
    'v1.0.1, 2027-01-02 -- Fixes.\\n  - a\\n'
    """
    first, _, rest = changes_text.partition("\n")
    match = _UNRELEASED.match(first)
    if match is None:
        raise ValueError(
            "the top entry of CHANGES.txt is not marked unreleased "
            f"(expected 'vX.Y.Z, unreleased -- ...', found {first!r})"
        )
    heading = f"v{show(version)}, {date.isoformat()}{match[1] or ''}"
    return f"{heading}\n{rest}"


def release_notes(changes_text: str) -> str:
    """The top entry of CHANGES.txt: its summary and body, dedented."""
    lines = changes_text.splitlines()
    summary = lines[0].partition(" -- ")[2]
    body: list[str] = []
    for line in lines[1:]:
        if _HEADING.match(line):
            break
        body.append(line)
    text = textwrap.dedent("\n".join(body)).strip()
    return f"{summary}\n\n{text}\n" if summary else f"{text}\n"


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _check_repo(version: Version) -> None:
    """Stop unless on a clean master that matches origin, and the tag is new."""
    problems: list[str] = []
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if branch != BRANCH:
        problems.append(f"on branch {branch}, not {BRANCH}")
    if _git("status", "--porcelain"):
        problems.append("the working tree has uncommitted changes")
    _git("fetch", "--quiet", "--tags", "origin", BRANCH)
    if _git("rev-parse", "HEAD") != _git("rev-parse", f"origin/{BRANCH}"):
        problems.append(f"{BRANCH} differs from origin/{BRANCH}")
    tag = f"v{show(version)}"
    if _git("tag", "--list", tag):
        problems.append(f"tag {tag} already exists")
    view = subprocess.run(
        ["gh", "release", "view", tag], cwd=ROOT, capture_output=True, text=True
    )
    if view.returncode == 0:
        problems.append(f"a release {tag} already exists (it may be a draft)")
    if problems:
        sys.exit("Not releasing:\n  " + "\n  ".join(problems))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0] if __doc__ else None
    )
    parser.add_argument("version", help="major, minor, patch, or X.Y.Z")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the new version and release notes, and change nothing",
    )
    args = parser.parse_args(argv)

    init_text = INIT.read_text()
    changes_text = CHANGES.read_text()
    try:
        current = read_version(init_text)
        version = next_version(current, args.version)
        new_changes = date_changes(changes_text, version, datetime.date.today())
    except ValueError as error:
        sys.exit(str(error))
    tag = f"v{show(version)}"
    notes = release_notes(new_changes)

    print(f"{show(current)} -> {show(version)}")
    print(new_changes.partition("\n")[0])
    if args.dry_run:
        print(f"\nRelease notes for {tag}:\n")
        print(notes)
        return

    _check_repo(version)
    INIT.write_text(set_version(init_text, version))
    CHANGES.write_text(new_changes)
    _git("commit", "--quiet", "-m", f"Release {tag}", str(INIT), str(CHANGES))
    _git("push", "--quiet", "origin", BRANCH)
    commit = _git("rev-parse", "HEAD")

    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as handle:
        handle.write(notes)
    url = subprocess.run(
        [
            "gh", "release", "create", tag, "--draft",
            "--target", commit, "--title", tag, "--notes-file", handle.name,
        ],
        cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    Path(handle.name).unlink()

    print(f"\nDraft release: {url}")
    print(
        "Check it, then publish it on GitHub or with\n"
        f"  gh release edit {tag} --draft=false\n"
        "Publishing creates the tag and starts the upload to PyPI."
    )


if __name__ == "__main__":
    main()
