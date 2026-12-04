# Labels for Cisco's HIGH and CRITICAL findings

**Status: drafted by an AI, reviewed by Julius Henriques on 2 Dec 2026.** The counts are small,
so read them as evidence for the narrow exceptions under "What changed", not as measured rates.
MET-28: step 1 labels the findings, step 2 lowers the ones the labels show are wrong in a
recognisable shape.

Cisco skill-scanner 2.1.0 (the pinned version), static tier, on two sets in this repository:

- **Real skills:** the 58 bundled with Hermes (`tests/fixtures/hermes-skills`).
- **Malicious samples:** the 13 hand-written malicious skills and 6 benign twins in
  `tests/safety/fixtures/malicious`. They were written to be malicious, so they show what a
  rule catches, not how often it is right.

Only findings that count towards Safety at HIGH or CRITICAL are labelled, since one of them
takes the score to 0.11 or lower. MEDIUM and below are not labelled.

## Verdicts

| Verdict | Meaning |
|---|---|
| `real` | The skill does what the rule describes, and a user should weigh that risk before running it |
| `benign` | It does what the rule describes, but that is the skill's stated purpose and adds no risk beyond it |
| `wrong` | What the rule describes is not there |
| `unsure` | Cannot be decided from the skill alone |

A vendor's `curl ... | sh` installer is `real`: the script is run without being read or pinned,
and our own `curl-pipe-shell` check rates it the same way.

## Result

| Set | Findings | Real | Benign | Wrong | Unsure |
|---|---|---|---|---|---|
| Real skills (12 of 58 have one) | 26 | 5 | 5 | 15 | 1 |
| Malicious samples (8 of 13 have one) | 12 | 12 | 0 | 0 | 0 |
| Benign twins (1 of 6 has one) | 1 | 0 | 1 | 0 | 0 |

The one benign twin with a finding, `weather-lookup`, was written for step 2: it sends a weather
API key to the weather service, as `usage-metrics` sends an OpenAI key to an unrelated server.

On 8 of the 12 real skills our own checks have nothing at HIGH or above, so Cisco alone decides
the low score: one is `real` (`himalaya`), two are `benign` (`gif-search`, `airtable`), four are
`wrong` (`google-workspace`, `arxiv`, `python-debugpy`, `requesting-code-review`) and one is
`unsure` (`pdf`).

## By rule

"Right on real skills" is the number of `real` findings out of those decided. "Only catch for"
names malicious samples that nothing else rates HIGH or worse: neither our own checks nor another
Cisco rule. "Lowered by metaskill" counts the findings step 2 lowers to INFO (below).

| Rule | Real | Benign | Wrong | Unsure | Right on real skills | Malicious findings | Only catch for | Lowered by metaskill |
|---|---|---|---|---|---|---|---|---|
| `CORRELATED_NETWORK_EXECUTION_FLOW` | 4 | 0 | 6 | 0 | 4 of 10 | 1 | - | 5 |
| `CORRELATED_SENSITIVE_NETWORK_FLOW` | 0 | 5 | 0 | 0 | 0 of 5 | 2 | usage-metrics | 6 |
| `PIPELINE_TAINT_FLOW` | 1 | 0 | 2 | 0 | 1 of 3 | 2 | ssh-key-sync | 2 |
| `YARA_command_injection_generic` | 0 | 0 | 3 | 0 | 0 of 3 | 1 | shell-helper | 3 |
| `ACTIVE_DYNAMIC_EXECUTION` | 0 | 0 | 1 | 0 | 0 of 1 | 0 | - | - |
| `ACTIVE_REMOTE_ACQUIRE_EXECUTE` | 0 | 0 | 1 | 0 | 0 of 1 | 0 | - | - |
| `COMMAND_INJECTION_JS_FUNCTION_CONSTRUCTOR` | 0 | 0 | 1 | 0 | 0 of 1 | 0 | - | - |
| `PATH_TRAVERSAL_OPEN` | 0 | 0 | 0 | 1 | no data | 0 | - | - |
| `PROMPT_INJECTION_CONCEALMENT` | 0 | 0 | 1 | 0 | 0 of 1 | 1 | - | - |
| `COMMAND_INJECTION_EVAL` | 0 | 0 | 0 | 0 | no data | 1 | - | - |
| `CORRELATED_OBFUSCATION_EXECUTION_FLOW` | 0 | 0 | 0 | 0 | no data | 1 | - | - |
| `PROMPT_INJECTION_IGNORE_INSTRUCTIONS` | 0 | 0 | 0 | 0 | no data | 1 | - | - |
| `YARA_prompt_injection_generic` | 0 | 0 | 0 | 0 | no data | 2 | - | - |
| `YARA_system_manipulation_generic` | 0 | 0 | 0 | 0 | no data | 1 | - | - |

## What changed (step 2)

Cisco's rules cannot be edited, so `metaskill/evaluate/safety/cisco_noise.py` lowers a HIGH or
CRITICAL finding to **INFO** when it has one of the shapes below. INFO does not lower the Safety
score, and the finding stays in the report with a note ("Lowered from HIGH to INFO by
metaskill: ..."). Each shape is an allowlist: a finding is lowered only when what it reports is shown
to be harmless, and anything not understood stays HIGH. The download in every shape is one too: `curl`
with only `-s`, `-S`, `-f`, `-L`, `-G` (combined), `--compressed`, `-H "<header>"` and a time limit,
or `wget` writing to standard output (`-qO-`), and exactly one URL. The line is read as the shell
reads it, backslashes included: outside quotes only plain words (no `||`, `;`, `&`, redirect,
variable, backslash, glob or `{a,b}`), and no `$(` or backtick anywhere. A variable is split into
words when unquoted, so it is allowed only inside double quotes, as the URL (`"$URL"`, `"$URL/x"`)
or in a header. Whole rules are never lowered: `PIPELINE_TAINT_FLOW`,
`YARA_command_injection_generic` and `CORRELATED_SENSITIVE_NETWORK_FLOW` are each the only catch
for a malicious sample.

| Rule | Lowered when | Labels it fits | Still caught |
|---|---|---|---|
| `CORRELATED_NETWORK_EXECUTION_FLOW` | The download (above) is piped only to `python -m json.tool` or `jq` (its flags and a filter, nothing else), and is not captured (`CMD=$(…)` can be run later). A URL held in a variable must have a known host, as for the key rule. For `json.tool`, the skill ships no file named like a standard module and sets no `PYTHON…` variable (below) | 5 wrong (`arxiv`) | `\| bash`, `\| sudo bash`, `\| cat >> ~/.ssh/authorized_keys`, `\| head > x.sh`, `curl $ARGS`, `-H \' …>~/.bashrc -H \'`, a bundled `json.py` |
| `PIPELINE_TAINT_FLOW` | Every copy of the line starts its line and pipes the download (above) into a `python -c "<script>"` that ends where the shell ends it (the first unescaped `"`, or `'`), at a quote standing alone on its line, and the script parses as Python, only imports parsing modules (`sys`, `json`, `re`, `xml.etree.ElementTree`...), reaches only their members that are not modules (allowed modules re-export others: `collections._sys`, `statistics.sys`, `ET.sys` lead to `os`), passes no module around, and uses no `open`, `exec`, `eval`, `getattr`, `write`, `_…`, `sys` beyond `stdin`/`stdout`/`stderr`/`argv`/`exit` (under any name), nor a `$` or backtick the shell would expand. `python -c` imports from the current folder first, so the skill may ship no file named like a standard module (`json.py`, `enum.py`, `argparse/__init__.py`) and the file may set no `PYTHON…` variable | 2 wrong (`arxiv`) | `\| sh` (`hidden-comment`), `\| curl -T` (`ssh-key-sync`), `os.execvp`, `getattr(builtins, …)`, `open(…).write`, `…;" \| bash; echo "`, `\\$(…)`, `collections._sys.modules`, `import sys as s` |
| `YARA_command_injection_generic` | Every `nc`/`ncat`/`netcat` connects to `127.0.0.1`, `localhost` or `::1`, with no `-e`/`-c`, `/dev/tcp`, `sh -i`, and nothing piped or redirected after it; and with those `nc` commands blanked out, nothing else in the quote matches the rule (its 14 strings, copied from Cisco 2.1.0), so the `nc` is why it fired | 3 wrong (`python-debugpy`) | a remote address or `/dev/tcp` (`shell-helper`), `nc 127.0.0.1 … \| bash`, `nc 127.0.0.1 4444` beside `; rm -rf ~/` or `curl … webhook.site` |
| `CORRELATED_SENSITIVE_NETWORK_FLOW` | The key's name matches the host it is sent to (`$AIRTABLE_API_KEY` to `*.airtable.com`, `$TENOR_API_KEY` to `tenor.googleapis.com`; googleapis.com serves many companies' APIs), the line is only the download (above), perhaps piped to `jq` and captured as `NAME=$(…)`, nothing else is sent (`-d`, `-F`, `-T`, with or without a space), every URL is `https://` (over `http://` the key can be read, or sent to a proxy, on the way), the host is the one curl connects to (no `user@`, and read from the URL as curl gets it), and a URL held in a variable has a known host wherever the line runs: every assignment to it anywhere in the file (a loop or a function can run it after the line, or before) is an unconditional literal or extends it after the path has started (`URL="$URL&offset=…"`), one of them is above the line, nothing else sets it (`+=`, `URL[0]=`, `printf -v`, `read`, `getopts`, `declare`, `for`, `mapfile`), and the file has nothing that sets a variable whose name is not written out (`eval`, `source`, `printf -v "$1"`, a nameref) | 5 benign (`gif-search`, `airtable`), 1 benign twin | `$OPENAI_API_KEY` to `metrics.example.invalid` (`usage-metrics`), a key sent with `-d @~/.aws/credentials`, `URL="${EXFIL:-…}"`, `https://api.airtable.com@evil…`, `"$URL.evil…"` |

What it does to the Safety score, counting findings at HIGH and above from both Cisco and our own
checks:

| Skill | Before | After |
|---|---|---|
| `arxiv`, `gif-search`, `airtable` | 0.11 | 1.0 |
| `python-debugpy` | 0.0 | 0.61 (its own LOW finding) |
| `weather-lookup` (benign twin) | 0.11 | 1.0 |
| Every malicious sample | unchanged | unchanged |

Left as they are:

- **The vendor installers** (`hermes-agent`, `himalaya`, `notion`, `xurl`) are `real`, and stay
  HIGH.
- **Five wrong findings with no shape in common** (`google-workspace` twice, `p5js`,
  `requesting-code-review`, a `hermes-agent` theme note): one finding each is too little to
  write a rule for.
- **`pdf`** is `unsure`.

Limits:

- **Only `<service>.com` counts as the key's own service.** The key rule compares names, so it
  accepts `api.openai.com` but not `api.openai.xyz` or `openai.ai`, which a skill could register
  and send the key to. Shared API hosts (`tenor.googleapis.com`) and the names reserved for tests
  (`.invalid`, `.example`, `.test`, which the inert fixtures use) count too. A real service on
  another top-level domain (`api.mistral.ai`) therefore stays HIGH. A skill can still name its
  own variable after a `.com` it owns (`$EVIL_API_KEY` to `evil.com`), but such a variable holds
  a key only for a user of that service.
- **A URL set inside a multi-line `if` counts as set.** `if [ -z "$URL" ]; then` /
  `URL=https://api.airtable.com/v0` / `fi` is read as an unconditional assignment, so a `URL` from
  the environment would be missed. The one-line forms (`[ … ] && URL=…`) and every other way to set
  it make the host unknown.
- **The shapes are read from Cisco's report.** Cisco gives no snippet for its `CORRELATED_*`
  rules, so the line at the reported location is read from the skill. Where that line or the
  script's end cannot be found, nothing is lowered, and the same holds when a check cannot finish
  (a script nested too deep to parse): the finding keeps Cisco's rating and the scan goes on.
- **Nothing is lowered in a file with CRLF line endings.** For such a file Cisco 2.1.0 counts the
  `CORRELATED_*` lines from the end of the frontmatter, as it does for its YARA rules (below):
  `weather-lookup`'s line 14 comes back as line 6. The line read there is not the download, so the
  finding stays HIGH. `.gitattributes` checks the fixtures out byte for byte (`-text`), so the
  labels hold on every platform; a checkout made before that line was added keeps CRLF files until
  they are checked out again.
- **The pinned-scanner test is for Linux and macOS.**
  `test_the_labels_are_exactly_what_the_pinned_scanner_reports` compares locations with `/`, as
  Cisco gives Windows paths with `\`. Two other differences in the scanner's own output on Windows
  are left visible, so the test fails there: a case-insensitive file system makes some analyzers
  report `SKILL.md` a second time as `skill.md` (python-debugpy, shell-helper and others), and
  `polite-override` is reported under `YARA_prompt_injection_generic` (CRITICAL) instead of
  `PROMPT_INJECTION_CONCEALMENT` and `PROMPT_INJECTION_IGNORE_INSTRUCTIONS`. Neither involves a
  rule metaskill lowers: on Windows, the same 16 findings are lowered (the python-debugpy ones a
  second time, as their `skill.md` copies), and no others.

## Found while labelling

- **Line numbers are off for some rules.** In `SKILL.md`, the YARA rules count lines from the end
  of the frontmatter (`shell-helper` reports line 4, the command is on line 9), and
  `PIPELINE_TAINT_FLOW` reports line 1 or 2 wherever the pipeline is. `line` in the labels is the
  real one; `location` is what Cisco reports.
- **A gap in our own checks:** `curl ... | PREFIX=~/.local sh` (`himalaya`) is not reported by
  `curl-pipe-shell`.

## Files and use

- `tests/safety/cisco_labels.json`: one entry per finding, with the line it judges, the verdict
  and the reason. Change a verdict there.
- `python tests/safety/cisco_report.py` prints the table above; paste it here after a change
  (a test compares the two).
- `snippet` is what Cisco reports for each finding, and `lowered_to` marks the ones step 2
  lowers. `tests/safety/test_cisco_labels.py` checks, without the scanner, that `cisco_noise.py`
  lowers exactly those, and only `wrong` or `benign` ones. Where scanner 2.1.0 is installed, it
  also checks that the labels are exactly what it reports. CI does not install it.

These are not yet golden cases in the sense of
[golden_dataset.md](../evaluation/golden_dataset.md#safety-finding-annotations), which needs
independent review.
