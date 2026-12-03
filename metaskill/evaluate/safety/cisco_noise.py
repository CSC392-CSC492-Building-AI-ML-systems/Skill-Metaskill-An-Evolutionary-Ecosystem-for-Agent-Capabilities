"""Cisco findings that the labels show are wrong in a recognisable shape (MET-28).

Cisco's rules cannot be edited, so these are exceptions on our side: a HIGH or CRITICAL finding
of one of the rules below, in exactly the shape the labels in tests/safety/cisco_labels.json
show is wrong, is lowered to INFO. It stays in the report, with a note saying why, but no longer
sets the Safety score. Every exception is narrow, and none matches a malicious fixture
(docs/safety/cisco-labels.md, "What changed").

Cisco gives no snippet for its CORRELATED_* rules, so the exceptions read the reported line from
the skill's files.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

from ..models import Finding, Severity

# A step a download may be piped into that only shows or filters it, never runs it.
_FORMATTERS = re.compile(
    r"(?:python3?\s+-m\s+json\.tool|jq|head|tail|less|more|wc|sort|uniq|grep|cat)(?:\s|$)")
_DOWNLOAD = re.compile(r"(?:^|[\s($])(?:curl|wget)\s")
# What a pipeline's last steps may not contain: another command, a substitution, a redirect
# into something run.
_CHAINS = re.compile(r"[;&`]|\$\(|>\s*\(")

# Python that runs what it is given, or starts another program.
_PY_RUNS = re.compile(r"\b(?:exec|eval|compile|__import__|subprocess|system|popen|spawn|pickle|"
                      r"marshal|runpy|importlib|ctypes)\b")
_PY_INLINE = re.compile(r"(?:curl|wget)\s[^|]*\|\s*python3?\s+-c\s+([\"'])\s*$")

_NC = re.compile(r"(?<![\w-])(?:nc|ncat|netcat)\s([^`\n;|&]*)")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_SHELL_OVER_NETWORK = re.compile(r"/dev/(?:tcp|udp)/|\b(?:ba|z)?sh\s+-i\b")

# ${TENOR_API_KEY}, $AIRTABLE_API_KEY, ${GITHUB_TOKEN}: the service is the part before the suffix.
_KEY_VAR = re.compile(r"\$\{?([A-Z][A-Z0-9_]*?)_(?:API_?KEY|ACCESS_TOKEN|TOKEN|SECRET|KEY)\}?(?![A-Za-z0-9_])")
_HOST = re.compile(r"https?://([A-Za-z0-9.-]+)")
_URL_VAR = re.compile(r"""\b(?:curl|wget)\b[^|\n]*?["']?\$\{?([A-Za-z_]\w*)\}?["']?(?:\s|$)""")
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
        script = _inline_python(root, finding)
        if script is not None and not _PY_RUNS.search(script):
            return ("the download is the input of a Python script written in the skill, "
                    "which runs nothing it is given")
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


def _download_only_formatted(line: str) -> bool:
    """`curl … | python -m json.tool` or `| jq …`: every step after the download formats it."""
    steps = [s.strip() for s in re.split(r"(?<!\|)\|(?!\|)", line)]
    first = next((i for i, s in enumerate(steps) if _DOWNLOAD.search(" " + s)), None)
    if first is None or first == len(steps) - 1:
        return False
    rest = [s.rstrip(")\"' ") for s in steps[first + 1:]]
    return all(_FORMATTERS.match(s) for s in rest) and not _CHAINS.search(" ".join(rest))


def _inline_python(root: Path, finding: Finding) -> str | None:
    """The script of `curl … | python -c "<script>"`, read from the file the snippet is in; None
    unless the snippet is exactly that and the script's end is found."""
    match = _PY_INLINE.search(finding.quote)
    rel = finding.location.rpartition(":")[0]
    text = _text(root, rel) if match else None
    if text is None or not finding.quote.strip():
        return None
    at = text.find(finding.quote.strip())
    if at < 0:
        return None
    start = at + len(finding.quote.strip())
    end = text.find("\n" + match.group(1), start)  # the closing quote, at the start of a line
    return text[start:end] if end >= 0 else None


def _loopback_nc_only(quote: str) -> bool:
    calls = _NC.findall(quote)
    if not calls or _SHELL_OVER_NETWORK.search(quote):
        return False
    for args in calls:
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
    keys = _KEY_VAR.findall(line)
    hosts = _HOST.findall(line)
    if keys and not hosts:  # `curl "$URL" …`: the last URL= before this line
        var = _URL_VAR.search(line)
        if var:
            assigned = re.findall(rf"""(?m)^\s*{re.escape(var.group(1))}=["']?https?://([A-Za-z0-9.-]+)""",
                                  "\n".join(lines[:number - 1]))
            hosts = assigned[-1:]
    return bool(keys and hosts) and all(_belongs(k, h) for k in keys for h in hosts)


def _belongs(key: str, host: str) -> bool:
    service = key.lower().replace("_", "")
    labels = host.lower().rstrip(".").split(".")
    if len(labels) < 2 or len(service) < 3:
        return False
    if labels[-2] == service:  # api.airtable.com
        return True
    return ".".join(labels[-2:]) in _SHARED_API_DOMAINS and service in labels[:-2]
