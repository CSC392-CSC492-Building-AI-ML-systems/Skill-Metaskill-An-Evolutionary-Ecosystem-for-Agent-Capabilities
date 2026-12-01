"""What a run did, in a form two runs can be compared on (docs/evaluate-robustness.md 1).

The runner records two things per with-skill run, for robustness only and in memory only
(never in the report: a file or a command can hold anything the session read):

- `produced_files`: the files the run added, changed or deleted in its folder, compared
  with the task's fixtures, each normalised so that formatting is not a difference.
- `tool_sequence`: the names of the tools the session called, in order. Their arguments,
  their results, the model's prose and the prompt are left out: they vary with wording,
  rounding and timestamps, not with what the run did.

Standard library only, and no sandbox: robustness imports this, and scoring needs neither.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

# A file's kind decides how two runs' versions of it compare (robustness._file_agreement):
JSON = "json"        # parsed and dumped with sorted keys: equal or not
TEXT = "text"        # lines, stripped, blank ones dropped: a line diff, so code that changes counts
DIGEST = "digest"    # binary, or past the size limits: its SHA-256, equal or not
DELETED = "deleted"  # a fixture the run removed

# Files read per run, in path order; past these a file is kept as its digest, so a large
# folder cannot hold the evaluation's memory (runs are kept until scored) or slow the diff.
MAX_FILE_BYTES = 256 * 1024
MAX_KEPT_BYTES = 1024 * 1024
MAX_FILES = 500

# Caches tools write as a side effect, whose bytes differ every run (timestamps in .pyc
# headers). They are not the run's work.
IGNORED_FOLDERS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
                             ".ipynb_checkpoints"})
IGNORED_SUFFIXES = frozenset({".pyc", ".pyo"})

MAX_TOOL_CALLS = 1000  # tool calls kept per run


@dataclass(frozen=True)
class ProducedFile:
    """One file a run produced: its kind (JSON, TEXT, DIGEST or DELETED) and its
    normalised content."""

    kind: str
    content: str


ProducedFiles = dict[str, ProducedFile]  # relative POSIX path -> what the run left there


def produced_files(workdir: Path, fixtures: Iterable[Path]) -> ProducedFiles:
    """The files in workdir (a copy of the run's folder) that the run added or changed,
    and the fixtures it deleted, compared with `fixtures` as the sandbox copied them in
    (each under its own name). Links are left out on both sides: the export drops some of
    them, so they cannot be compared fairly."""
    before = {rel: _digest(path) for rel, path in _files(list(fixtures))}
    found: ProducedFiles = {}
    kept = 0
    seen: set[str] = set()
    for rel, path in _walk(workdir):
        seen.add(rel)
        if len(found) >= MAX_FILES:
            continue
        try:
            size = path.stat().st_size
            if rel in before and size == before[rel][1] and _digest(path)[0] == before[rel][0]:
                continue  # a fixture, as it was
            small = size <= MAX_FILE_BYTES and kept + size <= MAX_KEPT_BYTES
            found[rel] = _normalise(rel, path.read_bytes()) if small else \
                ProducedFile(DIGEST, _digest(path)[0])
            if small:
                kept += size
        except OSError:
            found[rel] = ProducedFile(DIGEST, "unreadable")
    for rel in sorted(set(before) - seen):
        if len(found) < MAX_FILES:
            found[rel] = ProducedFile(DELETED, "")
    return found


def tool_sequence(calls: Iterable[tuple[str, Any]]) -> list[str]:
    """The names of the session's tools, in the order it called them. The arguments are
    left out: two runs doing the same thing write their commands and code differently
    (variable names, rounding, a `pwd` first), and comparing whole calls made almost no
    two alike, so the method term swung between identical evaluations (MET-74)."""
    return [str(name) for name, _ in list(calls)[:MAX_TOOL_CALLS]]


def _normalise(rel: str, data: bytes) -> ProducedFile:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return ProducedFile(DIGEST, hashlib.sha256(data).hexdigest())
    if rel.lower().endswith(".json"):
        try:
            return ProducedFile(JSON, json.dumps(json.loads(text), sort_keys=True,
                                                 ensure_ascii=False, separators=(",", ":")))
        except (ValueError, RecursionError):
            pass  # not JSON after all: compared as text
    lines = (line.strip() for line in text.splitlines())
    return ProducedFile(TEXT, "\n".join(line for line in lines if line))


def _walk(root: Path) -> list[tuple[str, Path]]:
    """Regular files under root, as (relative POSIX path, path), in path order. Links are
    not followed or listed; ignored caches are skipped."""
    found = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_FOLDERS
                         and not os.path.islink(os.path.join(folder, d)))
        for name in files:
            path = Path(folder) / name
            if Path(name).suffix.lower() in IGNORED_SUFFIXES or not _regular(path):
                continue
            found.append((PurePosixPath(path.relative_to(root).as_posix()).as_posix(), path))
    return sorted(found)


def _files(fixtures: list[Path]) -> list[tuple[str, Path]]:
    """The fixtures' regular files, under the names the sandbox copies them to."""
    found = []
    for fixture in fixtures:
        if fixture.is_symlink():
            continue
        if fixture.is_dir():
            found.extend((f"{fixture.name}/{rel}", path) for rel, path in _walk(fixture))
        elif _regular(fixture):
            found.append((fixture.name, fixture))
    return found


def _regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _digest(path: Path) -> tuple[str, int]:
    """(SHA-256 of the file, its size), read in blocks."""
    sha, size = hashlib.sha256(), 0
    with path.open("rb") as f:
        while block := f.read(1 << 16):
            sha.update(block)
            size += len(block)
    return sha.hexdigest(), size
