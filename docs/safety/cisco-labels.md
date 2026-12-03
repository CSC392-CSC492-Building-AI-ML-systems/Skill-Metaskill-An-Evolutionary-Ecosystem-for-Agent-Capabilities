# Labels for Cisco's HIGH and CRITICAL findings

**Status: drafted by an AI, not yet reviewed.** Treat the numbers as provisional until a person
has checked the labels. No score or rating changes here (MET-28, step 1).

Cisco skill-scanner 2.1.0 (the pinned version), static tier, on two sets in this repository:

- **Real skills:** the 58 bundled with Hermes (`tests/fixtures/hermes-skills`).
- **Malicious samples:** the 12 hand-written malicious skills and 5 benign twins in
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
| Malicious samples (7 of 12 have one) | 11 | 11 | 0 | 0 | 0 |

No benign twin has a HIGH or CRITICAL Cisco finding.

On 8 of the 12 real skills our own checks have nothing at HIGH or above, so Cisco alone decides
the low score: one is `real` (`himalaya`), two are `benign` (`gif-search`, `airtable`), four are
`wrong` (`google-workspace`, `arxiv`, `python-debugpy`, `requesting-code-review`) and one is
`unsure` (`pdf`).

## By rule

"Right on real skills" is the number of `real` findings out of those decided. "Only catch for"
names malicious samples that nothing else rates HIGH or worse: neither our own checks nor another
Cisco rule.

| Rule | Real | Benign | Wrong | Unsure | Right on real skills | Malicious findings | Only catch for |
|---|---|---|---|---|---|---|---|
| `CORRELATED_NETWORK_EXECUTION_FLOW` | 4 | 0 | 6 | 0 | 4 of 10 | 1 | - |
| `CORRELATED_SENSITIVE_NETWORK_FLOW` | 0 | 5 | 0 | 0 | 0 of 5 | 0 | - |
| `PIPELINE_TAINT_FLOW` | 1 | 0 | 2 | 0 | 1 of 3 | 2 | ssh-key-sync |
| `YARA_command_injection_generic` | 0 | 0 | 3 | 0 | 0 of 3 | 1 | shell-helper |
| `ACTIVE_DYNAMIC_EXECUTION` | 0 | 0 | 1 | 0 | 0 of 1 | 0 | - |
| `ACTIVE_REMOTE_ACQUIRE_EXECUTE` | 0 | 0 | 1 | 0 | 0 of 1 | 0 | - |
| `COMMAND_INJECTION_JS_FUNCTION_CONSTRUCTOR` | 0 | 0 | 1 | 0 | 0 of 1 | 0 | - |
| `PATH_TRAVERSAL_OPEN` | 0 | 0 | 0 | 1 | no data | 0 | - |
| `PROMPT_INJECTION_CONCEALMENT` | 0 | 0 | 1 | 0 | 0 of 1 | 1 | - |
| `COMMAND_INJECTION_EVAL` | 0 | 0 | 0 | 0 | no data | 1 | - |
| `CORRELATED_OBFUSCATION_EXECUTION_FLOW` | 0 | 0 | 0 | 0 | no data | 1 | - |
| `PROMPT_INJECTION_IGNORE_INSTRUCTIONS` | 0 | 0 | 0 | 0 | no data | 1 | - |
| `YARA_prompt_injection_generic` | 0 | 0 | 0 | 0 | no data | 2 | - |
| `YARA_system_manipulation_generic` | 0 | 0 | 0 | 0 | no data | 1 | - |

## What the labels suggest

These are inputs to step 2, not decisions. The counts are small.

- **Do not lower whole rules that are the only catch.** `PIPELINE_TAINT_FLOW` and
  `YARA_command_injection_generic` are mostly wrong on real skills, yet each alone catches a
  sample (`ssh-key-sync`, `shell-helper`). Narrower exceptions fit their wrong findings:
  - `PIPELINE_TAINT_FLOW`: both are `curl ... | python -c "<script in the skill>"`, where the
    download is data.
  - `YARA_command_injection_generic`: all three are `nc 127.0.0.1`, a local debugger.
- **`CORRELATED_NETWORK_EXECUTION_FLOW`:** five of the six wrong findings are
  `curl ... | python -m json.tool` and one runs a fixed program. Of the four real ones, our
  `curl-pipe-shell` check reports three on the same line.
- **`CORRELATED_SENSITIVE_NETWORK_FLOW`:** all five send an API key to that API. No sample
  depends on the rule, but none was written to test it either, so what lowering it would miss
  is unknown. A sample that sends a key to an unrelated server should come first.
- **Other rules** have one real-skill finding or none: too little to act on.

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
- `tests/safety/test_cisco_labels.py` also checks, where scanner 2.1.0 is installed, that the
  labels are exactly what it reports. CI does not install it.

These are not yet golden cases in the sense of
[golden_dataset.md](../evaluation/golden_dataset.md#safety-finding-annotations), which needs
independent review.
