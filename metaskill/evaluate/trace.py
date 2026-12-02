"""What a run did, in a form two runs can be compared on (docs/evaluate-robustness.md 1).

The runner records two things per with-skill run, for robustness only and in memory only
(never in the report: a file or a command can hold anything the session read):

- `produced_files`: the files the run added, changed or deleted in its folder, compared
  with the task's fixtures, each normalised so that formatting is not a difference.
- `tool_sequence`: the tools the session called, in order, each by its name and the
  programs and files its arguments name. How a command or script is written, the tools'
  results, the model's prose and the prompt are left out: they vary with wording,
  rounding and timestamps, not with what the run did.

Standard library only, and no sandbox: robustness imports this, and scoring needs neither.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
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
MAX_FEATURES_PER_CALL = 20  # run: and path: features kept per call, after its name

# Where a call's arguments name a shell command, and where they name a file (_call_features).
COMMAND_KEYS = frozenset({"command", "cmd"})
PATH_KEYS = frozenset({"path", "paths", "file", "file_path", "filename", "target"})

# A quoted string; a quote escaped with a backslash (`it\'s`) opens none.
_QUOTE = r"(?<!\\)'[^']*'|(?<!\\)\"(?:\\.|[^\"\\])*\""
_QUOTED = re.compile(_QUOTE)
# `<<EOF` and `<<-'EOF'` (group 2 the delimiter), but not a here-string (`<<< "text"`),
# which has no body, nor a `<<` inside quotes (`echo "a << b"`): quoted strings are
# matched too, so the scan steps over them.
_HEREDOC = re.compile(
    r"(?<!<)<<-?(?!<)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1|" + _QUOTE)
_SEGMENT = re.compile(r"[;&|\n()`]+")  # ;, &&, ||, |, newlines, subshells
# Redirections with an `&`, which _SEGMENT would split on: `2>&1`, `>&2` and `<&-` name
# no file and are dropped; `&>out` and `&>>out` send both streams to a file.
_FD_DUPLICATE = re.compile(r"\d*[<>]&(?:\d+-?|-)")
_BOTH_STREAMS = re.compile(r"&>>?")
_ARITHMETIC = re.compile(r"\$\(\([^()]*\)\)")  # $((1 + 2)) runs nothing
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# Shell keywords: a command after one of these is still a command (`do python3 run.py`);
# a segment that starts with a loop or case header names no program.
_KEYWORDS = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until",
                       "esac", "!", "{", "}"})
_HEADERS = frozenset({"for", "case", "select", "function"})
# Words that run the next one: the wrapper's options that take a value, and how many
# plain words it takes before the program (`sudo -u root cat a.json` and
# `timeout 60 python3 run.py` run cat and python).
_WRAPPERS: dict[str, tuple[frozenset[str], int]] = {
    "sudo": (frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U"}), 0),
    "env": (frozenset({"-u", "-C", "-S"}), 0),
    "time": (frozenset({"-f", "-o"}), 0),
    "timeout": (frozenset({"-s", "-k", "--signal", "--kill-after"}), 1),
    "nice": (frozenset({"-n", "--adjustment"}), 0),
    "stdbuf": (frozenset({"-i", "-o", "-e"}), 0),
    "xargs": (frozenset({"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a"}), 0),
    "nohup": (frozenset(), 0), "exec": (frozenset({"-a"}), 0), "command": (frozenset(), 0)}
_VERSIONED = re.compile(r"^(python|pip|node)[\d.]*$")  # python3.12 and python are python
# Programs spelt differently that run the same thing: `[ -f a ]` is `test -f a`, and the
# shells run a script alike.
_ALIASES = {"[": "test", "[[": "test", "bash": "sh", "zsh": "sh", "dash": "sh"}
# A script run as a program (`./run.py`) is its interpreter running it (`python3 run.py`).
_INTERPRETERS = {".py": "python", ".sh": "sh", ".bash": "sh", ".js": "node", ".mjs": "node"}
# `[[ -f a && -f b ]]`: the `&&` inside a test is not a command separator.
_TEST_BLOCK = re.compile(r"\[\[(.*?)\]\]", re.DOTALL)
_REDIRECT = re.compile(r"^\d*[<>]+&?")
# A word naming a file: a path with a slash in it, or a name with a known extension, so a
# dotted name that is not a file (`scipy.stats`) is not one.
_FILE = re.compile(r"^[\w.~/+-]*(?:/[\w.+-]+|\.(?P<ext>[A-Za-z][A-Za-z0-9]{0,6}))$")
_EXTENSIONS = frozenset("""
    csv tsv json jsonl ndjson yaml yml toml ini cfg conf env xml html htm txt md rst log tex
    py ipynb r rmd js mjs ts jsx tsx sh bash zsh ps1 sql c h cc cpp hpp java go rs rb pl php
    lua jl m swift kt scala dat out tmp bak lock pkl pickle npy npz parquet feather arrow
    h5 hdf5 db sqlite sqlite3 xlsx xls ods docx pdf png jpg jpeg gif svg bmp webp zip gz
    tgz bz2 xz tar whl patch diff
""".split())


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


def tool_sequence(calls: Iterable[tuple[str, Any]], root: str = "") -> list[str]:
    """The session's tool calls in order, each as its tool's name followed by coarse
    features of its arguments (_call_features): `run:<program>` for each program a command
    runs, `path:<file>` for each file it names, relative to `root` (the run's folder, e.g.
    /work). One flat sequence, so a pair that shares most of a call's features keeps most
    of its credit.

    Names alone (robustness_version 2) told nothing apart on a skill that only uses the
    terminal: "python3 with scipy" and "cat, then a heredoc" were the same method, and a
    baseline scored as consistent as the skill (MET-74). Whole arguments went the other
    way: no two runs write a command or a script alike. Programs and paths are what a run
    does with the terminal without how it spells it."""
    sequence: list[str] = []
    for name, arguments in list(calls)[:MAX_TOOL_CALLS]:
        sequence.append(str(name))
        sequence.extend(_call_features(arguments, root)[:MAX_FEATURES_PER_CALL])
    return sequence


def _call_features(arguments: Any, root: str) -> list[str]:
    """`run:` and `path:` features of one call's arguments, in order, each once. Commands
    are read from COMMAND_KEYS, paths from PATH_KEYS (a string or a list of them); anything
    else (file contents, patterns, a script's body) is left out."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return []
    if not isinstance(arguments, dict):
        return []
    features: list[str] = []
    for key in sorted(arguments, key=str):
        value = arguments[key]
        if key in COMMAND_KEYS and isinstance(value, str):
            features += _command_features(value, root)
        elif key in PATH_KEYS:
            values = value if isinstance(value, list) else [value]
            features += [f"path:{_relative(v.strip(), root)}" for v in values
                         if isinstance(v, str) and v.strip()]
    return list(dict.fromkeys(features))


def _command_features(command: str, root: str) -> list[str]:
    """The programs a shell command runs and the files it names. Heredoc bodies and
    quoted strings (a script passed with -c, a message) are removed first: they are how
    the run wrote its code, which varies. A quoted file name is kept, without its quotes:
    `cat 'a.csv'` and `cat a.csv` read the same file. `cd` is left out: whether a run
    changes into the folder it is already in is not a method."""
    text = _QUOTED.sub(_quoted_file, _without_heredocs(command))
    text = _BOTH_STREAMS.sub(" > ", _FD_DUPLICATE.sub(" ", _ARITHMETIC.sub(" ", text)))
    text = _TEST_BLOCK.sub(lambda m: f"[[ {re.sub(r'[&|()]+', ' ', m[1])} ]]", text)
    features: list[str] = []
    for segment in _SEGMENT.split(text):
        words, redirected = _program_and_arguments(segment.split())
        arguments: list[str] = []
        if words:
            program, arguments = _program(words)
            if not program or program == "cd":  # nor the folder it changes into
                continue
            features.append(f"run:{program}")
        for word in arguments + redirected:
            if (path := _file(_REDIRECT.sub("", word))) is not None:
                features.append(f"path:{_relative(path, root)}")
    return features


def _program(words: list[str]) -> tuple[str, list[str]]:
    """The program a command's words run, by one name however it is spelt, and the words
    left as its arguments: `python3.12` is `python`, `[` is `test`, `./run.py` is `python`
    running run.py, and `python3 -m pytest` is `pytest`."""
    name = PurePosixPath(words[0]).name
    arguments = words[1:]
    suffix = PurePosixPath(name).suffix.lower()
    if suffix in _INTERPRETERS:
        return _INTERPRETERS[suffix], [words[0], *arguments]
    program = _VERSIONED.sub(r"\1", name)
    program = _ALIASES.get(program, program)
    if program == "python":
        for i, word in enumerate(arguments):
            if not word.startswith("-"):
                break
            if word == "-m" and i + 1 < len(arguments):
                return _VERSIONED.sub(r"\1", arguments[i + 1]), arguments[i + 2:]
    return program, arguments


def _quoted_file(match: re.Match[str]) -> str:
    """A quoted string as the file it names (`cat 'data.csv'` reads data.csv), else a space:
    other quoted text (a script passed with -c, a message) is how the run wrote it."""
    inner = match.group()[1:-1]
    shell = any(c.isspace() or c in ";&|()`<>'\"$\\" for c in inner)
    if inner and not shell and _file(inner) is not None:
        return f" {inner} "
    return " "


def _file(word: str) -> str | None:
    """The file a command word names, or None. An option's value counts
    (`--out=result.json`); an option itself, /dev/ and anything not file-like (_FILE) do not."""
    if word.startswith("-"):
        if "=" not in word:
            return None
        word = word.split("=", 1)[1]
    if not word or word.startswith(("-", "/dev/")):
        return None
    if word.endswith("/") and re.fullmatch(r"[\w.~/+-]+", word):
        return word  # a folder (`ls data/`); _relative drops the slash
    match = _FILE.match(word)
    if match is None or (match["ext"] is not None and match["ext"].lower() not in _EXTENSIONS):
        return None
    return word


def _program_and_arguments(words: list[str]) -> tuple[list[str], list[str]]:
    """The words of one command from its program on, and the redirections written before
    it (`done < in.txt`, `> out.txt cmd`), which name files but are not the program.
    Leading variable assignments and wrappers (sudo, env, timeout...) are dropped, with the
    wrapper's own options, their values and its plain arguments (`sudo -u root`, `env -i`,
    `timeout 60`), and shell keywords (`do`, `then`). A loop or case header
    (`for f in *.csv`) runs nothing."""
    if words and words[0] in _HEADERS:
        return [], []
    redirected: list[str] = []
    while words:
        if _ASSIGNMENT.match(words[0]) or words[0] in _KEYWORDS:
            words = words[1:]
        elif _REDIRECT.match(words[0]):
            redirected.append(words[0])
            words = words[1:]
            if _REDIRECT.fullmatch(redirected[-1]) and words:  # `<` then its file
                redirected.append(words[0])
                words = words[1:]
        elif words[0] in _WRAPPERS:
            takes_value, arguments = _WRAPPERS[words[0]]
            words = words[1:]
            while words and words[0].startswith("-"):
                option, words = words[0], words[1:]
                if option == "--":
                    break
                if option in takes_value and words:
                    words = words[1:]
            words = words[arguments:]
        else:
            break
    return words, redirected


def _without_heredocs(command: str) -> str:
    """The command without the bodies of its heredocs (`<<EOF ... EOF`), and with its
    continued lines (a line ending in `\\`) joined, so `--out x.json` on the next line is
    still an argument. A heredoc body is left as written: its last line can end in `\\`."""
    kept: list[str] = []
    ends: list[str] = []
    pending = ""
    for line in command.splitlines():
        if ends:
            if line.strip() == ends[0]:
                ends.pop(0)
            continue
        line = pending + line
        if line.endswith("\\"):
            pending = line[:-1] + " "
            continue
        pending = ""
        kept.append(line)
        ends = [m[2] for m in _HEREDOC.finditer(line) if m[2]]
    if pending:
        kept.append(pending)
    return "\n".join(kept)


def _relative(path: str, root: str) -> str:
    """`path` relative to root when it is inside it (`/work/a.json` and `./a.json` are
    both `a.json`), else as given. A trailing slash is dropped: `sub/` and `sub` are one
    folder."""
    path = path.rstrip("/") or "/"
    root = root.rstrip("/")
    if root and (path == root or path.startswith(root + "/")):
        path = path[len(root):].lstrip("/") or "."
    while path.startswith("./"):
        path = path[2:]
    return path or "."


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
