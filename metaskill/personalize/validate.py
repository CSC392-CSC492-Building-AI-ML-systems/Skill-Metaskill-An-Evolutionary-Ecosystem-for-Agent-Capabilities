"""Output checks: where personalization may write (design.md, section 4)."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from ..links import is_link
from .config import PersonalizeError


def check_output_dir(output: Path, source: Path) -> None:
    """Refuse an output that would overwrite something or touch the generalized input.

    An existing directory is accepted only when empty, so a rerun never replaces an
    earlier result. Overlap is checked on resolved paths, so a symlinked parent cannot
    point the output back into the input.
    """
    if is_link(output):  # a Windows junction too
        raise PersonalizeError(["output path: refusing to write through a symlink"])
    target, root = output.resolve(), source.resolve()
    if target.is_relative_to(root) or root.is_relative_to(target):
        raise PersonalizeError(["output path: must be outside the generalized skill"])
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise PersonalizeError(["output path: already exists and is not an empty directory"])


_SHELL_SUFFIXES = frozenset({".sh", ".bash", ".zsh", ".ksh", ".dash"})
_SHELL_SHEBANG = re.compile(rb"#![^\n]*\b(?:sh|bash|zsh|ksh|dash)\b")
# What a shell runs as code, or what ends a quoted string, wherever a placeholder stands in
# the script: quotes, backslash, backtick, ; | & < >, and $ other than an environment-variable
# reference ($NAME or ${NAME}), which section 4 supports for credentials.
_SHELL_CODE = re.compile(r"[`\"'\\;|&<>]|\$(?!\{?[A-Za-z_][A-Za-z0-9_]*\}?)")


def is_shell_script(relative: str, data: bytes) -> bool:
    """Whether a template file is a shell script: by its extension, or its #! line."""
    if PurePosixPath(relative).suffix.lower() in _SHELL_SUFFIXES:
        return True
    return bool(data.startswith(b"#!") and _SHELL_SHEBANG.match(data.split(b"\n", 1)[0]))


def runs_as_shell_code(value: str) -> bool:
    """Whether a value put into a shell script could run as code there, or break the script."""
    return _SHELL_CODE.search(value) is not None


def destination(root: Path, relative: str) -> Path:
    """The path to write a template file to, which must stay inside root."""
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise PersonalizeError([f"{relative}: would be written outside the output directory"])
    return path
