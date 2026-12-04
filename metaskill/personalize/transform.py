"""Literal placeholder substitution (design.md, section 4 step 3)."""

from __future__ import annotations

import bisect
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from xml.sax.saxutils import escape as xml_escape

from ..generalize.config import PLACEHOLDER_PATTERN

_PY_PREFIXES = frozenset({"r", "u", "b", "f", "fr", "rf", "br", "rb"})
_JS_SUFFIXES = frozenset({".js", ".ts", ".mjs", ".cjs"})
_JS_REGEX_BEFORE = frozenset("(=[,;:!&|?{}\n")
_JS_REGEX_KEYWORDS = frozenset({
    "return", "throw", "case", "typeof", "void", "delete", "in", "of", "await", "yield",
})
_STRING_RAW = re.compile(r"(?<![A-Za-z0-9_$])String\s*\.\s*raw\s*$")


@dataclass
class Substitution:
    text: str
    resolved: Counter = field(default_factory=Counter)  # key -> occurrences replaced
    unresolved: list[tuple[str, int]] = field(default_factory=list)  # (key, 1-based line)


def _json_string_spans(text: str) -> list[tuple[int, int, str, str]]:
    spans: list[tuple[int, int, str, str]] = []
    i, end = 0, len(text)
    while i < end:
        if text[i] != '"':
            i += 1
            continue
        start = i + 1
        i = start
        while i < end:
            c = text[i]
            if c == "\\":
                i += 2
            elif c == '"':
                spans.append((start, i, "json", '"'))
                i += 1
                break
            else:
                i += 1
    return spans


def _python_string_spans(text: str) -> list[tuple[int, int, str, str]]:
    spans: list[tuple[int, int, str, str]] = []
    i, end = 0, len(text)
    while i < end:
        c = text[i]
        if c == "#":
            nl = text.find("\n", i)
            i = end if nl < 0 else nl + 1
            continue
        if c.isalpha() or c == "_":
            j = i + 1
            while j < end and (text[j].isalnum() or text[j] == "_"):
                j += 1
            prefix = text[i:j].lower()
            if j < end and text[j] in ('"', "'") and prefix in _PY_PREFIXES:
                quote = text[j]
                is_raw = "r" in prefix
                is_f = "f" in prefix
                i = j
            else:
                i = j
                continue
        elif c in ('"', "'"):
            quote = c
            is_raw = False
            is_f = False
        else:
            i += 1
            continue

        triple = text.startswith(quote * 3, i)
        start = i + (3 if triple else 1)
        i = start
        if is_f:
            kind = "py_fstring_raw" if is_raw else "py_fstring"
        else:
            kind = "raw" if is_raw else ("py_triple" if triple else "py")
        while i < end:
            ch = text[i]
            if ch == "\\":
                i += 3 if text.startswith("\\\r\n", i) else 2
                continue
            if triple:
                if text.startswith(quote * 3, i):
                    spans.append((start, i, kind, quote))
                    i += 3
                    break
                i += 1
            else:
                if ch == "\n":
                    break
                if ch == quote:
                    spans.append((start, i, kind, quote))
                    i += 1
                    break
                i += 1
    return spans


def _is_js_regex_start(text: str, slash_idx: int) -> bool:
    j = slash_idx - 1
    while j >= 0 and text[j] in " \t":
        j -= 1
    if j < 0 or text[j] in _JS_REGEX_BEFORE:
        return True
    if text[j].isalnum() or text[j] in "_$":
        k = j
        while k >= 0 and (text[k].isalnum() or text[k] in "_$"):
            k -= 1
        return text[k + 1:j + 1] in _JS_REGEX_KEYWORDS
    return False


def _scan_js_regex_end(text: str, slash_idx: int) -> int | None:
    i, end = slash_idx + 1, len(text)
    in_class = False
    while i < end:
        ch = text[i]
        if ch in "\r\n":
            return None
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            in_class = True
        elif ch == "]" and in_class:
            in_class = False
        elif ch == "/" and not in_class:
            return i + 1
        i += 1
    return None


def _js_string_spans(text: str) -> list[tuple[int, int, str, str]]:
    spans: list[tuple[int, int, str, str]] = []
    i, end = 0, len(text)
    while i < end:
        c = text[i]
        if c == "/":
            if text.startswith("//", i):
                nl = text.find("\n", i)
                i = end if nl < 0 else nl + 1
                continue
            if text.startswith("/*", i):
                close = text.find("*/", i + 2)
                i = end if close < 0 else close + 2
                continue
            if _is_js_regex_start(text, i):
                regex_end = _scan_js_regex_end(text, i)
                if regex_end is not None:
                    i = regex_end
                    continue
            i += 1
            continue
        if c in ('"', "'"):
            quote = c
            start = i + 1
            i = start
            while i < end:
                ch = text[i]
                if ch == "\\":
                    i += 3 if text.startswith("\\\r\n", i) else 2
                    continue
                if ch == "\n":
                    break
                if ch == quote:
                    spans.append((start, i, "js", quote))
                    i += 1
                    break
                i += 1
            continue
        if c == "`":
            is_raw = _STRING_RAW.search(text, max(0, i - 32), i) is not None
            kind = "raw" if is_raw else "js_template"
            start = i + 1
            i = start
            while i < end:
                ch = text[i]
                if ch == "\\":
                    i += 3 if text.startswith("\\\r\n", i) else 2
                    continue
                if ch == "`":
                    spans.append((start, i, kind, "`"))
                    i += 1
                    break
                i += 1
            continue
        i += 1
    return spans


_XML_RAW = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>", re.DOTALL)


def _xml_spans(text: str) -> list[tuple[int, int, str, str]]:
    """The XML file in spans: markup and text, where a value is escaped; CDATA, where it is
    written as it is (only a `]]>` in it is split, so the section does not end early); and
    comments, where it is written as it is."""
    spans, at = [], 0
    for m in _XML_RAW.finditer(text):
        if m.start() > at:
            spans.append((at, m.start(), "xml", ""))
        spans.append((m.start(), m.end(), "xml_cdata" if m[0].startswith("<![") else "raw", ""))
        at = m.end()
    if at < len(text):
        spans.append((at, len(text), "xml", ""))
    return spans


def _string_spans(text: str, path: str) -> list[tuple[int, int, str, str]]:
    if not path:
        return []
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".json":
        return _json_string_spans(text)
    if suffix == ".xml":  # a password with & or < would leave the file invalid
        return _xml_spans(text)
    if suffix == ".py":
        return _python_string_spans(text)
    if suffix in _JS_SUFFIXES:
        return _js_string_spans(text)
    if not suffix and text.startswith("#!"):
        shebang = text.split("\n", 1)[0]
        if "python" in shebang:
            return _python_string_spans(text)
        if "node" in shebang:
            return _js_string_spans(text)
    return []


def _escape_for_span(value: str, kind: str, quote: str) -> str:
    if kind == "raw":
        return value
    if kind == "json":
        return json.dumps(value, ensure_ascii=False)[1:-1]
    if kind == "xml":  # element text or an attribute in either quote
        return xml_escape(value, {'"': "&quot;", "'": "&apos;"})
    if kind == "xml_cdata":  # ends this section and opens another around the ">"
        return value.replace("]]>", "]]]]><![CDATA[>")
    if kind in ("py", "py_triple", "js"):
        return value.replace("\\", "\\\\").replace(quote, "\\" + quote)
    if kind == "py_fstring_raw":
        return value.replace("{", "{{").replace("}", "}}")
    if kind == "py_fstring":
        return (value.replace("\\", "\\\\").replace(quote, "\\" + quote)
                .replace("{", "{{").replace("}", "}}"))
    if kind == "js_template":
        return value.replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${")
    return value


def substitute(text: str, values: dict[str, str], path: str = "") -> Substitution:
    """Replace each {{config.<key>}} that has a value with that value, escaping string literals
    in JSON, Python (non-raw), and JS/TS files so backslashes and quotes remain valid syntax.

    The replacement is a function, so a value is never read as a regex template, and the
    scan is one pass over the template, so placeholder text inside a value is not expanded.
    Placeholders without a value are left unchanged and listed with their line.
    """
    result = Substitution(text)
    spans = _string_spans(text, path)
    starts = [s[0] for s in spans]
    line, scanned = 1, 0

    def replace(match):
        nonlocal line, scanned
        key = match.group(1)
        if key in values:
            result.resolved[key] += 1
            value = values[key]
            if spans:
                idx = bisect.bisect_right(starts, match.start()) - 1
                if idx >= 0:
                    span_start, span_end, kind, quote = spans[idx]
                    if span_start <= match.start() and match.end() <= span_end:
                        return _escape_for_span(value, kind, quote)
            return value
        line += text.count("\n", scanned, match.start())
        scanned = match.start()
        result.unresolved.append((key, line))
        return match.group(0)

    result.text = PLACEHOLDER_PATTERN.sub(replace, text)
    return result
