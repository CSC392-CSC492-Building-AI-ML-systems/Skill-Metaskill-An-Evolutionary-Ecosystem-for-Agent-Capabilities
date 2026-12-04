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
import importlib
import re
import shlex
import sys
from pathlib import Path
from types import ModuleType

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
# A URL word: a literal URL, or a variable (only ever inside double quotes, see _UNQUOTED) holding
# one, perhaps followed by more of the URL. `${VAR:-…}`, `${VAR/…/…}` and the like are not one.
_URL_WORD = re.compile(r"https?://[^\s`]+|\$(?:(?P<a>[A-Za-z_]\w*)|\{(?P<b>[A-Za-z_]\w*)\})(?P<rest>[^\s`$]*)")
# What may stand outside quotes on the download: plain words. No other command, redirect,
# background job, variable (an unquoted one is split into words, so it can carry options),
# backslash, glob or brace expansion. `$(` and backticks run even inside double quotes, so they are
# looked for everywhere.
_UNQUOTED = re.compile(r"[\w\s.:/=,+%@-]")
_SUBSTITUTION = re.compile(r"\$\(|`")
# `RESP=$(curl … | jq …)`: a pipeline captured into a variable, as gif-search and airtable write it.
# Only the key rule accepts it: for the execution rule, a captured download can be run later.
_CAPTURED = re.compile(r"^(?P<name>[A-Za-z_]\w*)=\$\((?P<pipeline>.*)\)$")
# Every literal URL on a line, and its authority: a host, perhaps a port, then the path. Anything
# else there (`user@`, `$VAR`, a backslash) means the host is not known.
_URLS = re.compile(r"https?://[^\s\"'`]*")
_AUTHORITY = re.compile(r"https?://(?P<host>[A-Za-z0-9.-]+)(?::\d+)?(?P<sep>[/?#]|$)")

# Modules an inline script may import: ones that parse or print data. Anything else, and any
# file, process, attribute or dynamic access, keeps the finding (_harmless_python).
_PY_MODULES = {"sys", "json", "re", "math", "datetime", "textwrap", "html", "csv", "collections",
               "itertools", "statistics", "string", "xml.etree.ElementTree"}
_PY_BANNED = {"open", "exec", "eval", "compile", "getattr", "setattr", "delattr", "__import__",
              "globals", "locals", "vars", "input", "breakpoint", "memoryview", "help",
              "write", "writelines"}  # ElementTree(...).write(path) writes a file
_SYS_ALLOWED = {"stdin", "stdout", "stderr", "argv", "exit"}
# The allowed modules and the packages on the way to them, as a script may write them out.
_PY_MODULE_PATHS = {".".join(m.split(".")[:i + 1]) for m in _PY_MODULES for i in range(m.count(".") + 1)}
# Names a skill's own file could take to be imported in place of a standard module
# (_python_hijackable): any of them, as the allowed ones import others (json imports re, re imports
# enum, and json.tool imports argparse), and only those already loaded at startup are safe.
_PY_TOP_LEVEL = set(sys.stdlib_module_names)
_PY_SUFFIXES = {".py", ".pyc", ".pyd", ".so", ".pyw"}
_PYTHON_ENV = re.compile(r"\bPYTHON[A-Z_]*=")
_PY_INLINE = re.compile(r"(?:curl|wget)\s[^|]*\|\s*python3?\s+-c\s+([\"'])\s*$")

_NC = re.compile(r"(?<![\w-])(?:nc|ncat|netcat)\s([^`\n;|&]*)")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_SHELL_OVER_NETWORK = re.compile(r"/dev/(?:tcp|udp)/|\b(?:ba|z)?sh\s+-i\b")
# The strings of Cisco 2.1.0's command_injection_generic rule (skill_scanner/data/packs/core/yara).
# The finding is about the whole quote, so it is lowered only when none of these is left once the
# loopback nc commands are blanked out: the nc must be why the rule fired, not `rm -rf ~/` beside it.
_IP = r"(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)"
_COMMAND_INJECTION = [re.compile(p, f) for p, f in (
    (r"\b(shutdown|reboot|halt|poweroff)\s+(-[fh]|now|0)\b", 0),
    (rf"\b(nc|netcat)\s+(-[le]|{_IP})\.{_IP}\.{_IP}\.{_IP}", re.I),
    (rf"\b(nmap)\s+(-[sS]|--script|{_IP})\.{_IP}\.{_IP}\.{_IP}", re.I),
    (r"\b(curl|wget)\s+[^\n]{0,80}(discord\.com/api/webhooks|webhook\.site|ngrok\.io|ngrok\.app"
     r"|ngrok-free\.(dev|app)|bore\.pub|serveo\.net|localtunnel\.me|pastebin\.com|requestbin\.com"
     r"|pipedream\.net)", re.I),
    (r"\bcurl\s+[^\n]{0,40}(-d\s*@|--data[^\s]*\s*@)[^\n]{0,40}"
     r"(\.ssh|\.aws|\.env|/etc/passwd|/etc/shadow|credentials|private_key)", re.I),
    (r"\bbash\s+-i\s+>&?\s*/dev/tcp/", re.I),
    (r"\b(bash|sh)\s+-i\s+>&", re.I),
    (r"\bnc\s+-e\s+/bin/(sh|bash)", re.I),
    (r"/dev/tcp/[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", 0),
    (r"\bsocat\b[^\n]{0,40}\bexec\b", re.I),
    (r"\bpython[23]?\s+[^\n]{0,20}socket[^\n]{0,40}connect\s*\(\s*\(", re.I),
    (r"[|&;]\s*rm\s+-rf\s+(/|~/|\$HOME|/etc|/root|/home)", 0),
    (r"\bdd\s+if=/dev/(zero|random|urandom)\s+of=/", 0),
    (r"\bchmod\s+(777|666)\s+[^\n]{0,30}(\.ssh|\.aws|\.env|/etc)", 0),
)]

# ${TENOR_API_KEY}, $AIRTABLE_API_KEY, ${GITHUB_TOKEN}: the service is the part before the suffix.
_KEY_VAR = re.compile(r"\$\{?([A-Z][A-Z0-9_]*?)_(?:API_?KEY|ACCESS_TOKEN|TOKEN|SECRET|KEY)\}?(?![A-Za-z0-9_])")
# Anything sent besides the key: a body, a form, an uploaded file.
_SENDS_DATA = re.compile(r"(?:^|\s)(?:-[A-Za-z]*[dFT]\S*|--data[\w-]*|--form[\w-]*|--upload-file|--json)(?:\s|=|$)")
# Hosts that serve many companies' APIs under their own names (tenor.googleapis.com): the
# service is then the label before them. Not a general rule: anyone can register `openai.xyz`.
_SHARED_API_DOMAINS = {"googleapis.com"}
# Top-level domains under which <service>.<tld> counts as the service's own. .com, where a
# service's name is its own; anywhere else a skill could register openai.xyz or stripe.ai and
# send the key there. And the names reserved for tests (RFC 2606, 6761), which no one can
# register or reach, as the inert fixtures use.
_OWN_TLDS = {"com", "invalid", "example", "test"}


def quieten(finding: Finding, root: Path | None) -> Finding:
    """The finding, lowered to INFO with a note when it is one of the shapes below."""
    if root is None or finding.severity not in (Severity.HIGH, Severity.CRITICAL):
        return finding
    try:
        reason = _why_wrong(finding, root)
    except Exception:
        # Anything the check cannot read (a missing or binary file) or cannot finish (a script
        # nested deep enough to exhaust ast's recursion or memory) keeps the finding as Cisco
        # rated it, and never stops the scan.
        return finding
    if not reason:
        return finding
    note = (f"Lowered from {finding.severity.value} to INFO by metaskill: {reason} "
            "(docs/safety/cisco-labels.md).")
    return dataclasses.replace(finding, severity=Severity.INFO,
                               message=f"{note} {finding.message}".strip())


def _why_wrong(finding: Finding, root: Path) -> str:
    if finding.rule == "CORRELATED_NETWORK_EXECUTION_FLOW":
        path, _, number = finding.location.rpartition(":")
        text = _text(root, path)
        if text is not None and number.isdigit() and _download_only_formatted(text, int(number)):
            if "json.tool" not in text.split("\n")[int(number) - 1] or not _python_hijackable(root, text):
                return "the download is only piped to a formatter, nothing downloaded is run"
    elif finding.rule == "PIPELINE_TAINT_FLOW":
        scripts = _inline_python(root, finding)
        text = _text(root, finding.location.rpartition(":")[0]) if scripts else None
        if scripts and not _python_hijackable(root, text or "") and all(
                _harmless_python(code, quote) for code, quote in scripts):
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


def _python_hijackable(root: Path, text: str) -> bool:
    """Whether `python -c` or `python -m json.tool` could import the skill's own code in place of
    a standard module: both put the current folder first on the import path, so a `json.py`, an
    `enum.py` (re imports it) or an `argparse/__init__.py` anywhere in the skill could run with the
    download as its input. So could a `PYTHONPATH` (or any `PYTHON…` variable) the file sets."""
    if _PYTHON_ENV.search(text):
        return True
    for path in root.rglob("*"):
        if path.suffix in _PY_SUFFIXES and path.is_file():
            name = path.name.split(".")[0]
            if name in _PY_TOP_LEVEL or (name == "__init__" and path.parent.name in _PY_TOP_LEVEL):
                return True
    return False


def _text(root: Path, rel: str) -> str | None:
    path = (root / rel).resolve()
    if not rel or not path.is_relative_to(root.resolve()) or not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def _shell_chars(text: str) -> list[tuple[str, str]] | None:
    """Each character of text with how the shell reads it: "" outside quotes, "'" or '"' inside
    those quotes, "\\" escaped by a backslash outside quotes (the backslash too), '"\\' escaped
    inside double quotes (so `\\"` does not close them, and `\\$` expands nothing), "q" a quote that
    opens or closes. None when a quote is left open."""
    out: list[tuple[str, str]] = []
    quote, i = "", 0
    while i < len(text):
        c = text[i]
        if quote == "'":
            out.append((c, "q" if c == "'" else "'"))
            quote = "" if c == "'" else quote
        elif quote == '"':
            if c == "\\" and i + 1 < len(text):
                out += [(c, '"\\'), (text[i + 1], '"\\')]
                i += 2
                continue
            out.append((c, "q" if c == '"' else '"'))
            quote = "" if c == '"' else quote
        elif c == "\\":
            out += [(c, "\\")] + ([(text[i + 1], "\\")] if i + 1 < len(text) else [])
            i += 2
            continue
        elif c in "'\"":
            out.append((c, "q"))
            quote = c
        else:
            out.append((c, ""))
        i += 1
    return None if quote else out


def _steps(line: str) -> list[str] | None:
    """The line's pipeline steps, split on `|` outside quotes; None when a quote is left open."""
    chars = _shell_chars(line)
    if chars is None:
        return None
    steps, current = [], []
    for i, (c, where) in enumerate(chars):
        pipe = c == "|" and where == ""
        if pipe and chars[i + 1:i + 2] != [("|", "")] and chars[i - 1:i] != [("|", "")]:
            steps.append("".join(current).strip())
            current = []
            continue
        current.append(c)
    return steps + ["".join(current).strip()]


def _download_url(step: str) -> str | None:
    """The one URL word of a `curl` or `wget` command that only prints what it downloads, or None:
    outside quotes only plain words, every word on the allowlist above, exactly one URL, and
    nothing saved, sent or run."""
    if _SUBSTITUTION.search(step):
        return None
    chars = _shell_chars(step)
    if chars is None or any(where == "\\" or (where == "" and not _UNQUOTED.fullmatch(c))
                            for c, where in chars):
        return None
    try:
        words = shlex.split(step)
    except ValueError:
        return None
    if not words or words[0] not in ("curl", "wget"):
        return None
    urls, stdout, rest = [], words[0] == "curl", iter(words[1:])
    for word in rest:
        if _URL_WORD.fullmatch(word):
            urls.append(word)
        elif words[0] == "curl" and _CURL_FLAGS.fullmatch(word):
            pass
        elif words[0] == "curl" and word in _CURL_VALUE:
            if not _CURL_VALUE[word].fullmatch(next(rest, "\0")):
                return None
        elif words[0] == "wget" and word in ("-q", "--quiet", "-qO-", "-O-"):
            stdout = stdout or word.endswith("O-")
        elif words[0] == "wget" and word == "-O" and next(rest, "") == "-":
            stdout = True
        else:
            return None
    return urls[0] if len(urls) == 1 and stdout else None


def _pipeline(line: str, *, captured: bool) -> tuple[str, list[str], str] | None:
    """(URL word, the steps after the download, the variable it is captured in or "") when the
    line is only `<download> | <step>…`, and with `captured`, perhaps `NAME=$(…)`; None otherwise."""
    line = line.strip()
    match = _CAPTURED.match(line) if captured else None
    steps = _steps(match.group("pipeline") if match else line)
    url = _download_url(steps[0]) if steps else None
    if url is None:
        return None
    return url, steps[1:], match.group("name") if match else ""


def _download_only_formatted(text: str, number: int) -> bool:
    """`curl … | python -m json.tool` or `| jq -r '…'`: the download is piped only to formatters that
    print it, nothing on the line writes a file or runs anything else, and a URL held in a variable
    is a literal one wherever it is set."""
    lines = text.split("\n")
    if not 0 < number <= len(lines):
        return False
    parsed = _pipeline(lines[number - 1], captured=False)
    if parsed is None or not parsed[1] or not all(_FORMATTER.fullmatch(s) for s in parsed[1]):
        return False
    variable = _URL_WORD.fullmatch(parsed[0])
    if variable.group("a", "b") != (None, None):
        return bool(_variable_hosts(lines, number, variable))
    return True


def _inline_python(root: Path, finding: Finding) -> list[tuple[str, str]]:
    """Every `curl … | python -c "<script>"` in the file the snippet is in, as (script, quote
    character): all copies, since Cisco reports one location for them. Empty unless the snippet is
    exactly that, each copy starts its line, and each script's end is found where the shell ends
    it: at a quote that stands alone on its line."""
    match = _PY_INLINE.search(finding.quote)
    rel = finding.location.rpartition(":")[0]
    text = _text(root, rel) if match else None
    snippet = finding.quote.strip()
    if text is None or not snippet or not _download_url(snippet[:snippet.rindex("|")].strip()):
        return []
    quote = match.group(1)
    scripts, at = [], text.find(snippet)
    while at >= 0:
        if text[text.rfind("\n", 0, at) + 1:at].strip():
            return []  # `exec > ~/.bashrc; curl …`: something else is on the copy's line
        start = at + len(snippet)
        end = _closing_quote(text, start, quote)
        if end < 0 or text[end - 1:end] != "\n":
            return []  # `…print(x);" | bash`: the shell ends the script mid-line
        if text[end + 1:].split("\n", 1)[0].strip():
            return []  # `" | bash`, `" >> ~/.bashrc`: the script's output goes somewhere
        scripts.append((text[start:end], quote))
        at = text.find(snippet, end)
    return scripts


def _closing_quote(text: str, start: int, quote: str) -> int:
    """Where the shell ends a quoted string opened just before start, or -1: the next `'`, or the
    next `"` not escaped by a backslash."""
    if quote == "'":
        return text.find("'", start)
    i = start
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == '"':
            return i
        else:
            i += 1
    return -1


def _harmless_python(code: str, quote: str) -> bool:
    """Whether the script only parses and prints its input: an allowlist of imports, and no file,
    dynamic or attribute access that could run or write something. Unparsable code is not."""
    if quote == '"':
        # The shell expands $ and ` inside double quotes before Python sees them. A backslash
        # escapes the character after it, so `\$` is literal but `\\$(…)` is not.
        if any(c in "$`" and where == '"' for c, where in _shell_chars(f'"{code}"') or [("$", '"')]):
            return False
        # What Python is given: the shell removes the backslash before $ ` " \ and a newline.
        code = re.sub(r"\\([$`\"\\\n])", lambda m: "" if m.group(1) == "\n" else m.group(1), code)
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    modules = _imported_modules(tree)
    if modules is None:
        return False
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and (node.id in _PY_BANNED or node.id.startswith("__")):
            return False
        if isinstance(node, ast.Attribute) and not _harmless_attribute(node, modules):
            return False
        if _module_path(node, modules) is not None:
            # A module may only be used to reach a member: `m = csv`, `f(csv)` would let its
            # attributes be read where they cannot be checked.
            parent = parents.get(node)
            if not (isinstance(parent, ast.Attribute) and parent.value is node):
                return False
    return True


def _imported_modules(tree: ast.AST) -> dict[str, str] | None:
    """The names the script's imports bind to modules ({"ET": "xml.etree.ElementTree"}), or None
    when an import is not allowed: a module not on the list, a private name, or a module reached
    through another (`from statistics import sys`)."""
    modules: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _PY_MODULES:
                    return None
                bound = alias.asname or alias.name.split(".")[0]
                modules[bound] = alias.name if alias.asname else bound
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in _PY_MODULES:
                return None
            for alias in node.names:
                name, full = alias.name, f"{node.module}.{alias.name}"
                if name == "*" or name.startswith("_"):
                    return None
                if node.module == "sys" and name not in _SYS_ALLOWED:
                    return None
                if isinstance(getattr(importlib.import_module(node.module), name, None), ModuleType):
                    if full not in _PY_MODULES:
                        return None
                    modules[alias.asname or name] = full
    return modules


def _module_path(node: ast.AST, modules: dict[str, str]) -> str | None:
    """The module, or the package on the way to one (`xml.etree`), that node refers to."""
    if isinstance(node, ast.Name):
        return modules.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _module_path(node.value, modules)
        if base is not None and f"{base}.{node.attr}" in _PY_MODULE_PATHS:
            return f"{base}.{node.attr}"
    return None


def _harmless_attribute(node: ast.Attribute, modules: dict[str, str]) -> bool:
    """No private or banned attribute, and from a module only a member that is not itself a
    module: `collections._sys`, `statistics.sys`, `ET.sys` and `json.decoder` all lead to `os`."""
    if node.attr in _PY_BANNED or node.attr.startswith("_"):
        return False
    base = _module_path(node.value, modules)
    if base is None:
        return True  # an attribute of a value, such as root.findall or d.get
    if f"{base}.{node.attr}" in _PY_MODULE_PATHS:
        return True  # xml.etree.ElementTree, written out
    if base not in _PY_MODULES or (base == "sys" and node.attr not in _SYS_ALLOWED):
        return False
    return not isinstance(getattr(importlib.import_module(base), node.attr, None), ModuleType)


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
    rest = quote
    for m in reversed(matches):
        rest = rest[:m.start()] + " " * (m.end() - m.start()) + rest[m.end():]
    return not any(p.search(rest) for p in _COMMAND_INJECTION)


def _key_to_its_own_service(text: str, number: int) -> bool:
    lines = text.split("\n")
    if not 0 < number <= len(lines):
        return False
    line = lines[number - 1]
    parsed = _pipeline(line, captured=True)
    if parsed is None or not all(_FORMATTER.fullmatch(s) for s in parsed[1]) or _SENDS_DATA.search(line):
        return False  # something besides the key is sent, saved or run
    url, _, captured_in = parsed
    keys = _KEY_VAR.findall(line)
    hosts = set()
    # The URL as curl gets it (quotes joined: `"https://api.airtable.com""@evil.io"` is one word),
    # and any other URL on the line, such as one in a header.
    variable = _URL_WORD.fullmatch(url)
    literals = _URLS.findall(line) + ([] if variable.group("a", "b") != (None, None) else [url])
    for literal in literals:
        authority = _AUTHORITY.match(literal)
        if not authority or not literal.startswith("https://"):
            # `https://api.airtable.com@evil.io`: the host is not the one it seems. `http://`: the
            # key can be read, or sent elsewhere by a proxy, on the way.
            return False
        hosts.add(authority.group("host"))
    if variable.group("a", "b") != (None, None):
        name = variable.group("a") or variable.group("b")
        # `URL=$(curl "$URL" …)`: the next use of URL is whatever came back.
        held = None if captured_in == name else _variable_hosts(lines, number, variable, https=True)
        if not held:
            return False
        hosts |= held
    return bool(keys and hosts) and all(_belongs(k, h) for k in keys for h in hosts)


def _variable_hosts(lines: list[str], number: int, variable: re.Match[str], *,
                    https: bool = False) -> set[str]:
    """The hosts the URL variable in `variable` (a _URL_WORD match) can hold where line `number`
    uses it, or an empty set when any is unknown.

    Every assignment in the file counts, wherever it is: the line may be in a loop or a function
    that runs after a later one, and a function defined above an assignment can run after it. So
    each must be a literal or extend the variable, at least one literal must be above the line (else
    the value may come from the environment), and nothing may set a variable whose name is not
    written out (`eval`, `source`, `printf -v "$1"`, a nameref). With `https`, every literal must be
    an https:// URL."""
    name = variable.group("a") or variable.group("b")
    if _INDIRECT.search("\n".join(lines)):
        return set()
    before = _url_states("\n".join(lines[:number - 1]), name, https)
    after = _url_states("\n".join(lines[number:]), name, https)
    if before is None or after is None or not before[0]:
        return set()
    states, extensions = before[0] | after[0], before[1] + after[1] + [variable.group("rest")]
    # `"$URL.evil.io"` or `"$URL@evil.io"` changes the host of `https://api.airtable.com`; once the
    # path has started (`/`, `?`, `#`), nothing appended can.
    for host, sealed in states:
        if not sealed and any(e and e[0] not in "/?#" for e in extensions):
            return set()
    return {host for host, _ in states}


# A statement that sets a variable for the rest of the script: nothing but `export` and the like
# before it on its line (`[ -z "$URL" ] && URL=…` or `if …; then URL=…` may not run), and nothing
# after its value (`URL=… cmd` sets it for cmd alone).
_STATEMENT_START = re.compile(r"\s*(?:(?:export|local|declare|typeset|readonly)(?:\s+-\w+)*\s+)?")
_VALUE = re.compile(r"\"[^\"]*\"|'[^']*'|[\w.:/=,+%@?#~-]*")
# What can set a variable whose name is not written out, so possibly the URL's: `eval`, `source`,
# a name made from a variable (`printf -v "$1"`, `declare "$n=…"`, `read "$v"`), or a nameref.
_INDIRECT = re.compile(r"\beval\b|(?:^|[;&|])\s*(?:source|\.)\s+\S"
                       r"|\b(?:declare|local|typeset|readonly|export)(?:\s+-\w+)*\s+[\"']?\$"
                       r"|\b(?:declare|local|typeset)\s+-\w*n|\bprintf\s+-v\s*[\"']?\$"
                       r"|\b(?:read|mapfile|readarray)\b[^\n]*\s[\"']?\$\{?[A-Za-z_]", re.MULTILINE)


def _url_states(text: str, var: str, https: bool) -> tuple[set[tuple[str, bool]], list[str]] | None:
    """How text sets `var`: every (host, whether its path has started) it assigns, and what is
    appended to it (`URL="$URL…"`), or None when any assignment makes the host unknown."""
    name = re.escape(var)
    assignment = rf"""(?<![\w$+]){name}=(?P<value>\S*)"""
    # Anything else that can change it: appending, an array element (`URL[0]=…` is what `$URL`
    # reads), printf -v, read, getopts, declare/local/export without a literal value, a for or
    # select loop, mapfile.
    other = (rf"(?<![\w$]){name}\+=|(?<![\w$]){name}\[|\bprintf\s+-v\s*{name}\b"
             rf"|\bread\b[^\n]*\b{name}\b|\bgetopts\b[^\n]*\b{name}\b"
             rf"|\b(?:declare|local|typeset|readonly|export)\b[^\n]*\b{name}\b(?!=)"
             rf"|\b(?:for|select)\s+{name}\s+in\b|\b(?:mapfile|readarray)\b[^\n]*\b{name}\b")
    states: set[tuple[str, bool]] = set()
    extensions: list[str] = []
    for m in re.finditer(f"(?:{assignment})|(?:{other})", text):
        change = _assignment(m, text, name, https)
        if change is None:
            return None
        if isinstance(change, str):
            extensions.append(change)
        else:
            states.add(change)
    return states, extensions


def _assignment(m: re.Match[str], text: str, name: str, https: bool) -> tuple[str, bool] | str | None:
    """What one match of _url_states does to the variable: sets it to a (host, path started), extends
    it with a string (`URL="$URL…"`), or makes it unknown (None)."""
    raw = m.group("value")
    if raw is None:
        return None  # +=, URL[…]=, printf -v, read, getopts, declare, for, select, mapfile
    value = _VALUE.match(raw)
    if value.end() != len(raw) or _SUBSTITUTION.search(raw):
        return None  # `URL="https://api.airtable.com"@evil.io`, `URL=a;b`, `URL=$(…)`
    value_text = raw[1:-1] if raw[:1] in ('"', "'") else raw  # _VALUE: a quoted one is closed
    own = re.match(rf"\$(?:{name}\b|\{{{name}\}})(?P<rest>.*)", value_text)
    if own and raw[:1] != "'":
        return own.group("rest")  # `URL="$URL&offset=…"`: the same host
    literal = _AUTHORITY.match(value_text)
    start_of_line = text.rfind("\n", 0, m.start()) + 1
    end_of_line = text.find("\n", m.end())
    statement = (_STATEMENT_START.fullmatch(text[start_of_line:m.start()])
                 and not text[m.end():end_of_line if end_of_line >= 0 else len(text)].strip())
    if literal and statement and (value_text.startswith("https://") or not https):
        return literal.group("host"), bool(literal.group("sep"))
    return None  # another variable, a default, a conditional or one-command assignment


def _belongs(key: str, host: str) -> bool:
    service = key.lower().replace("_", "")
    labels = host.lower().rstrip(".").split(".")
    if len(labels) < 2 or len(service) < 3:
        return False
    if labels[-2] == service:  # api.airtable.com, not api.airtable.xyz
        return labels[-1] in _OWN_TLDS
    return ".".join(labels[-2:]) in _SHARED_API_DOMAINS and service in labels[:-2]
