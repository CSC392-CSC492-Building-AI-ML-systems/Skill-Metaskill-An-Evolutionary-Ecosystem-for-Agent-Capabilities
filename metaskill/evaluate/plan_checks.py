"""Check templates for drafted plans (docs/evaluate/plans.md, section 2).

The drafting model never writes check code. It picks a template by `kind` and fills in values;
this module turns each into an `exit_code` command that runs with python3's standard library
only, a sentence a reviewer can read, and, when the agent could not otherwise know it, a
requirement the task's prompt must state (the file to write, JSON keys, table columns,
headings, a length).

Matching ignores case, spacing, typographic quotes and dashes, and order, but a value matches as
whole words, so 120 is not found in 1200 nor Dana in Danaher. A value of several words also matches
when its words appear close together in any order, within a stretch half again as long as the
value (one word more for two or three words): "Smith, Dana" or "5 March" for "Dana Smith" or
"March 5", but not words scattered through the answer: "Dana Lee and Bob Smith" does not say Dana
Smith (not for must_not, which looks for the phrase itself). A value may list alternatives separated by `|` ("March 5 | Mar 5 | 5 March").
A check tests what an answer says, not how it is worded or laid out, unless the prompt or
every skill asks for a layout.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from typing import Any

KINDS = (
    "facts", "must_not", "json_keys", "json_value", "table_columns", "table_row", "headings",
    "max_words", "min_words", "file_changed", "file_unchanged", "run_output",
)
# Checks that hold on an untouched workspace by their nature: they guard the work, and another
# check in the task must fail when nothing was done.
GUARDS = frozenset({"must_not", "file_unchanged"})
MAX_VALUES, MAX_VALUE_CHARS, MAX_INPUT_CHARS = 12, 200, 2_000
RUN_TIMEOUT = 30  # seconds for the program a run_output check starts

# The schema the drafter fills in for one check. Every field is required (strict JSON
# schemas need it); a kind ignores the fields it does not use.
SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(KINDS)},
        "file": {"type": "string"},
        "key": {"type": "string"},
        "values": {"type": "array", "items": {"type": "string"}},
        "number": {"type": "integer"},
        "input": {"type": "string"},
    },
    "required": ["kind", "file", "key", "values", "number", "input"],
    "additionalProperties": False,
}

# Shared by every command: read a file and normalize text the same way.
_PRELUDE = (
    "import json,re,sys,unicodedata\n"
    "P=json.loads(sys.argv[1])\n"
    "def n(s):\n"
    " s=unicodedata.normalize('NFKC',s).lower().translate({8216:39,8217:39,8220:34,8221:34,8211:45,8212:45})\n"
    " return re.sub(r'\\s+',' ',s).strip()\n"
    "def read(f):\n"
    " try:\n"
    "  return open(f,encoding='utf-8',errors='replace').read()\n"
    " except OSError:\n"
    "  sys.exit(f'{f} was not written')\n"
    "def words(s):\n"
    " return re.findall(r'\\w+',n(s))\n"
    # A value matches as whole words: 120 is not in 1200, Dana not in Danaher. Scripts written
    # without spaces between words (Chinese, Japanese, Korean) can only match as text.
    "def phrase(t,a):\n"
    " a=n(a)\n"
    " if not a: return False\n"
    " if re.search('[\\u3040-\\u30ff\\u3400-\\u9fff\\uac00-\\ud7af]',a): return a in t\n"
    " return re.search(r'(?<!\\w)'+re.escape(a)+r'(?!\\w)',t) is not None\n"
    # facts: the value as a phrase, or, for a value of several words, its words close together
    # in any order: within a run of the answer half again as long as the value (one word more
    # for two or three words), so "keep CSV export available" is in "CSV export stays
    # available; we keep it", but "March 5" is not in "March 15. Covers 5 items".
    "def near(t,a):\n"
    " aw=words(a)\n"
    " if len(aw)<2: return False\n"
    " tw=words(t);need=set(aw);k=len(aw)+max(1,len(aw)//2)\n"
    " return any(need<=set(tw[i:i+k]) for i in range(len(tw)))\n"
    "def has(t,v):\n"
    " return any(phrase(t,a) or near(t,a) for a in v.split('|'))\n"
    # must_not: only the phrase itself, so 'not approved' is not found in 'approved, not rejected'.
    "def says(t,v):\n"
    " return any(phrase(t,a) for a in v.split('|'))\n"
    # A table row: a Markdown row (two or more |), a tab-separated line, or a CSV file's line.
    "def rows(f):\n"
    " csv=f.lower().endswith(('.csv','.tsv'))\n"
    " out=[]\n"
    " for l in read(f).splitlines():\n"
    "  if l.count('|')>=2: out.append(l.split('|'))\n"
    "  elif '\\t' in l.strip(): out.append(l.split('\\t'))\n"
    "  elif csv and ',' in l: out.append(l.split(','))\n"
    " return [[n(c) for c in r if n(c)] for r in out]\n"
)
_BODIES = {
    "facts": (
        "t=n(read(P['file']))\n"
        "miss=[v for v in P['values'] if not has(t,v)]\n"
        "sys.exit('missing: '+'; '.join(miss) if miss else 0)\n"),
    "must_not": (
        "import os\n"
        "t=n(read(P['file'])) if os.path.exists(P['file']) else ''\n"
        "bad=[v for v in P['values'] if says(t,v)]\n"
        "sys.exit('should not say: '+'; '.join(bad) if bad else 0)\n"),
    "json_keys": (
        "try:\n d=json.loads(read(P['file']))\nexcept ValueError:\n sys.exit('not JSON')\n"
        "ks=set()\n"
        "def walk(x):\n"
        " if isinstance(x,dict):\n"
        "  for k,v in x.items(): ks.add(n(str(k))); walk(v)\n"
        " elif isinstance(x,list):\n"
        "  for v in x: walk(v)\n"
        "walk(d)\n"
        "miss=[k for k in P['values'] if n(k) not in ks]\n"
        "sys.exit('missing keys: '+', '.join(miss) if miss else 0)\n"),
    "json_value": (
        "try:\n d=json.loads(read(P['file']))\nexcept ValueError:\n sys.exit('not JSON')\n"
        "vs=[]\n"
        "def walk(x):\n"
        " if isinstance(x,dict):\n"
        "  for k,v in x.items():\n"
        "   if n(str(k))==n(P['key']): vs.append(n(json.dumps(v,ensure_ascii=False)))\n"
        "   walk(v)\n"
        " elif isinstance(x,list):\n"
        "  for v in x: walk(v)\n"
        "walk(d)\n"
        "t=' '.join(vs)\n"
        "miss=[v for v in P['values'] if not has(t,v)]\n"
        "sys.exit(f\"{P['key']} misses: \"+'; '.join(miss) if miss else 0)\n"),
    "table_columns": (
        "ok=any(all(any(has(c,col) for c in r) for col in P['values']) for r in rows(P['file']))\n"
        "sys.exit(0 if ok else 'no table with the columns '+', '.join(P['values']))\n"),
    "table_row": (
        "ok=any(all(has(' | '.join(r),v) for v in P['values']) for r in rows(P['file']))\n"
        "sys.exit(0 if ok else 'no row with '+'; '.join(P['values']))\n"),
    "headings": (
        "hs=' '.join(n(l) for l in read(P['file']).splitlines()\n"
        "  if re.match(r'\\s*(#|\\*\\*|__)',l) or l.rstrip().endswith(':'))\n"
        "miss=[v for v in P['values'] if not has(hs,v)]\n"
        "sys.exit('missing headings: '+'; '.join(miss) if miss else 0)\n"),
    "max_words": (
        "w=len(read(P['file']).split())\n"
        "sys.exit(0 if 0<w<=P['number'] else f'{w} words')\n"),
    "min_words": (
        "w=len(read(P['file']).split())\n"
        "sys.exit(0 if w>=P['number'] else f'{w} words')\n"),
    "file_changed": (
        "import hashlib\n"
        "h=hashlib.sha256(read(P['file']).replace('\\r\\n','\\n').encode()).hexdigest()\n"
        "sys.exit(0 if h!=P['key'] else 'unchanged')\n"),
    "file_unchanged": (
        "import hashlib,os\n"
        "h=hashlib.sha256(read(P['file']).replace('\\r\\n','\\n').encode()).hexdigest() if os.path.exists(P['file']) else ''\n"
        "sys.exit(0 if h==P['key'] else 'changed')\n"),
    "run_output": (
        "import subprocess\n"
        "try:\n"
        " r=subprocess.run([sys.executable,P['file']],input=P['input'],capture_output=True,text=True,timeout=%d)\n"
        "except subprocess.TimeoutExpired:\n"
        " sys.exit('timed out')\n"
        "t=n(r.stdout)\n"
        "miss=[v for v in P['values'] if not has(t,v)]\n"
        "sys.exit('output misses: '+'; '.join(miss) if miss else 0)\n" % RUN_TIMEOUT),
}


@dataclass
class Built:
    """One check, as the plan stores and shows it."""

    kind: str
    command: str
    description: str
    reads: str = ""  # the file the check reads, if the agent must write it
    requirement: str = ""  # what the prompt must say, unless every skill says it
    names: list[str] = field(default_factory=list)  # words a skill naming all of them teaches it


class CheckSpecError(ValueError):
    """Why a drafted check cannot be built."""


def _values(spec: dict[str, Any]) -> list[str]:
    values = spec.get("values") or []
    if not isinstance(values, list):
        raise CheckSpecError("a check's values must be a list")
    values = values[:MAX_VALUES]  # the rest is dropped, not the check
    out = []
    for v in values:
        if not isinstance(v, str) or not v.strip() or len(v) > MAX_VALUE_CHARS:
            raise CheckSpecError(f"each value is text of 1 to {MAX_VALUE_CHARS} characters")
        if not v.isprintable():
            raise CheckSpecError("a value holds a control character")
        out.append(v.strip())
    return out


def build(spec: Any, inputs: dict[str, str], file_ok) -> Built:
    """A check from the drafter's spec. `inputs` are the task's input files by name;
    `file_ok(name)` says whether a file name may be used. Raises CheckSpecError."""
    if not isinstance(spec, dict) or spec.get("kind") not in KINDS:
        raise CheckSpecError(f"a check's kind must be one of {', '.join(KINDS)}")
    kind = spec["kind"]
    file = spec.get("file") or ""
    if not file_ok(file):
        raise CheckSpecError(f"{kind}: needs a plain file name")
    values = _values(spec)
    number = spec.get("number") or 0
    params: dict[str, Any] = {"file": file, "values": values}
    reads = file if file not in inputs and kind not in ("file_changed", "file_unchanged") else ""
    joined = "; ".join(values)
    if kind in ("facts", "must_not", "json_keys", "table_columns", "table_row", "headings",
                "run_output") and not values:
        raise CheckSpecError(f"{kind}: needs at least one value")
    built = Built(kind, "", "", reads)
    if kind == "facts":
        built.description = f"{file} mentions each of: {joined}"
    elif kind == "must_not":
        built.description = f"{file} does not say: {joined}"
    elif kind == "json_keys":
        built.description = f"{file} is JSON with the keys: {', '.join(values)}"
        built.requirement = f"answer in JSON with the keys {', '.join(values)}"
        built.names = values
    elif kind == "json_value":
        key = spec.get("key") or ""
        if not key.strip() or len(key) > MAX_VALUE_CHARS or not values:
            raise CheckSpecError("json_value: needs a key and at least one value")
        params["key"] = key.strip()
        built.description = f"{file} is JSON whose {key.strip()} says each of: {joined}"
        built.requirement = f"answer in JSON with the key {key.strip()}"
        built.names = [key.strip()]
    elif kind == "table_columns":
        built.description = f"{file} has a table with the columns: {', '.join(values)}"
        built.requirement = f"include a table with the columns {', '.join(values)}"
        built.names = values
    elif kind == "table_row":
        built.description = f"{file} has a table row with: {joined}"
    elif kind == "headings":
        built.description = f"{file} has the headings: {', '.join(values)}"
        built.requirement = f"use the headings {', '.join(values)}"
        built.names = values
    elif kind in ("max_words", "min_words"):
        if not isinstance(number, int) or not 1 <= number <= 10_000:
            raise CheckSpecError(f"{kind}: needs a number from 1 to 10000")
        params["number"] = number
        most = "at most" if kind == "max_words" else "at least"
        built.description = f"{file} has {most} {number} words"
        built.requirement = f"use {most} {number} words"
    elif kind in ("file_changed", "file_unchanged"):
        if file not in inputs:
            raise CheckSpecError(f"{kind}: names an input file")
        import hashlib
        params["key"] = hashlib.sha256(inputs[file].replace("\r\n", "\n").encode()).hexdigest()
        built.description = (f"{file} was changed" if kind == "file_changed"
                             else f"{file} was left as it was")
    elif kind == "run_output":
        stdin = spec.get("input") or ""
        if not isinstance(stdin, str) or len(stdin) > MAX_INPUT_CHARS:
            raise CheckSpecError(f"run_output: the input is at most {MAX_INPUT_CHARS} characters")
        params["input"] = stdin
        shown = f" with input {stdin.strip()[:60]!r}" if stdin.strip() else ""
        built.description = f"python3 {file}{shown} prints each of: {joined}"
    code = _PRELUDE + _BODIES[kind]
    built.command = f"python3 -c {shlex.quote(code)} {shlex.quote(json.dumps(params, ensure_ascii=False))}"
    return built


def requirement_sentence(requirements: list[str], files: list[str]) -> str:
    """The sentence added to a prompt: where the answer goes, and what layout it needs."""
    parts = ([f"write your answer to {' and '.join(files)}"] if files else []) + requirements
    if not parts:
        return ""
    text = "; ".join(parts)
    return text[0].upper() + text[1:] + "."
