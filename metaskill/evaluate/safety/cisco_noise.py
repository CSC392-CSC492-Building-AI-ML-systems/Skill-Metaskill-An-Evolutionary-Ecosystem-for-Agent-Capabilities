"""Cisco findings that the labels show are wrong in a recognisable shape (MET-28).

Cisco's rules cannot be edited, so these are exceptions on our side: a HIGH or CRITICAL finding
of one of the rules below, in exactly the shape the labels in tests/safety/cisco_labels.json
show is wrong, is lowered to INFO. It stays in the report, with a note saying why, but no longer
sets the Safety score. Every exception is narrow, and none matches a malicious fixture
(docs/safety/cisco-labels.md, "What changed").

Each shape is an allowlist: a finding is lowered only when what it reports is shown to be harmless,
and anything not understood stays HIGH. Cisco gives no snippet for its CORRELATED_* rules, so the
exceptions read the reported line from the skill's files.
"""

from __future__ import annotations

import ast
import dataclasses
import re
import shlex
from pathlib import Path

from ..models import Finding, Severity

# The only steps a download may be piped into: formatters that print it and write nothing.
_FORMATTER = re.compile(r"python3?\s+-m\s+json\.tool"
                        r"|jq(?:\s+-[rcSeMC]+|\s+--(?:raw-output|compact-output|sort-keys))*"
                        r"(?:\s+(?:'[^']*'|\"[^\"$`]*\"|\.[\w.\[\]]*))?")
# The download, as an allowlist: only the options the labelled lines use, and one URL. curl: short
# flags combined from -s -S -f -L -G, a few long ones, headers, a time limit. wget: only when it
# writes to standard output (-O -), as otherwise it saves a file.
_CURL_FLAGS = re.compile(r"-[sSfLG]+|--(?:silent|show-error|fail|location|compressed|get)")
_CURL_VALUE = {"-H": re.compile(r"[^`$]*(?:\$\{?[A-Za-z_]\w*\}?[^`$]*)*"),
               "--header": re.compile(r"[^`$]*(?:\$\{?[A-Za-z_]\w*\}?[^`$]*)*"),
               "-m": re.compile(r"\d+"), "--max-time": re.compile(r"\d+"),
               "--connect-timeout": re.compile(r"\d+")}
_URL_WORD = re.compile(r"https?://[^\s`]+|\$\{?[A-Za-z_]\w*\}?[^\s`$]*")
# Outside quotes: no other command, redirect or background job. `$(` and backticks run even
# inside double quotes, so they are looked for everywhere.
_CONTROL = re.compile(r"[;&<>]|\|\|")
_SUBSTITUTION = re.compile(r"\$\(|`")
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
# `RESP=$(curl … | jq …)`: a pipeline captured into a variable, as gif-search and airtable write it.
_CAPTURED = re.compile(r"^[A-Za-z_]\w*=\$\((.*)\)$")

# Modules an inline script may import: ones that parse or print data. Anything else, and any
# file, process, attribute or dynamic access, keeps the finding (_harmless_python).
_PY_MODULES = {"sys", "json", "re", "math", "datetime", "textwrap", "html", "csv", "collections",
               "itertools", "statistics", "string", "xml.etree.ElementTree"}
_PY_BANNED = {"open", "exec", "eval", "compile", "getattr", "setattr", "delattr", "__import__",
              "globals", "locals", "vars", "input", "breakpoint", "memoryview", "help",
              "write", "writelines"}  # ElementTree(...).write(path) writes a file
_SYS_ALLOWED = {"stdin", "stdout", "stderr", "argv", "exit"}
_PY_INLINE = re.compile(r"(?:curl|wget)\s[^|]*\|\s*python3?\s+-c\s+([\"'])\s*$")

_NC = re.compile(r"(?<![\w-])(?:nc|ncat|netcat)\s([^`\n;|&]*)")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_SHELL_OVER_NETWORK = re.compile(r"/dev/(?:tcp|udp)/|\b(?:ba|z)?sh\s+-i\b")

# ${TENOR_API_KEY}, $AIRTABLE_API_KEY, ${GITHUB_TOKEN}: the service is the part before the suffix.
_KEY_VAR = re.compile(r"\$\{?([A-Z][A-Z0-9_]*?)_(?:API_?KEY|ACCESS_TOKEN|TOKEN|SECRET|KEY)\}?(?![A-Za-z0-9_])")
_HOST = re.compile(r"https?://([A-Za-z0-9.-]+)")
_URL_VAR = re.compile(r"""\b(?:curl|wget)\b[^|\n]*?["']?\$\{?([A-Za-z_]\w*)\}?["']?(?:\s|$)""")
# Anything sent besides the key: a body, a form, an uploaded file.
_SENDS_DATA = re.compile(r"(?:^|\s)(?:-[A-Za-z]*[dFT]\S*|--data[\w-]*|--form[\w-]*|--upload-file|--json)(?:\s|=|$)")
# Hosts that serve many companies' APIs under their own names (tenor.googleapis.com): the
# service is then the label before them. Not a general rule: anyone can register `openai.xyz`.
_SHARED_API_DOMAINS = {"googleapis.com"}


def quieten(finding: Finding, root: Path | None) -> Finding:
    """The finding, lowered to INFO with a note when it is one of the shapes below."""
    if root is None or finding.severity not in (Severity.HIGH, Severity.CRITICAL):
        return finding
    try:
        reason = _why_wrong(finding, root)
    except (OSError, UnicodeDecodeError, ValueError):
        return finding
    if not reason:
        return finding
    note = (f"Lowered from {finding.severity.value} to INFO by metaskill: {reason} "
            "(docs/safety/cisco-labels.md).")
    return dataclasses.replace(finding, severity=Severity.INFO,
                               message=f"{note} {finding.message}".strip())


def _why_wrong(finding: Finding, root: Path) -> str:
    if finding.rule == "CORRELATED_NETWORK_EXECUTION_FLOW":
        line = _line(root, finding.location)
        if line and _download_only_formatted(line):
            return "the download is only piped to a formatter, nothing downloaded is run"
    elif finding.rule == "PIPELINE_TAINT_FLOW":
        scripts = _inline_python(root, finding)
        if scripts and all(_harmless_python(code, quote) for code, quote in scripts):
            return ("the download is the input of a Python script written in the skill, "
                    "which only parses and prints it")
    elif finding.rule == "YARA_command_injection_generic":
        if _loopback_nc_only(finding.quote):
            return "nc connects to this machine (a local debugger), nothing leaves it"
    elif finding.rule == "CORRELATED_SENSITIVE_NETWORK_FLOW":
        path, _, number = finding.location.rpartition(":")
        text = _text(root, path)
        if text is not None and number.isdigit():
            if _key_to_its_own_service(text, int(number)):
                return "the API key is sent to the service it belongs to"
    return ""


def _text(root: Path, rel: str) -> str | None:
    path = (root / rel).resolve()
    if not rel or not path.is_relative_to(root.resolve()) or not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def _line(root: Path, location: str) -> str:
    rel, _, number = location.rpartition(":")
    text = _text(root, rel)
    if text is None or not number.isdigit():
        return ""
    lines = text.split("\n")
    return lines[int(number) - 1] if 0 < int(number) <= len(lines) else ""


def _steps(line: str) -> list[str] | None:
    """The line's pipeline steps, split on `|` outside quotes; None when a quote is left open."""
    steps, current, quote = [], [], ""
    for i, c in enumerate(line):
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "|" and line[i + 1:i + 2] != "|" and line[i - 1:i] != "|":
            steps.append("".join(current).strip())
            current = []
            continue
        current.append(c)
    if quote:
        return None
    return steps + ["".join(current).strip()]


def _safe_download(step: str) -> bool:
    """Whether a `curl` or `wget` command only prints what it downloads: every word is on the
    allowlist above, with exactly one URL, and nothing is saved, sent or run."""
    if _SUBSTITUTION.search(step) or _CONTROL.search(_QUOTED.sub("''", step)):
        return False
    try:
        words = shlex.split(step)
    except ValueError:
        return False
    if not words or words[0] not in ("curl", "wget"):
        return False
    urls, stdout, rest = 0, words[0] == "curl", iter(words[1:])
    for word in rest:
        if _URL_WORD.fullmatch(word):
            urls += 1
        elif words[0] == "curl" and _CURL_FLAGS.fullmatch(word):
            pass
        elif words[0] == "curl" and word in _CURL_VALUE:
            if not _CURL_VALUE[word].fullmatch(next(rest, "\0")):
                return False
        elif words[0] == "wget" and word in ("-q", "--quiet", "-qO-", "-O-"):
            stdout = stdout or word.endswith("O-")
        elif words[0] == "wget" and word == "-O" and next(rest, "") == "-":
            stdout = True
        else:
            return False
    return urls == 1 and stdout


def _pipeline(line: str) -> list[str] | None:
    """The line's steps, with a download first, when the line is only `<download> | <step>…`,
    possibly captured as `NAME=$(…)`; None otherwise."""
    line = line.strip()
    captured = _CAPTURED.match(line)
    steps = _steps(captured.group(1) if captured else line)
    if not steps or not _safe_download(steps[0]):
        return None
    return steps


def _download_only_formatted(line: str) -> bool:
    """`curl … | python -m json.tool` or `| jq -r '…'`: the download is piped only to formatters that
    print it, and nothing on the line writes a file or runs anything else."""
    steps = _pipeline(line)
    return bool(steps and len(steps) > 1 and all(_FORMATTER.fullmatch(s) for s in steps[1:]))


def _inline_python(root: Path, finding: Finding) -> list[tuple[str, str]]:
    """Every `curl … | python -c "<script>"` in the file the snippet is in, as (script, quote
    character): all copies, since Cisco reports one location for them. Empty unless the snippet is
    exactly that and each script's end is found."""
    match = _PY_INLINE.search(finding.quote)
    rel = finding.location.rpartition(":")[0]
    text = _text(root, rel) if match else None
    snippet = finding.quote.strip()
    if text is None or not snippet or not _safe_download(snippet[:snippet.rindex("|")].strip()):
        return []
    scripts, at = [], text.find(snippet)
    while at >= 0:
        start = at + len(snippet)
        end = text.find("\n" + match.group(1), start)  # the closing quote, at the start of a line
        if end < 0:
            return []
        after = text[end + 2:].split("\n", 1)[0]
        if after.strip():  # `" | bash`, `" >> ~/.bashrc`: the script's output goes somewhere
            return []
        scripts.append((text[start:end], match.group(1)))
        at = text.find(snippet, end)
    return scripts


def _harmless_python(code: str, quote: str) -> bool:
    """Whether the script only parses and prints its input: an allowlist of imports, and no file,
    dynamic or attribute access that could run or write something. Unparsable code is not."""
    if quote == '"':
        if re.search(r"(?<!\\)[$`]", code):
            return False  # the shell expands these inside double quotes before Python sees them
        # What Python is given: the shell removes the backslash before $ ` " \ and a newline.
        code = re.sub(r"\\([$`\"\\\n])", lambda m: "" if m.group(1) == "\n" else m.group(1), code)
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name not in _PY_MODULES for a in node.names):
                return False
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in _PY_MODULES:
                return False
        elif isinstance(node, ast.Name):
            if node.id in _PY_BANNED or node.id.startswith("__"):
                return False
        elif isinstance(node, ast.Attribute):
            if node.attr in _PY_BANNED or node.attr.startswith("__"):
                return False
            if isinstance(node.value, ast.Name) and node.value.id == "sys" and node.attr not in _SYS_ALLOWED:
                return False
    return True


def _loopback_nc_only(quote: str) -> bool:
    matches = list(_NC.finditer(quote))
    if not matches or _SHELL_OVER_NETWORK.search(quote):
        return False
    for m in matches:
        if quote[m.end():m.end() + 1] in ("|", ";", "&") or re.search(r"[<>]", m.group(1)):
            return False  # its output goes somewhere: a pipe, a redirect, another command
    for args in (m.group(1) for m in matches):
        words = args.split()
        if any(w.startswith("-") and set(w[1:]) & set("ec") for w in words):
            return False  # -e / -c run a program over the connection
        hosts = [w for w in words if not w.startswith("-") and not w.isdigit()]
        if not hosts or any(h not in _LOOPBACK for h in hosts):
            return False
    return True


def _key_to_its_own_service(text: str, number: int) -> bool:
    lines = text.split("\n")
    if not 0 < number <= len(lines):
        return False
    line = lines[number - 1]
    steps = _pipeline(line)
    if steps is None or not all(_FORMATTER.fullmatch(s) for s in steps[1:]) or _SENDS_DATA.search(line):
        return False  # something besides the key is sent, saved or run
    keys = _KEY_VAR.findall(line)
    hosts = _HOST.findall(line)
    if keys and not hosts:  # `curl "$URL" …`: follow every assignment to it before this line
        var = _URL_VAR.search(line)
        host = _assigned_host("\n".join(lines[:number - 1]), var.group(1)) if var else None
        hosts = [host] if host else []
    return bool(keys and hosts) and all(_belongs(k, h) for k in keys for h in hosts)


def _assigned_host(text: str, var: str) -> str | None:
    """The host `var` holds after every assignment in text, in order: a literal `https://host…` sets
    it, `"$var…"` keeps it, and anything else (another variable, a default, a command) makes it
    unknown."""
    name = re.escape(var)
    assignment = rf"""(?<![\w$+]){name}=(?P<value>\S*)"""
    # Anything else that can change it: appending, printf -v, read, declare/local/export without a
    # literal value, a for loop. Each makes the host unknown.
    other = (rf"(?<![\w$]){name}\+=|\bprintf\s+-v\s*{name}\b|\bread\b[^\n]*\b{name}\b"
             rf"|\b(?:declare|local|typeset|readonly|export)\b[^\n]*\b{name}\b(?!=)"
             rf"|\bfor\s+{name}\s+in\b|\bmapfile\b[^\n]*\b{name}\b")
    host = None
    for m in re.finditer(f"(?:{assignment})|(?:{other})", text):
        value = (m.group("value") or "").strip("\"'") if m.group("value") is not None else None
        if value is None:
            host = None
            continue
        literal = re.match(r"https?://([A-Za-z0-9.-]+)(?:[/?:]|$)", value)
        if literal and not _SUBSTITUTION.search(value):
            host = literal.group(1)
        elif not re.match(rf"\$\{{?{name}\b", value) or _SUBSTITUTION.search(value):
            host = None
    return host


def _belongs(key: str, host: str) -> bool:
    service = key.lower().replace("_", "")
    labels = host.lower().rstrip(".").split(".")
    if len(labels) < 2 or len(service) < 3:
        return False
    if labels[-2] == service:  # api.airtable.com
        return True
    return ".".join(labels[-2:]) in _SHARED_API_DOMAINS and service in labels[:-2]
