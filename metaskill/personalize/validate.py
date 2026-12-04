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


# .env too: settings.env and prod.env are dotenv files, sourced like .env.
_SHELL_SUFFIXES = frozenset({".sh", ".bash", ".zsh", ".ksh", ".dash", ".ash", ".env"})
# Files a shell reads as code without a #! line: dotenv files (often sourced with `. .env`)
# and shell startup files.
_SHELL_NAMES = frozenset({
    ".env", ".envrc", ".profile", ".bashrc", ".bash_profile", ".bash_login", ".bash_logout",
    ".zshrc", ".zshenv", ".zprofile", ".zlogin", ".zlogout", ".kshrc", ".shrc", ".mkshrc",
})
_SHELLS = re.compile(r"(?:ba|z|k|mk|pdk|da|a|ya|po)?sh(?:[0-9.]+)?")
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


_ENV_ARG_FLAGS = frozenset({"-u", "--unset", "-C", "--chdir", "-P", "-a", "--argv0"})


def _interpreter(first_line: bytes) -> str:
    """The program a #! line runs: the base name of its path, or the program after env."""
    words = first_line[2:].decode("utf-8", "replace").split()
    if not words:
        return ""
    name = PurePosixPath(words[0]).name
    if name == "env":  # #!/usr/bin/env [-S] [-u VAR] [VAR=x] bash
        idx = 1
        while idx < len(words):
            w = words[idx]
            if w == "--":
                idx += 1
                break
            if w in _ENV_ARG_FLAGS:
                idx += 2
            elif w.startswith("-") or _ENV_ASSIGNMENT.match(w):
                idx += 1
            else:
                break
        words = words[idx:]
        name = PurePosixPath(words[0]).name if words else ""
    if name == "busybox":  # #!/bin/busybox sh
        name = PurePosixPath(words[1]).name if len(words) > 1 else ""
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
# Only simple, unambiguous quoting is loosened; anything the lexer does not fully model
# (and all here-documents, which may be fed to a shell) gets UNQUOTED, the strictest rule.
UNQUOTED, SINGLE, ANSI, DOUBLE, LITERAL = (
    "unquoted", "single-quoted", "ansi-quoted", "double-quoted", "literal")

_NAME = r"(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})"
# Unquoted, a word is split on whitespace and globbed, and most punctuation is syntax, so only
# these characters, and $NAME or ${NAME} references, may be in it.
_UNQUOTED_OK = re.compile(rf"(?:[A-Za-z0-9_./:@%+,=-]|\${_NAME})*")
# Inside double quotes only ", \, ` and a $ other than $NAME or ${NAME} are special.
_EXPANDING_BAD = re.compile(rf"[\\`]|\$(?!{_NAME})")
_RULES = {
    UNQUOTED: "unquoted, only letters, digits, . _ - / : @ % + , = and $NAME or ${NAME} "
              "references are allowed; quote the placeholder in the script to allow more",
    DOUBLE: 'inside double quotes, " \\ ` and a $ other than $NAME or ${NAME} are refused',
    SINGLE: "inside single quotes, ' is refused",
    ANSI: "inside $'...' quotes, ' and \\ are refused",
}
_HEREDOC_END_RULE = "would end the here-document early"


def shell_rule_broken(value: str, context: str) -> str | None:
    """Why *value* would run as code or break a script where it stands, or None if it is safe.

    Substitution is literal, so the value becomes part of the script's text. Line breaks
    are refused in every file by the config check, so a value cannot end a comment or a line.
    """
    if context == UNQUOTED:
        bad = _UNQUOTED_OK.fullmatch(value) is None
    elif context == DOUBLE:
        bad = '"' in value or _EXPANDING_BAD.search(value) is not None
    elif context == SINGLE:
        bad = "'" in value
    elif context == ANSI:
        bad = "'" in value or "\\" in value
    else:
        bad = False
    return _RULES[context] if bad else None


# Simple ${NAME} parameter expansion: no operators, quotes, # or nested braces.
_SIMPLE_PARAM = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
# Clean here-document header: << or <<-, optional horizontal whitespace, simple delimiter
# word, followed by whitespace, operator or end of input. Anything fancier (partial quotes
# like <<E'O'F, expansions, arithmetic <<, array subscripts) fails to match and falls back.
_HEREDOC = re.compile(
    r"<<(-?)[ \t]*(?:'([A-Za-z0-9_.-]+)'|\"([A-Za-z0-9_.-]+)\"|\\?([A-Za-z0-9_.-]+))"
    r"(?=[ \t\r\n;&|<>)]|$)"
)
# Broader here-document header scan used only to catch terminator-line completion even when
# the script fell back to the strict rule.
_HEREDOC_ANY = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*([^\s;&|<>()]+)")
# Unquoted word token (never contains {, so it cannot skip over {{config.<key>}}).
_WORD = re.compile(r"[A-Za-z0-9_./+-]+")
_SHELL_C_FLAG = re.compile(r"-(?:[A-Za-z]*c[A-Za-z]*|-command)(?=[ \t\r\n;&|<>)'\"${]|$)")
_PIPE_WRAPPERS = frozenset({"env", "sudo", "command", "exec", "nohup", "nice", "time", "busybox"})
_WORD_BEFORE = " \t\n;|&()"
_WORD_AFTER = " \t\r\n;|&()<>"


def placeholder_contexts(text: str, starts: list[int]) -> list[str]:
    """The quoting context of a shell script at each of *starts* (placeholder offsets).

    A small fail-closed lexer for quotes, $'...', simple ${NAME}, backslash escapes, comments,
    $( ... ) and clean here-documents. If the script uses syntax the lexer does not fully model
    (such as case, complex ${...}, arithmetic, [[ ]], backticks, unclosed quotes or an
    unterminated here-document) or evaluates strings as shell code (eval, sh -c, piping into a
    shell), every placeholder falls back to UNQUOTED, the strictest rule. Here-document bodies
    also get UNQUOTED, because they may be fed to a shell.
    """
    found, _ = _analyze_shell(text, set(starts))
    if found is None:
        return [UNQUOTED] * len(starts)
    return [found.get(start, UNQUOTED) for start in starts]


def shell_script_problems(
    path: str, text: str, values: dict[str, str], matches: list[re.Match[str]]
) -> set[tuple[str, str, str]]:
    """(field, file, rule) for each value that would run as code or end a here-document early."""
    starts = [m.start() for m in matches]
    found, heredocs = _analyze_shell(text, set(starts))
    contexts = ([UNQUOTED] * len(starts) if found is None
                else [found.get(start, UNQUOTED) for start in starts])
    problems: set[tuple[str, str, str]] = set()
    for match, context in zip(matches, contexts):
        key = match.group(1)
        rule = shell_rule_broken(values[key], context)
        if rule:
            problems.add((key, path, rule))
    problems |= _heredoc_terminator_problems(path, text, values, matches, found, heredocs)
    return problems


def _analyze_shell(
    text: str, wanted: set[int]
) -> tuple[dict[int, str] | None, list[tuple[int, int, str, bool]]]:
    """Lex *text* strictly. Return (contexts, heredocs), or (None, []) on any unmodeled syntax."""
    found: dict[int, str] = {}
    heredocs: list[tuple[int, int, str, bool]] = []
    stack: list[str] = [UNQUOTED]
    depth: list[int] = [0]  # unmatched ( in each code frame (top-level and each open $( ... ))
    shell_cmd: list[bool] = [False]  # whether current simple command invokes a shell
    after_pipe = False
    pending: list[tuple[str, bool]] = []  # here-documents whose body starts after the next \n
    i, end = 0, len(text)

    while i < end:
        top = stack[-1]
        if i in wanted:
            found[i] = (LITERAL if top == "comment"
                        else UNQUOTED if top == "subst" else top)
        c = text[i]

        if top == "comment":
            if c == "\n":
                stack.pop()
                continue
            i += 1
            continue

        if top == SINGLE:
            if c == "\n" and pending:
                return None, []
            if c == "'":
                stack.pop()
            i += 1
            continue

        if top == ANSI:
            if c == "\n" and pending:
                return None, []
            if c == "\\":  # dash and bash disagree on \' inside $'...'
                return None, []
            if c == "'":
                stack.pop()
            i += 1
            continue

        if top == DOUBLE:
            if c == "\n" and pending:
                return None, []
            if c == "\\":
                if i + 1 >= end:
                    return None, []
                if text[i + 1] == "\n" or text.startswith("\\\r\n", i):
                    if pending or (i > 0 and text[i - 1] == "$"):
                        return None, []
                    i += 3 if text.startswith("\\\r\n", i) else 2
                    continue
                i += 2
                continue
            if c == '"':
                stack.pop()
                i += 1
                continue
            if c == "`":
                return None, []
            if c == "$":
                if text.startswith("$((", i) or text.startswith("$[", i):
                    return None, []
                if text.startswith("$(", i):
                    if pending:
                        return None, []
                    stack.append("subst")
                    depth.append(0)
                    shell_cmd.append(False)
                    i += 2
                    continue
                if text.startswith("${", i):
                    match = _SIMPLE_PARAM.match(text, i)
                    if not match:
                        return None, []
                    i = match.end()
                    continue
            i += 1
            continue

        # Code state: UNQUOTED or inside $( ... )
        prev = text[i - 1] if i else "\n"
        if c == "\\":
            if i + 1 >= end:
                return None, []
            if text[i + 1] == "\n" or text.startswith("\\\r\n", i):
                if pending or prev not in " \t\n":
                    return None, []
                i += 3 if text.startswith("\\\r\n", i) else 2
                continue
            i += 2
            continue
        if c == "'":
            if after_pipe and prev in " \t\n|":
                return None, []
            stack.append(SINGLE)
            i += 1
            continue
        if c == '"':
            if after_pipe and prev in " \t\n|":
                return None, []
            stack.append(DOUBLE)
            i += 1
            continue
        if c == "`":
            return None, []
        if c == "$":
            if (text.startswith("$((", i) or text.startswith("$[", i)
                    or text.startswith('$"', i)):
                return None, []
            if text.startswith("$'", i):
                if after_pipe and prev in " \t\n|":
                    return None, []
                stack.append(ANSI)
                i += 2
                continue
            if text.startswith("$(", i):
                if pending:
                    return None, []
                stack.append("subst")
                depth.append(0)
                shell_cmd.append(False)
                i += 2
                continue
            if text.startswith("${", i):
                match = _SIMPLE_PARAM.match(text, i)
                if not match:
                    return None, []
                i = match.end()
                continue
            i += 1
            continue
        if c == "#":
            if prev in " \t\n;|" or (prev == "&" and not (i >= 2 and text[i - 2] in "<>")):
                stack.append("comment")
                i += 1
                continue
            if prev in "()<>" or (prev == "&" and i >= 2 and text[i - 2] in "<>"):
                return None, []
            i += 1
            continue
        if (text.startswith("((", i) or text.startswith("[[", i) or text.startswith(";;", i)
                or text.startswith("<(", i) or text.startswith(">(", i)):
            return None, []
        if c == "(":
            if pending:
                return None, []
            depth[-1] += 1
            i += 1
            continue
        if c == ")":
            if pending:
                return None, []
            if depth[-1]:
                depth[-1] -= 1
            elif top == "subst":
                depth.pop()
                shell_cmd.pop()
                stack.pop()
            else:
                return None, []
            i += 1
            continue
        if text.startswith("<<<", i):
            if text.startswith("<<<<", i) or shell_cmd[-1]:
                return None, []
            i += 3
            continue
        if text.startswith("<<", i):
            match = _HEREDOC.match(text, i)
            if not match or any(match.start() <= s < match.end() for s in wanted):
                return None, []
            strip, single, double, bare = match.groups()
            word = next(w for w in (single, double, bare) if w is not None)
            pending.append((word, bool(strip)))
            i = match.end()
            continue
        if c == "\n":
            shell_cmd[-1] = False
            if pending:
                i = _heredoc_bodies(text, i + 1, end, pending, found, wanted, heredocs)
                if i < 0:
                    return None, []
                pending = []
                continue
            i += 1
            continue
        if c == "|":
            if text.startswith("||", i):
                shell_cmd[-1] = False
                after_pipe = False
                i += 2
            elif prev == ">":  # >| noclobber redirect, not a pipe
                i += 1
            else:
                shell_cmd[-1] = False
                after_pipe = True
                i += 2 if text.startswith("|&", i) else 1
            continue
        if c == ";":
            shell_cmd[-1] = False
            after_pipe = False
            i += 1
            continue
        if c == "&":
            if text.startswith("&&", i):
                shell_cmd[-1] = False
                after_pipe = False
                i += 2
            elif text.startswith("&>", i):
                i += 2
            elif prev in "<>":  # <& or >& redirect
                i += 1
            else:
                shell_cmd[-1] = False
                after_pipe = False
                i += 1
            continue

        if prev in _WORD_BEFORE:
            if shell_cmd[-1] and c == "-" and _SHELL_C_FLAG.match(text, i):
                return None, []
            word_match = _WORD.match(text, i)
            if word_match:
                word = word_match.group(0)
                after = word_match.end()
                if after == end or text[after] in _WORD_AFTER:
                    if word in ("case", "eval", "trap"):
                        return None, []
                    base = PurePosixPath(word).name
                    if _SHELLS.fullmatch(base):
                        if after_pipe:
                            return None, []
                        shell_cmd[-1] = True
                        after_pipe = False
                    elif after_pipe and not word.startswith("-") and base not in _PIPE_WRAPPERS:
                        after_pipe = False
                i = after
                continue
        i += 1

    if stack != [UNQUOTED] or depth != [0] or pending:
        return None, []
    return found, heredocs


def _heredoc_bodies(
    text: str,
    i: int,
    end: int,
    pending: list[tuple[str, bool]],
    found: dict[int, str],
    wanted: set[int],
    heredocs: list[tuple[int, int, str, bool]],
) -> int:
    """Consume each pending here-document body from *i*; return next offset or -1 if unterminated."""
    for word, strip in pending:
        body_start = i
        body_end = -1
        while i < end:
            line_end = text.find("\n", i, end)
            line_end = end if line_end < 0 else line_end
            line = text[i:line_end].rstrip("\r")
            if (line.lstrip("\t") if strip else line) == word:
                body_end, i = i, min(line_end + 1, end)
                break
            i = line_end + 1
        if body_end < 0:  # terminator was never found
            return -1
        heredocs.append((body_start, body_end, word, strip))
        # Every here-document gets the strictest rule (e.g. bash <<'EOF' executes its body).
        found.update({s: UNQUOTED for s in wanted if body_start <= s < body_end})
    return i


def _heredoc_terminator_problems(
    path: str,
    text: str,
    values: dict[str, str],
    matches: list[re.Match[str]],
    found: dict[int, str] | None,
    heredocs: list[tuple[int, int, str, bool]],
) -> set[tuple[str, str, str]]:
    """Refuse values that make a line inside a here-document match its terminator."""
    if not matches:
        return set()
    problems: set[tuple[str, str, str]] = set()
    if found is not None:
        regions = heredocs
    else:
        # Lexer fell back to strict mode; still check every <<WORD header against its body.
        regions = []
        for hm in _HEREDOC_ANY.finditer(text):
            word = hm.group(2).replace("'", "").replace('"', "").replace("\\", "")
            strip = bool(hm.group(1))
            if word:
                nl = text.find("\n", hm.end())
                if nl >= 0:
                    body_start = nl + 1
                    pos, body_end = body_start, len(text)
                    while pos < len(text):
                        le = text.find("\n", pos)
                        le = len(text) if le < 0 else le
                        line = text[pos:le].rstrip("\r")
                        if (line.lstrip("\t") if strip else line) == word:
                            body_end = pos
                            break
                        pos = le + 1
                    regions.append((body_start, body_end, word, strip))

    for body_start, body_end, word, strip in regions:
        body_matches = [m for m in matches if body_start <= m.start() and m.end() <= body_end]
        if not body_matches:
            continue
        pos = body_start
        while pos < body_end:
            line_end = text.find("\n", pos, body_end)
            line_end = body_end if line_end < 0 else line_end
            line_matches = [m for m in body_matches if pos <= m.start() and m.end() <= line_end]
            if line_matches:
                parts: list[str] = []
                cursor = pos
                for m in line_matches:
                    parts.append(text[cursor:m.start()])
                    parts.append(values[m.group(1)])
                    cursor = m.end()
                parts.append(text[cursor:line_end])
                rendered = "".join(parts).rstrip("\r")
                if (rendered.lstrip("\t") if strip else rendered) == word:
                    for m in line_matches:
                        problems.add((m.group(1), path, _HEREDOC_END_RULE))
            pos = line_end + 1
    return problems


def destination(root: Path, relative: str) -> Path:
    """The path to write a template file to, which must stay inside root."""
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise PersonalizeError([f"{relative}: would be written outside the output directory"])
    return path
