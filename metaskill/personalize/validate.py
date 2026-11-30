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


_SHELL_SUFFIXES = frozenset({".sh", ".bash", ".zsh", ".ksh", ".dash", ".ash"})
# Files a shell reads as code without a #! line: dotenv files (often sourced with `. .env`)
# and shell startup files.
_SHELL_NAMES = frozenset({
    ".env", ".envrc", ".profile", ".bashrc", ".bash_profile", ".bash_login", ".bash_logout",
    ".zshrc", ".zshenv", ".zprofile", ".zlogin", ".zlogout", ".kshrc", ".shrc", ".mkshrc",
})
_SHELLS = re.compile(r"(?:ba|z|k|mk|pdk|da|a|ya|po)?sh(?:[0-9.]+)?")
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def _interpreter(first_line: bytes) -> str:
    """The program a #! line runs: the base name of its path, or the program after env."""
    words = first_line[2:].decode("utf-8", "replace").split()
    if not words:
        return ""
    name = PurePosixPath(words[0]).name
    if name == "env":  # #!/usr/bin/env [-S] [VAR=x] bash
        rest = [w for w in words[1:] if not w.startswith("-") and not _ENV_ASSIGNMENT.match(w)]
        name = PurePosixPath(rest[0]).name if rest else ""
    if name == "busybox":  # #!/bin/busybox sh
        name = words[1] if len(words) > 1 else ""
    return name


def is_shell_script(relative: str, data: bytes) -> bool:
    """Whether a template file is read by a shell: by its extension, its name (.env and
    shell startup files) or the interpreter on its #! line."""
    path = PurePosixPath(relative)
    name = path.name.lower()
    if path.suffix.lower() in _SHELL_SUFFIXES or name in _SHELL_NAMES or name.startswith(".env."):
        return True
    if not data.startswith(b"#!"):
        return False
    return _SHELLS.fullmatch(_interpreter(data.split(b"\n", 1)[0].rstrip(b"\r"))) is not None


# Where a placeholder stands in a shell script decides what a value may hold there.
UNQUOTED, SINGLE, ANSI, DOUBLE, HEREDOC, LITERAL = (
    "unquoted", "single-quoted", "ansi-quoted", "double-quoted", "heredoc", "literal")

_NAME = r"(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})"
# Unquoted, a word is split on whitespace and globbed, and most punctuation is syntax, so only
# these characters, and $NAME or ${NAME} references, may be in it.
_UNQUOTED_OK = re.compile(rf"(?:[A-Za-z0-9_./:@%+,=-]|\${_NAME})*")
# Inside double quotes (and an unquoted here-document) only \ ` and $ are special.
_EXPANDING_BAD = re.compile(rf"[\\`]|\$(?!{_NAME})")
_RULES = {
    UNQUOTED: "unquoted, only letters, digits, . _ - / : @ % + , = and $NAME or ${NAME} "
              "references are allowed; quote the placeholder in the script to allow more",
    DOUBLE: 'inside double quotes, " \\ ` and a $ other than $NAME or ${NAME} are refused',
    HEREDOC: "inside a here-document, \\ ` and a $ other than $NAME or ${NAME} are refused",
    SINGLE: "inside single quotes, ' is refused",
    ANSI: "inside $'...' quotes, ' and \\ are refused",
}


def shell_rule_broken(value: str, context: str) -> str | None:
    """Why *value* would run as code or break a script where it stands, or None if it is safe.

    Substitution is literal, so the value becomes part of the script's text. Line breaks
    are refused in every file by the config check, so a value cannot end a comment, a
    here-document or a line.
    """
    if context == UNQUOTED:
        bad = _UNQUOTED_OK.fullmatch(value) is None
    elif context == DOUBLE:
        bad = '"' in value or _EXPANDING_BAD.search(value) is not None
    elif context == HEREDOC:
        bad = _EXPANDING_BAD.search(value) is not None
    elif context == SINGLE:
        bad = "'" in value
    elif context == ANSI:
        bad = "'" in value or "\\" in value
    else:
        bad = False
    return _RULES[context] if bad else None


_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|([^\s;&|<>()]+))")


def placeholder_contexts(text: str, starts: list[int]) -> list[str]:
    """The quoting context of a shell script at each of *starts* (placeholder offsets).

    A small lexer for quotes, $'...', backslash escapes, comments, $( ... ), backticks and
    here-documents. A place it cannot classify is unquoted, the strictest rule.
    """
    found: dict[int, str] = {}
    _lex(text, 0, len(text), [UNQUOTED], found, set(starts))
    return [found.get(start, UNQUOTED) for start in starts]


def _lex(text: str, i: int, end: int, stack: list[str], found: dict[int, str],
         wanted: set[int]) -> None:
    depth: list[int] = []  # unmatched ( inside each open $( ... )
    pending: list[tuple[str, bool, bool]] = []  # here-documents whose body starts next line
    while i < end:
        top = stack[-1]
        if i in wanted:
            found[i] = (LITERAL if top == "comment"
                        else UNQUOTED if top in ("subst", "backtick") else top)
        c = text[i]
        if top == "comment":
            if c == "\n":
                stack.pop()
                continue
        elif top == SINGLE:
            if c == "'":
                stack.pop()
        elif top == ANSI:
            if c == "\\":
                i += 1
            elif c == "'":
                stack.pop()
        elif top in (DOUBLE, HEREDOC):
            if c == "\\":
                i += 1
            elif c == '"' and top == DOUBLE:
                stack.pop()
            elif text.startswith("$(", i):
                stack.append("subst")
                depth.append(0)
                i += 1
            elif c == "`":
                stack.append("backtick")
        else:  # code: unquoted, or inside $( ... ) or backticks
            prev = text[i - 1] if i else "\n"
            if c == "\\":
                i += 1
            elif c == "'":
                stack.append(SINGLE)
            elif c == '"':
                stack.append(DOUBLE)
            elif text.startswith("$'", i):
                stack.append(ANSI)
                i += 1
            elif text.startswith("$(", i):
                stack.append("subst")
                depth.append(0)
                i += 1
            elif c == "`":
                if top == "backtick":
                    stack.pop()
                else:
                    stack.append("backtick")
            elif c == "#" and (prev.isspace() or prev in ";&|()<>"):
                stack.append("comment")
            elif c == "(" and top == "subst":
                depth[-1] += 1
            elif c == ")" and top == "subst":
                if depth[-1]:
                    depth[-1] -= 1
                else:
                    depth.pop()
                    stack.pop()
            elif text.startswith("<<", i) and not text.startswith("<<<", i):
                match = _HEREDOC.match(text, i)
                if match:
                    strip, single, double, bare = match.groups()
                    word = next(w for w in (single, double, bare) if w is not None)
                    literal = single is not None or double is not None or "\\" in word
                    pending.append((word.replace("\\", ""), literal, bool(strip)))
                    i = match.end()
                    continue
            elif c == "\n" and pending:
                i = _heredoc_bodies(text, i + 1, end, pending, found, wanted)
                pending = []
                continue
        i += 1


def _heredoc_bodies(text: str, i: int, end: int, pending: list[tuple[str, bool, bool]],
                    found: dict[int, str], wanted: set[int]) -> int:
    """Classify each pending here-document body from *i*; return where the script resumes."""
    for word, literal, strip in pending:
        body_start, body_end = i, end
        while i < end:
            line_end = text.find("\n", i, end)
            line_end = end if line_end < 0 else line_end
            line = text[i:line_end].rstrip("\r")
            if (line.lstrip("\t") if strip else line) == word:
                body_end, i = i, min(line_end + 1, end)
                break
            i = line_end + 1
        if literal:  # <<'EOF': nothing in the body is expanded
            found.update({s: LITERAL for s in wanted if body_start <= s < body_end})
        else:
            _lex(text, body_start, body_end, [HEREDOC], found, wanted)
    return i


def destination(root: Path, relative: str) -> Path:
    """The path to write a template file to, which must stay inside root."""
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise PersonalizeError([f"{relative}: would be written outside the output directory"])
    return path
