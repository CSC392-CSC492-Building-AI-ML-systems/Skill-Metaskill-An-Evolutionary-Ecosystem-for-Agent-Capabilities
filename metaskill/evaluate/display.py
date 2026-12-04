"""Small text helpers shared by what evaluate shows the user: plans, settings, previews."""

from __future__ import annotations

from pathlib import Path, PurePath


def home_path(path: str | Path) -> str:
    """path with / on every system, starting with ~ when it is under the home folder."""
    try:
        return "~/" + Path(path).relative_to(Path.home()).as_posix()
    except ValueError:
        return PurePath(path).as_posix()


def count(number: int, word: str) -> str:
    """`1 task`, `3 tasks`."""
    return f"{number} {word}" + ("" if number == 1 else "s")
