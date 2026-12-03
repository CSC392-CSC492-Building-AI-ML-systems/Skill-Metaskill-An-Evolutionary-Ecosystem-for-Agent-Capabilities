"""Separation for Configuration Cleanliness, found with no hand-written evidence (issue #68): what in a
skill belongs to the one user or organization it was written for. config_cleanliness.py scores it for any
skill when a judge model is available. Measured in benchmarks/config_separation/RESULTS.md ("prototype 17");
the rules below are that version's, unchanged.

What lowers the score is a value that can only belong to the one user or organization a copy of the skill
was written for, found as follows:

1. generalize runs on a copy. Its replacements of emails, personal paths, hosts and repositories count
   directly, unless they are filler (your-, fake, example...), in a test file or on an example email
   domain. Its credentials and phone numbers go to step 4 instead, with the value masked
   (`password="[credential]"`), so the value is never sent to the model.
2. The model reads the generalized skill and lists values that belong to that user or organization.
   Each must come with a quote found in the skill; setting names, test-only and credit-only values are
   dropped.
3. Only values of a recognisable shape can count (counts): a company's tenant on a shared service
   (acme.atlassian.net), an internal host, a private IP host, a cloud bucket, a non-example email, a home
   path naming a real user, a chat channel, a tracker project key, an ISO currency or IANA time zone.
   Code also scans for these shapes (code_candidates); a channel, key, currency, time zone or private IP
   found only by code needs the model to have flagged it too.
4. One last question per candidate: this organization's own value, or an example, documentation,
   public or test value? Only "own" counts.

Everything else the model flagged (organization and person names, public sites) is returned as
`review`: values to show, never to score. They caused most false flags in every earlier version.

score(skill, judge) returns the count and the Separation rating from `band` (not calibrated). Values
found by generalize's credential and phone rules are never returned or sent; nothing else is sent beyond
the generalized skill, which already has emails, paths and credentials replaced.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .judge import _NUMBERED_NOTE, _array, _is_int, _items, _object, _read_sources, _render, locate
from .models import Skill
from ..generalize import generalize_skill

# --- Shapes that can only be one user's or organization's own (step 3) -------------------------------

SHARED = (r"atlassian\.net|slack\.com|freshdesk\.com|zendesk\.com|sharepoint\.com|okta\.com|service-now\.com|"
          r"my\.salesforce\.com|myshopify\.com|herokuapp\.com|azurewebsites\.net|webflow\.io|notion\.site|"
          r"atlassian\.com/wiki|monday\.com|freshservice\.com")
GENERIC_SUB = (r"www|api|app|apps|docs|developer|developers|id|hooks|status|support|help|community|admin|"
               r"login|auth|your[\w-]*|example|company|yourcompany|my-?[\w-]*|demo|test|team|acme|org|domain|"
               r"tenant|site")
TENANT = re.compile(rf"(?<![\w.-])(?!(?:{GENERIC_SUB})\.)[a-z0-9][a-z0-9-]*\.(?:{SHARED})\b", re.I)
INTERNAL = re.compile(r"(?<![\w./-])(?!env\.|\.)[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:internal|intranet|lan|"
                      r"local|corp|private)\b(?!\.\w)|\b(?:corp|intranet|internal)\.[a-z0-9.-]+\.[a-z]{2,}\b", re.I)
# A host, not a network: not ending in .0 and not followed by a /prefix length.
PRIVATE_IP = re.compile(r"\b(?:10\.(?:\d{1,3}\.){2}|192\.168\.\d{1,3}\.|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.)"
                        r"(?!0\b)\d{1,3}\b(?![./]\d)")
BUCKET = re.compile(r"\b(?:s3|gs|az|abfss?|wasbs?)://[a-z0-9][a-z0-9._-]{2,}", re.I)
EMAIL = re.compile(r"\b[\w.+-]+@([\w-]+(?:\.[\w-]+)+)\b")
CHANNEL = re.compile(r"(?<![\w&/])#[a-z][a-z0-9_-]{2,}\b")
# As measured. The Windows alternative matches doubled backslashes only; generalize's own
# windows_home_path rule is what finds C:\Users\<name> paths (see README, known issues).
HOME_DIR = re.compile(r"(/Users/|/home/|C:\\\\Users\\\\)(?!me\b|user\b|you\b|username\b|<|\{|\$)[a-z][\w.-]+", re.I)
PROJECT_KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
KEY_CONTEXT = re.compile(r"project|key|board|jira|space|queue", re.I)
GENERIC_KEYS = {"PROJ", "ABC", "KEY", "TEST", "DEMO", "ISSUE", "JIRA", "TICKET", "XXX", "FOO", "BAR", "EX",
                "TASK", "BUG", "PR", "ID", "MYPROJ", "PROJECT", "TEAM", "EPIC"}
CURRENCY = {"USD", "EUR", "GBP", "CHF", "NOK", "SEK", "DKK", "JPY", "CNY", "INR", "CAD", "AUD", "BRL", "SGD",
            "NZD", "ZAR", "MXN", "PLN", "CZK", "HUF"}
CURRENCY_WORDS = re.compile(r"\b(kron(?:er|or|a)|francs?|euros?|yen|rupees?|pounds sterling|reais|dollars)\b", re.I)
TZ = re.compile(r"^(?:Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|Pacific)/[A-Z][A-Za-z_]+"
                r"(?:/[A-Z][A-Za-z_]+)?$")
EXAMPLE = re.compile(r"example|sample|your|yourcompany|company\.com|domain\.com|acme|foo|bar\b|test|dummy|fake|"
                     r"placeholder|xxx|<|\{|\.\.\.|555-0|\b0123456789\b|C0123|U0123|T0123", re.I)
EXAMPLE_EMAIL_DOMAINS = re.compile(r"(^|\.)(example\.(com|org|net)|test|invalid|localhost|company\.com|domain\.com|"
                                   r"email\.com|mail\.com|users\.noreply\.github\.com|anthropic\.com|g\.us|"
                                   r"s\.whatsapp\.net)$", re.I)


def counts(value: str, kind: str, quote: str = "") -> str | None:
    """The class a model flag counts as (tenant, bucket, internal host, email, personal path, channel,
    project key, currency or time zone), or None if it is shown for review only."""
    v = value.strip()
    if not v or EXAMPLE.search(v):
        return None
    if TENANT.search(v):
        return "tenant"
    if BUCKET.search(v):
        return "bucket"
    if INTERNAL.search(v) or PRIVATE_IP.search(v):
        return "internal host"
    m = EMAIL.search(v)
    if m and not EXAMPLE_EMAIL_DOMAINS.search(m.group(1)):
        return "email"
    if HOME_DIR.search(v):
        return "personal path"
    if CHANNEL.fullmatch(v) and kind == "contact_or_channel":
        return "channel"
    if PROJECT_KEY.match(v) and v not in GENERIC_KEYS and KEY_CONTEXT.search(quote) and kind != "currency_or_locale":
        return "project key"
    if re.search(r"project|board|jira|space|queue", v, re.I) and kind != "currency_or_locale":
        # "FXA Jira project", "Jira project RD"
        keys = [k for k in re.findall(r"\b[A-Z][A-Z0-9]{1,9}\b", v)
                if k not in GENERIC_KEYS and k not in {"JIRA", "API", "URL", "ID"}]
        if len(keys) == 1:
            return "project key"
    if kind == "currency_or_locale" and (v.upper() in CURRENCY or TZ.match(v) or CURRENCY_WORDS.search(v)):
        return "currency or time zone"
    return None


# --- What is not configuration ----------------------------------------------------------------------

# Filler in a value generalize replaced; also code taken for a secret (req.headers.authorization?.replace(...)).
FILLER = re.compile(r"your|fake|test|example|sample|dummy|placeholder|xxx|\.\.\.|0123456789|changeme|<|\{"
                    r"|[()\[\]]|\?\.", re.I)
TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|fixtures?)/|[._-](test|spec)\.|(^|/)test_|fixtures?\.json$", re.I)
CREDIT_FILE = re.compile(r"(^|/)(CREDITS|LICEN[CS]E|NOTICE|AUTHORS)[^/]*$", re.I)
CREDIT_LINE = re.compile(r"^\s*(author|authors|credits?|license|copyright|maintained by|source|upstream|"
                         r"organisation|organization)\b", re.I)
WEAK_SECRET = re.compile(r"^(?:my)?(?:secret|password|passwd|pass|pwd|token|key|apikey|changeme|admin|root|test|"
                         r"demo|letmein|qwerty|hunter)\d{0,4}!?$", re.I)


def only_in_credits(sources: dict[str, str], value: str) -> bool:
    """Whether every line that holds the value is a credit, licence or attribution line."""
    lines = [(path, line) for path, text in sources.items() for line in text.splitlines() if value in line]
    return bool(lines) and all(CREDIT_FILE.search(path) or CREDIT_LINE.search(line)
                               or "copyright" in line.lower() for path, line in lines)


def only_in_tests(sources: dict[str, str], value: str) -> bool:
    """Whether the value appears in the skill only inside its own test files."""
    where = [path for path, text in sources.items() if value in text]
    return bool(where) and all(TEST_FILE.search(path) for path in where)


def looks_like_secret(token: str) -> bool:
    """A literal that could be a real secret: 10 characters or more, letters and digits, not a word plus
    digits (secret123), not an identifier."""
    if WEAK_SECRET.match(token) or len(token) < 10:
        return False
    if re.fullmatch(r"[A-Za-z_][A-Za-z_]*", token):
        return False
    return bool(re.search(r"[A-Za-z]", token) and re.search(r"\d", token)) and len(set(token)) >= 8


def band(count: int) -> float:
    """Separation from the number of counted values. Not calibrated (RESULTS.md)."""
    return 1.0 if count == 0 else 0.75 if count <= 2 else 0.5 if count <= 5 else 0.25 if count <= 10 else 0.0


# --- The questions ------------------------------------------------------------------------------------

KINDS = ["organization_or_person", "contact_or_channel", "host_or_account", "credential",
         "currency_or_locale", "personal_path"]
NOT_COUNTED = "part_of_the_method"
INSTRUCTIONS = (
    "This skill was generalized: every value that could be found automatically was replaced by a "
    "placeholder such as `{{config.contact_email}}`. A placeholder is already a setting, so do not "
    "list it. Find what is STILL written into the instructions or code that belongs to ONE particular "
    "user, team or organization who uses the skill, so another user or organization would have to edit "
    "the skill to use it for themselves.\n\n"
    "`fixed`: every such value, with its `kind`: their organization, company, team or people; their email "
    "addresses or chat channels; their own hosts, sites or workspaces (including their tenant on a shared "
    "service, such as acme.atlassian.net); their buckets, accounts, repositories, project keys or boards; a "
    "currency or time zone chosen for them; a personal path. List the value itself, not the whole line.\n"
    "Never list (use `part_of_the_method`, or leave it out): names of public products, tools, SDKs, "
    "services and their public addresses (Jira, Slack, GitHub, an API endpoint, docs pages); the name of "
    "the project, product or tool the skill itself is about or ships with; authors, credits and licences; "
    "steps, formats, limits and file names; values marked as examples, samples, placeholders or test "
    "fixtures (`yourcompany.atlassian.net`, `<team>`, ACME, user@example.com). The list is often empty.\n"
    "`settings`: every setting the skill reads from configuration, by its exact name. The user's request "
    "and its input files are not settings. The list is often empty. "
    "Every entry needs a quote from the skill.")
SCHEMA = _object({
    "fixed": _array(_object({"value": {"type": "string"},
                             "kind": {"type": "string", "enum": [*KINDS, NOT_COUNTED]},
                             "quote": {"type": "string"}})),
    "settings": _array(_object({"name": {"type": "string"}, "quote": {"type": "string"}})),
})
FINAL = (
    "Each candidate below was found in a skill, with the line it is on. Decide for each whether it is `own`: a value "
    "that belongs to the particular user, team or organization this copy of the skill was written for (their Jira or "
    "Slack workspace, internal host, bucket, channel, project key, email, home folder, or a currency or time zone "
    "chosen for them), so someone else reusing the skill would have to replace it; or `other`: anything every user "
    "keeps or that is not real configuration: an example, sample or placeholder value, documentation of how a tool "
    "or service works, a public service, a test fixture, or a value from the tool's own docs. If the skill only shows "
    "it to explain a command or format, it is `other`. `item` is the candidate's number.")
FINAL_SCHEMA = _object({"items": _array(_object({
    "item": {"type": "integer"}, "label": {"type": "string", "enum": ["own", "other"]},
    "reason": {"type": "string"}}))})

# --- Candidates found by code (step 3) ----------------------------------------------------------------

CH_LINE = re.compile(r"slack|channel|post|notify|announce|alert|teams|discord|note|update|message|ping|escalat|"
                     r"status", re.I)
CUR_LINE = re.compile(r"amount|price|cost|currency|figure|budget|invoice|pay|report|total|fee", re.I)
KEY_LINE = re.compile(r"jira|project|board|issue|ticket|space|queue", re.I)
ISSUE_KEY = re.compile(r"\b([A-Z][A-Z0-9]{1,9})-\d+\b")
ISSUE_KEY_GENERIC = {"PROJ", "ABC", "KEY", "TEST", "DEMO", "ISSUE", "JIRA", "TICKET", "XXX", "FOO", "BAR", "EX",
                     "TASK", "BUG", "PR", "ID", "UTF", "ISO", "RFC", "CVE", "SHA", "MD"}
EXAMPLE_LINE = re.compile(r"\be\.g\.|for example|for instance|\bexample\b|\bsample\b|\bplaceholder\b|\bsuch as\b", re.I)
STRONG = ("tenant", "internal host", "bucket")  # count from code alone; other classes need the model too
# Code scans every file of the generalized skill for shapes, not only what fits in the judge's budget: a value past
# the budget still counts. Files over this are not read (a skill is text; this only bounds untrusted input).
MAX_SCAN_BYTES = 8 * 1024 * 1024


def code_candidates(sources: dict[str, str]) -> dict[str, tuple[str, str]]:
    """{value: (class, line)} for shape-identifiable values in the skill's own text: not in its test or
    credit files, and not on a line that says it shows an example."""
    found: dict[str, tuple[str, str]] = {}
    for path, text in sources.items():
        if TEST_FILE.search(path) or CREDIT_FILE.search(path):
            continue
        for line in text.splitlines():
            if EXAMPLE_LINE.search(line):
                continue
            shown = line.strip()[:200]
            pats = [(TENANT, "tenant"), (INTERNAL, "internal host"), (PRIVATE_IP, "private ip"), (BUCKET, "bucket")]
            if CH_LINE.search(line):
                pats.append((CHANNEL, "channel"))
            for pat, cls in pats:
                for m in pat.finditer(line):
                    value = m.group(0).rstrip(".-_")  # not the full stop that ends a sentence
                    if not EXAMPLE.search(value):
                        found.setdefault(value, (cls, shown))
            for m in re.finditer(r"\b(?:Africa|America|Asia|Atlantic|Australia|Europe|Indian|Pacific)/[A-Z][A-Za-z_]+\b",
                                 line):
                found.setdefault(m.group(0), ("time zone", shown))
            if CUR_LINE.search(line):
                for m in re.finditer(r"\b[A-Z]{3}\b", line):
                    if m.group(0) in CURRENCY:
                        found.setdefault(m.group(0), ("currency", shown))
            if KEY_LINE.search(line):
                for m in ISSUE_KEY.finditer(line):
                    if m.group(1) not in ISSUE_KEY_GENERIC:
                        found.setdefault(m.group(1), ("project key", shown))
    return found


def real_replacements(root: Path, report: Path) -> list[dict[str, Any]]:
    """Each distinct value generalize replaced that looks like one user's own, as {category, token, masked, where,
    places}: not filler, not in a test file, not on an example email domain, and for credentials only a literal that
    could be a real secret. A value repeated in the skill is one setting to move out, so it is listed once: `where`
    is its first place (path:line) and `places` all of them. `masked` is the first place's line with every value
    generalize found on it replaced by its category, not only this one: it is sent to the judge."""
    findings = json.loads(Path(report).read_text(encoding="utf-8"))["findings"]
    lines: dict[tuple[str, int], str] = {}
    tokens: dict[tuple[str, int], list[tuple[str, str]]] = {}  # every value generalize found on each line
    for f in findings:
        place = (f["file"], f["line"])
        if place not in lines:
            try:
                lines[place] = (Path(root) / f["file"]).read_text(encoding="utf-8").splitlines()[f["line"] - 1]
            except (OSError, IndexError, UnicodeDecodeError):
                lines[place] = ""
        line = lines[place]
        token = re.split(r"[\s'\"`,;)\]]", line[max(0, f["column"] - 1):] + " ", maxsplit=1)[0] if line else ""
        token = token.rstrip(".:!?")  # the sentence's punctuation, not the value's ("mail a@b.io.")
        if token:
            tokens.setdefault(place, []).append((token, f["category"]))
        f["_token"] = token

    def masked(place: tuple[str, int]) -> str:
        line = lines[place]
        for token, category in sorted(tokens.get(place, ()), key=lambda t: -len(t[0])):
            line = line.replace(token, f"[{category}]")
        return line.strip()[:200]

    kept: dict[tuple[str, str], dict[str, Any]] = {}
    for f in findings:
        token = f["_token"]
        if f["status"] != "replaced" or TEST_FILE.search(f["file"]) or not token:
            continue
        if FILLER.search(token) or EXAMPLE.search(token):
            continue
        m = EMAIL.search(token)
        if f["category"] == "email" and (not m or EXAMPLE_EMAIL_DOMAINS.search(m.group(1))):
            continue
        if f["category"] == "credential" and not looks_like_secret(token.split("=")[-1].strip("\"'")):
            continue
        place = f"{f['file']}:{f['line']}"
        # One value however it is written: `Priya@QuillonBio.com` and `priya@quillonbio.com` are
        # one setting, as _same compares the model's and code's candidates. A credential keeps its
        # case: two keys that differ only in case are two keys.
        key = (f["category"], token if f["category"] == "credential" else _same(token))
        entry = kept.get(key)
        if entry is None:
            kept[key] = {"category": f["category"], "token": token,
                                            "masked": masked((f["file"], f["line"])), "where": place, "places": [place]}
        elif place not in entry["places"]:
            entry["places"].append(place)
    return sorted(kept.values(), key=lambda e: (e["category"], e["token"]))


# --- Scoring ------------------------------------------------------------------------------------------

def where(sources: dict[str, str], value: str) -> str:
    """`path:line` of the value's first occurrence in the skill's sources, or "" if it is not there."""
    found = places_of(sources, value, 1)
    return found[0] if found else ""


def places_of(sources: dict[str, str], value: str, limit: int = 50) -> list[str]:
    """`path:line` of each line the value is on, in the skill's sources, at most `limit`. Not inside
    a longer word: `NOK` is not in `NOKIA`, while `priya@quillonbio.com` is in `priya@quillonbio.com.`"""
    if not value:
        return []
    # A boundary only where the value itself starts or ends with a word character.
    pattern = re.compile((r"(?<!\w)" if re.match(r"\w", value) else "") + re.escape(value)
                         + (r"(?!\w)" if re.search(r"\w$", value) else ""))
    found: list[str] = []
    for path, text in sources.items():
        for match in pattern.finditer(text):
            if len(found) >= limit:
                return found
            place = f"{path}:{text.count(chr(10), 0, match.start()) + 1}"
            if place not in found:
                found.append(place)
    return found


def _same(value: str) -> str:
    """A candidate as compared with the others: `s3://Bucket.` and `s3://bucket` are one value."""
    return value.strip().rstrip(".,;:!?/)'\"`").lower()


def _labels(answer: dict[str, Any], count: int) -> dict[int, str] | None:
    """The final question's label for each candidate 1..count, or None unless every candidate has exactly one
    usable label: a missing, repeated, out-of-range or unknown answer is not read as `other`."""
    labels: dict[int, str] = {}
    for a in _items(answer, "items"):
        item, label = a.get("item"), a.get("label")
        if not _is_int(item) or not 1 <= item <= count or item in labels or label not in ("own", "other"):
            return None
        labels[item] = label
    return labels if len(labels) == count else None


def score(skill: Skill, judge: Any) -> dict[str, Any]:
    """Separation for one skill. `judge` is a metaskill.evaluate.judge.Judge (ask, _material).

    Returns `separation` (band of `count`), `count`, `counted`, `others` (judged not the organization's own)
    and `review` (flagged, not countable), each a list of {value, class, source, where, places}; and `left_out`, the
    files the judge did not see whole (the budget, Judge.max_chars), which code still scanned. Or `error`, also when
    the judge does not label every candidate once, twice in a row. Generalize's credentials and phone numbers appear
    as `[credential #n]`: their values are never returned or sent. A value counts once however often it appears."""
    tmp = Path(tempfile.mkdtemp())
    try:
        result = generalize_skill(skill.path, output_path=tmp / "g")
        if result.get("status") == "error":
            return {"separation": None, "error": "generalize: " + str(result.get("error", ""))[:120]}
        replacements = real_replacements(skill.path, tmp / "g" / "findings.json")
        generalized = Skill.load(tmp / "g" / "generalized-skill")
        sources, left_out = judge._material(generalized)
        sources = {p: t for p, t in sources.items() if p != "config.json"}
        everything, unread = _read_sources(generalized, max_bytes=MAX_SCAN_BYTES)
        everything = {p: t for p, t in everything.items() if p != "config.json"}
        left_out = sorted(set(left_out) | set(unread))
        data = judge.ask(f"{INSTRUCTIONS}{_NUMBERED_NOTE}", _render(sources), SCHEMA, "rate")
        names = {str(x.get("name", "")).strip("`") for x in _items(data, "settings") if locate(sources, x.get("quote"))}
        review: list[dict[str, str]] = []
        cands: dict[str, tuple[str, str, str]] = {}
        known: dict[str, str] = {}  # each candidate by _same, so one value spelt two ways is asked about once
        at: dict[str, str] = {}  # where each candidate is
        for f in _items(data, "fixed"):
            v, k, q = str(f.get("value", "")).strip(), f.get("kind"), str(f.get("quote", ""))
            if (k not in KINDS or not v or not locate(sources, q) or v not in q or v in names
                    or only_in_tests(sources, v) or only_in_credits(sources, v)):
                continue
            cls = counts(v, k, q)
            if cls and _same(v) not in known:
                known[_same(v)] = v
                cands[v] = (cls, q.strip()[:200], "model")
            elif cls:
                continue
            else:
                review.append({"value": v, "class": str(k), "source": "model", "where": where(everything, v)})
        direct = []
        places: dict[str, list[str]] = {}  # every place of a value generalize replaced, by value or stand-in
        for r in replacements:
            if r["category"] not in ("credential", "phone"):
                # emails, paths, hosts, repositories
                direct.append({"value": r["token"], "class": r["category"], "source": "generalize",
                               "where": r["where"], "places": r["places"]})
                continue
            # Keyed by a stand-in: the value is never put in the question.
            stand_in = f"[{r['category']} #{len(cands) + 1}]"
            cands.setdefault(stand_in, (f"replaced by generalize: {r['category']}", r["masked"], "generalize"))
            at[stand_in], places[stand_in] = r["where"], r["places"]
        for v, (cls, line) in code_candidates(everything).items():
            if _same(v) in known:
                first = known[_same(v)]
                cands[first] = (cands[first][0], cands[first][1], "both")
            elif cls in STRONG:
                known[_same(v)] = v
                cands[v] = (cls, line, "code")
        own: list[dict[str, str]] = []
        others: list[dict[str, str]] = []
        if cands:
            items = list(cands.items())
            listed = "\n".join(f"{i}. {v!r} ({cls}) on the line: {line}"
                               for i, (v, (cls, line, _)) in enumerate(items, 1))
            about = f"Skill name: {skill.name}\nSkill description: {getattr(skill, 'description', '')}"
            material = (f"<skill>\n{about}\n</skill>\n<candidates>\n{listed}\n</candidates>\n"
                        f"<material>\n{_render(sources)}\n</material>")
            labels = _labels(judge.ask(FINAL, material, FINAL_SCHEMA, "rate"), len(items))
            if labels is None:  # asked once more, saying what was wrong
                again = (f"{FINAL}\n\nYour previous reply did not label every candidate exactly once. Reply with "
                         f"exactly {len(items)} items, one for each candidate number from 1 to {len(items)}.")
                labels = _labels(judge.ask(again, material, FINAL_SCHEMA, "rate"), len(items))
            if labels is None:
                return {"separation": None, "error": "the judge did not label every candidate once"}
            for i, (v, (cls, _, src)) in enumerate(items, 1):
                entry = {"value": v, "class": cls, "source": src, "where": at.get(v) or where(everything, v),
                         "places": places.get(v) or places_of(everything, v)}
                (own if labels[i] == "own" else others).append(entry)
        counted = direct + own
        return {"separation": band(len(counted)), "count": len(counted), "counted": counted, "others": others,
                "review": review, "left_out": left_out}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
