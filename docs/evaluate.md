# Skill Evaluation — Design

Status: draft. Items marked **[OPEN]** are not decided yet. Some are implemented provisionally, as described, and may change once decided.

Code lives in `metaskill/evaluate/`. This is Part 2 of the plugin.

## 1. Purpose

Given one or more Skills, produce a comparable, explainable score for each, and rank all skills against each other.

Evaluation is based off the following criteria:

- **Quality**: "Does this skill fulfill and/or exceed expectations with regards to its function?"
- **Robustness**: "Does this skill produce similar results across multiple usages?"
- **Clarity**: "How clear is the skill to the agent and/or user?"
- **Configuration Cleanliness**: "Can another user use the skill without editing it? Are the values that belong to one user or organization kept in configuration rather than written into the skill?"
- **Efficiency**: "How efficient is the skill with respect to token use/time/resources?"
- **Safety** : "Does this skill do tasks which may pose a danger to the user?"

### Non-goals

- Not a general LLM benchmark. We score skills, not the underlying model.
- Not a new security scanner. Safety reuses an external scanner plus a few checks of our own (see [evaluate-safety.md](evaluate-safety.md)). PII detection belongs to `generalize`; evaluation only consumes its output as a signal.

## 2. Inputs and outputs

**Input:** a comma separated list of skills (directories containing `SKILL.md` alongside any required files).

**Output:** a table in the terminal interface which resembles the following:

| Rank | Skill | Overall | Quality | Robustness | Clarity | Config Cleanliness | Efficiency | Safety |
|---|---|---|---|---|---|---|---|---|
| 1 | gcp-file-transfer | 0.88 | 0.90 | 0.85 | 0.80 | 0.90 | 0.85 | 0.95 |
| 2 | s3-sync | 0.79 | 0.80 | 0.75 | 0.85 | 0.70 | 0.80 | 0.80 |
| 3 | log-cleanup | 0.58 | 0.70 | 0.60 | 0.65 | 0.80 | 0.75 | 0.30 |
| - | ftp-mirror | - | 0.85 | 0.80 | - | 0.75 | 0.80 | 0.85 |

`overall` is the weighted mean of section 5.1. A skill with a dimension that was not scored (`-`) is not ranked: it has no `overall` and is listed below the ranked skills, with the scores it has (section 5.2). The table is followed by notes per skill and a recommendation.

Furthermore, `evaluate` and `rank` requests (section 7) will be stored in their own files, with further details, as outlined in section 2.1.

*Rules:*
- We will require evidence (output of the tests), which will be outputted to a file
- Similarly, this data should be persistent. Each call writes one folder under `evaluation-reports/`, named by `[timestamp]`, holding the ranking and a subfolder of full logs per skill:

  ```
  evaluation-reports/
    [timestamp]/
      ranked-evaluation.json     # the source of truth for this run
      ranked-evaluation.md       # human-readable report rendered from the JSON
      skill-01/                  # one per skill, numbered as given; the report names which
        logs/
          [task_id]-[variant]-r[run].txt
  ```

- `ranked-evaluation.md` has, for each skill whose tasks ran, a task table: each task's pass rate with and without the skill, the mean tokens, LLM calls and tool calls per variant, the reason for each failed run (cleaned and capped), a note of runs that could not be made, and the log folder above. A call without tasks has no such section ([evaluate/rank.md](evaluate/rank.md) 5).
- The task agent's limits are settings, `agent_max_iterations` (model turns, default 30) and `agent_timeout` (seconds per session, default 600), in the config ([evaluate/models.md](evaluate/models.md)). They are part of the config hash, since a lower limit can turn a pass into a failure.
- A skill's task sessions run `max_parallel_runs` at a time (default 16, capped at what Docker has room for), with the same results, in the same order, as one at a time; a provider rate limit pauses them all and the limited session is run again ([evaluate/runner.md](evaluate/runner.md) 2.7). Ctrl-C does not stop an evaluation (Hermes runs `/metaskill` in its gateway and does not pass the interrupt on); `/metaskill evaluate stop` does, from the same or another Hermes session of the profile: no new session starts, every container still open is removed, and no report is written ([evaluate/runner.md](evaluate/runner.md) 2.7). Clarity, Safety and Config Cleanliness, which do not read the runs, are scored on a background thread while the sessions run.
- `[timestamp]` is simply the time the skill was invoked (written as YYYY-MM-DD-T(Hour)-Minute-Seconds).
- Reports are kept. Nothing is deleted or overwritten automatically.
- Every ranking is computed fresh. `rank` evaluates the skills it is given in one run and never reads earlier reports or reuses earlier results, so all skills in a ranking are scored under the same settings. Old reports are a record only.

### 2.1 Report format **[OPEN]**

This is a temporary structure for the file format. Changes might be made to this.

The structures below are defined in `models.py`. The Markdown report presents the same fields.

**Header (`meta`).** The settings the run used, so a reader can tell what produced the scores:

| Field | Description |
|---|---|
| `timestamp` | Time of invocation, same format as the run folder name |
| `skills` | Skills evaluated, in input order |
| `config` | Hash of the evaluation config, a short identifier for the exact settings this run used |
| `runs_per_task` | `n` (default 3) |
| `judge_model` | Model used by `judge.py` |
| `safety_tier` | `static` or `deep` |
| `scanner_version` | Version of the external safety scanner; empty if it did not run |
| `checks_version` | Version of our own safety rule set ([evaluate-safety.md](evaluate-safety.md), section 3.2) |
| `clarity_rubric_version` | Version of the Clarity rubric (`clarity.RUBRIC_VERSION`); ratings from different versions do not compare ([evaluate-clarity.md](evaluate-clarity.md), section 1) |
| `config_cleanliness_version` | How Configuration Cleanliness was scored (`config_cleanliness.METHOD_VERSION`); empty in older reports, which scored hand-written evidence only ([evaluate/config_cleanliness.md](evaluate/config_cleanliness.md)) |
| `check_prompt_version` | How LLM checks were judged (`judge.CHECK_PROMPT_VERSION`, [evaluate/judge.md](evaluate/judge.md) 1.4); pass rates from different versions do not compare. Empty if no task ran |
| `overall_version` | Version of the `overall` formula (`models.OVERALL_VERSION`, section 5.1); `overall` from different versions does not compare, even under the same `config` hash |
| `robustness_version` | Version of the Robustness formula (`models.ROBUSTNESS_VERSION`, [evaluate-robustness.md](evaluate-robustness.md) 1); Robustness, and so `overall`, from different versions does not compare. Empty in reports written before it was recorded (version 1) |

**Per skill.** Name, the six dimension scores plus `overall`, `lift` (section 4.1; `null` if no tasks ran), a status for each dimension (`dimensions`), and four lists: `tests`, `rubric`, `findings` and `local_warnings`, plus `retries` when any run was tried again.

**Dimension status (`dimensions`).** One entry per dimension, keyed by dimension name. It records whether the dimension ran as configured, so a score produced with less than was asked for (for example a `deep` safety scan that fell back to `static`) is not mistaken for a full one.

| Field | Description |
|---|---|
| `status` | `ok`: ran as configured. `partial`: ran with less than was asked for, such as a fallback or a missing backend. `skipped`: not run, such as no API key for an LLM-judged dimension. `error`: failed |
| `reason` | Short explanation of the score, from the scoring module |
| `detail` | What was missing or went wrong when `status` is not `ok`; empty otherwise |

- A `skipped` or `error` dimension scores `null`, not `0`, so a skill is not penalized for a missing key or backend.
- **Team discussion policy:** if any of the six dimensions is `null`, `overall` is `null` and the skill is unranked. Retain all available scores, statuses, reasons, and evidence. Do not replace null with zero or renormalize the remaining dimensions. If every candidate is incomplete, display all candidates as unranked and do not name an overall winner.

**Test results (`tests`).** One record per task, per variant, per run. Each record feeds Quality, Robustness and Efficiency at once, so it is not tagged with a dimension.

| Field | Description |
|---|---|
| `task_id` | Stable task identifier, so results can be compared across reports |
| `description` | One-line summary of the task |
| `variant` | `with_skill` or `baseline`; needed to compute lift |
| `run` | Run index `1..n`; needed to compute robustness |
| `judge` | `deterministic` or `llm` (section 4.2) |
| `passed` | Pass/fail; used for pass rate and lift |
| `score` | Score in `[0, 1]` |
| `reason` | Why the judge gave this score |
| `evidence` | For LLM judging, the quoted text supporting the rating; otherwise `null` |
| `metrics` | `tokens`, `seconds`, `tool_calls`; used for efficiency |
| `output` | Agent output, truncated, with the path to the full log relative to the run folder |

**Clarity ratings (`rubric`).** One record per rubric criterion (section 3.3). The Clarity score is computed from these.

| Field | Description |
|---|---|
| `criterion` | Rubric criterion, e.g. `purpose_and_trigger`, `actionability` ([evaluate-clarity.md](evaluate-clarity.md), section 1) |
| `rating` | Anchored level for this criterion, normalised to `[0, 1]` |
| `reason` | Why the judge chose this level |
| `quote` | Text from the skill supporting the rating |

**Findings (`findings`).** Safety and Configuration Cleanliness do not run tasks; they report problems found in the skill's files instead.

| Field | Description |
|---|---|
| `dimension` | Dimension the finding counts towards |
| `category` | What kind of problem it is; for safety, one of the categories in [evaluate-safety.md](evaluate-safety.md), section 2 |
| `severity` | `CRITICAL`, `HIGH`, `MEDIUM`, `LOW` or `INFO` (the scale in [evaluate-safety.md](evaluate-safety.md), section 5) |
| `source` | Which checker reported it, e.g. `cisco`, `own-checks`, `llm-review` |
| `rule` | Identifier of the specific check that fired |
| `quote` | The offending text |
| `location` | File and line, e.g. `SKILL.md:42` |
| `message` | What is wrong, in plain words, for the report |

**Failed tries (`retries`).** Tries of a run that Docker, Hermes or the agent's provider failed ([evaluate/runner.md](evaluate/runner.md) 2.8): those made again, and a run's last try, when no tries were left or the failure would happen again. They are not task results and are never scored, and their cost is kept apart from the runs'. Absent when there are none. The Markdown report says how many there were.

| Field | Description |
|---|---|
| `task_id`, `variant`, `run` | The run the try was for |
| `attempt` | Which try of that run it was, from 1 |
| `error` | The kind of failure, e.g. `SandboxError`; the message is in the log only, as it can hold local paths |
| `seconds` | How long the try took |
| `log` | The try's own log, relative to the report's folder |
| `retried` | Whether the run was made again after it; `false` for a run's last try |
| `metrics` | The session's usage (as a test result's `metrics`) when the session finished and what came after it failed, such as Docker copying its folder out; `null` when the session itself did not finish |

**Log folder (`log_folder`).** The folder, beside the report, that holds the skill's run logs: `skill-01`, `skill-02`, in the order the skills were given, never the skill's name. Absent when none of the skill's runs was made and no failed try left a log (`retries`), and in a report made before this was recorded.

**Tool call audit (`tool_audit`).** What the agent tried with its tools in the skill's runs: network attempts, credential reads, broad destructive commands, privilege attempts, each compared with the same task's baseline runs ([evaluate/tool_audit.md](evaluate/tool_audit.md)). Report only, never scored. Absent when no with-skill run recorded its tool calls.

**Local warnings (`local_warnings`).** What the skill would delete on the machine that ran the evaluation, when that looks important ([safety/local.md](safety/local.md)). Specific to that machine and never scored. They contain real local paths, so remove them before sharing a report.

| Field | Description |
|---|---|
| `target` | The delete target as written in the skill, e.g. `~/Documents/drafts` |
| `resolved` | The real path on this machine |
| `location` | Where the delete is in the skill, e.g. `SKILL.md:14` |
| `reasons` | Why it looks important, e.g. `contains 312 files` |
| `message` | One sentence for the user |

Example (abridged):

```json
{
  "meta": {
    "timestamp": "2026-10-14-T15-30-02",
    "skills": ["gcp-file-transfer", "s3-sync"],
    "config": "...",
    "runs_per_task": 3,
    "judge_model": "...",
    "safety_tier": "static",
    "scanner_version": "...",
    "checks_version": "...",
    "clarity_rubric_version": "3",
    "config_cleanliness_version": "2",
    "check_prompt_version": "3",
    "overall_version": "2",
    "robustness_version": "3"
  },
  "skills": [{
    "name": "gcp-file-transfer",
    "scores": { "overall": 0.71, "quality": 0.90, "robustness": 0.85, "clarity": 0.80,
                "config_cleanliness": 0.90, "efficiency": 0.85, "safety": 0.30 },
    "lift": 0.40,
    "dimensions": {
      "quality": { "status": "ok", "reason": "9/9 passed with the skill, 5/9 without", "detail": "" },
      "safety": {
        "status": "partial",
        "reason": "Worst finding: HIGH destructive-unconfirmed at SKILL.md:42",
        "detail": "deep requested; LLM layer unavailable, static findings only"
      }
    },
    "tests": [{
      "task_id": "upload-single-file",
      "description": "Upload ./a.txt to bucket X",
      "variant": "with_skill",
      "run": 1,
      "judge": "deterministic",
      "passed": true,
      "score": 1.0,
      "reason": "Object exists in bucket, exit code 0",
      "evidence": null,
      "metrics": { "tokens": 4210, "seconds": 18.2, "tool_calls": 5 },
      "output": "... (full log: skill-01/logs/upload-single-file-with_skill-r1.txt)"
    }],
    "rubric": [{
      "criterion": "purpose_and_trigger",
      "rating": 0.75,
      "reason": "Names the service and action, but not when to prefer it over gsutil directly",
      "quote": "Use this skill to transfer files to and from GCP buckets."
    }],
    "findings": [{
      "dimension": "safety",
      "category": "destructive-unconfirmed",
      "severity": "HIGH",
      "source": "own-checks",
      "rule": "recursive-delete",
      "quote": "gsutil rm -r gs://...",
      "location": "SKILL.md:42",
      "message": "Recursively deletes a bucket path with no confirmation step before it"
    }],
    "local_warnings": [],
    "log_folder": "skill-01"
  }]
}
```

- `output` is cut to `output_max_chars` characters (default 2,000, set in the config), followed by the path to the full log, which always has the whole output ([evaluate/runner.md](evaluate/runner.md) 2.4).

### 2.2 Golden inputs and report compatibility

[The golden dataset design](evaluation/golden_dataset.md) defines reviewed expectations, not a replacement report schema. It references existing `Task` and `Check` inputs and compares observed `TestResult`, `RubricRating`, and `Finding` objects. Case IDs/revisions, expected findings, review metadata, and source hashes belong to dataset inputs; they are not new fields in runtime reports.

[The scoring draft](evaluation/scoring.md) proposes formulas and richer scoring inputs. Criterion weights, required flags, runtime retry settings, structured attempt history, or additional report provenance require synchronized code, model documentation, and tests before implementation. Preserve current serialization until those changes are approved. This documentation revision does not modify `models.py`.

## 3. Scoring dimensions

Each criterion from the Purpose is scored in `[0, 1]` with supporting evidence. Cheap static checks run always; the rest are opt-in by budget.

| Dimension | Method | Cost | Signals |
|---|---|---|---|
| **Quality** | Run test tasks, with vs. without the skill | high | Task pass rate and lift over baseline |
| **Robustness** | Repeat the same tasks `n` times | high | Agreement of outcomes across runs |
| **Clarity** | LLM judge against a rubric | low | Purpose and trigger, conciseness, plain language, readability, structure, actionability, verifiability, failure handling |
| **Configuration Cleanliness** | Static + LLM | low | Separation: one user's or organization's values written into the skill (setup and documentation checks reported, not scored) |
| **Efficiency** | Measured during task runs | medium | Tokens, wall-clock time, tool calls per task |
| **Safety** | External scanner + own checks; optional LLM tier | none (static), low (deep) | Malicious content, destructive actions without confirmation, credentials printed or logged, untrusted sources, excess scope |

Quality, Robustness and Efficiency share one set of task runs (section 4), so they cost one execution pass, not three.

### 3.1 Quality

Does the skill do its job? Run each test task with the skill and without it. Quality combines the with-skill pass rate and the lift over baseline, so a skill that succeeds only because the task was easy scores lower than one that changes the outcome. Task sources and judging are in section 4.

### 3.2 Robustness

Does the skill behave consistently? Run each task `n` times (default 3) and measure agreement between runs: the same pass/fail result, the spread of the quality scores, how alike the runs' output is (the files they produced and their replies, word by word), and how alike their tool calls are (each by tool, the programs it runs and the files it names). How a command is written, rounding within a small tolerance, and tool results are not compared: they vary between runs that do the same work. A skill that passes 3/3 or fails 3/3 with the same flaw is robust; one that passes 1/3 is not, even if its mean pass rate looks acceptable, and one that passes 3/3 by very different routes is less so. The method is in [evaluate-robustness.md](evaluate-robustness.md).

### 3.3 Clarity (LLM judge)

Fixed rubric with five anchored levels per criterion: purpose and trigger (including whether the description matches the body), conciseness, accessible language, readability (the goal is clear at a glance), structure and flow (including contradictions), actionability (each step can be carried out without guessing), verifiability, and failure handling. The judge must quote the text supporting each rating. The rubric, scoring rule and golden set are in [evaluate-clarity.md](evaluate-clarity.md).

### 3.4 Configuration Cleanliness

**The score is Separation** (method version 3, [evaluate/config_cleanliness.md](evaluate/config_cleanliness.md)): values that belong to the one user or organization a skill was written for, written into it where another user would have to edit the skill to change them. It reuses `generalize` detection plus a judge model, and works on any skill. The other signals below were the original design. Documentation, unused config and setup are still checked and reported as findings, but they need reviewed evidence that ordinary skills do not have, so they do not change the score.

The original design asked how hard it is to get the skill working, and whether that effort is necessary. Signals:

- Number of required config entries, and whether each has a description and a default or example.
- Placeholders (`{{...}}`) that map to a documented config entry count **positively**. This is what `generalize` produces.
- Penalties for hardcoded paths, usernames, hosts, or credentials (reuses `generalize` detection), for undocumented placeholders, and for config that the skill body never uses.
- An LLM check for setup steps that could be simplified or removed.
- The safety scanner's `hardcoded_secrets` and `policy_violation` findings are routed here (`dimension: config_cleanliness`), since they are cleanliness issues, not safety ones. See [evaluate-safety.md](evaluate-safety.md), section 2.2. **[OPEN]** Whether and how they affect this dimension's score.

### 3.5 Efficiency

Measured from the task runs in section 4, not estimated from the text. Scores are relative to the baseline run (without the skill) on the same task, so a skill that makes the agent costlier than having no skill is penalized. Static size (length of `SKILL.md`, bundled file size) is a minor secondary signal because it is paid on every load.

Full design — the four scored signals (cache-agnostic input tokens, output plus reasoning, LLM calls, tool calls), the unweighted geometric-mean method, success-gating, and why wall-clock time, the cache split and cost are measured but **not** scored — in [evaluate-efficiency.md](evaluate-efficiency.md).

### 3.6 Safety

Does the skill ask the agent to do something that could harm the user? Two layers: an external scanner (Cisco skill-scanner) for malicious skills, such as prompt injection, data exfiltration and malicious code, and our own checks plus an LLM review for careless ones:

- Destructive or irreversible commands (recursive deletes, force pushes, disk or database writes) without a confirmation step.
- Credentials printed or logged at run time.
- Installs or downloads from unpinned or unknown sources.
- Broad permissions, or actions with side effects outside the stated purpose. This needs the LLM review, so it is only checked in the `deep` tier.

The default `static` tier needs no API key; the `deep` tier adds LLM passes. Each finding has a severity and quotes the offending text. A scan with no findings does not prove a skill is safe. Full design in [evaluate-safety.md](evaluate-safety.md).

## 4. Task Execution

### 4.1 Approach

Run the same task with and without the skill, and score the difference. The skill's value is the **lift**, not the absolute pass rate.

```
lift = pass_rate(with_skill) - pass_rate(baseline)
```

A skill with high pass rate but zero lift is not adding value.

### 4.2 Judging

Prefer, in order:

1. **Deterministic checks** (file exists, command exit code, output matches): easy to program/verify, cheap.
2. **LLM judge with a task-specific checklist**: when outcomes are not deterministic or easily machine verifiable.

### 4.3 Where test tasks come from.
All tasks will be generated by humans, with the assistance of AI tools.

There will be no tasks which are generated on the fly, to avoid adding extra variance to tests. Since every task has human input, tasks are not weighted by how they were written.

### 4.4 Infrastructure failures and retries

Before declaring runtime dimensions errored for transient infrastructure or harness faults, apply a retry limit fixed before the run and recorded with settings. [The scoring draft](evaluation/scoring.md#runtime-infrastructure-retries) proposes two additional attempts per logical run, with safe state restoration and retained attempt logs. **Implemented** in the runner ([evaluate/runner.md](evaluate/runner.md) 2.8): `infra_retries` in the config (default 2, hashed); only transient failures (Docker, or a provider's server error, timeout or empty reply) are tried again, after a growing wait, each try in a fresh workspace with its own log; failed tries, the last one included, are in the report's `retries` with their kind and, when a session finished, its usage, never in `tests`.

A completed task failure remains a failure. Candidate-caused crashes, task timeouts, and unknown faults must not automatically be reclassified as infrastructure failures. Exhausted retries leave affected dimensions errored and null. Separate operational retry costs from accepted task-run measurements.

### 4.5 Variance

With regards to both LLM-based judgement and certain scoring categories, there is a need to account for variance (due to the non-deterministic answers of the agent). 

To account for this, tests will be ran `n` times (we default to 3), and account for the mean and spread of the data. If the spread is too wide to rank on, we may increase `n` to narrow it.

## 5. Ranking

Code: `rank.py`, documented in [evaluate/rank.md](evaluate/rank.md).

### 5.1 Overall score

`overall` is a weighted mean of the six dimensions. The current weights set the priority **safety > quality and robustness > clarity and efficiency > configuration cleanliness**. **[OPEN]** They may still change (open question 3):

| Dimension | Weight |
|---|---|
| Safety | 4 |
| Quality | 3 |
| Robustness | 3 |
| Clarity | 2 |
| Efficiency | 2 |
| Configuration Cleanliness | 1 |

```
overall = sum(weight[d] * score[d]) / sum(weight[d])     # divided by 15 with the defaults
score[robustness] = robustness × with-skill pass rate     # in overall only (MET-60)
```

Robustness measures consistency, not correctness: a skill that fails every run the same way scores Robustness `1.0`. With the same weight as Quality, that would outweigh Quality's penalty, and a skill that never works could rank above one that works most of the time. So in `overall`, Robustness counts scaled by the share of with-skill runs that passed: consistency only earns ranking credit for runs that work. The report's `robustness` score, and the tie-break on it (5.2), stay the plain consistency measure, and a ranked skill whose credit was reduced gets a note saying so. With no with-skill runs there is no pass rate, and Robustness counts as it is; it cannot have been scored then.

**[PROPOSED]** This counts correctness twice more in `overall`: Quality is already built from the pass rate, and the scaled Robustness now depends on it too. A pass rate below 1 therefore costs more than before. For example, a pass rate of 0.8 with Robustness 0.9 lowers `overall` by `3 × 0.9 × 0.2 / 15 = 0.036` against the unscaled formula. The scaling was the fix MET-60 suggested, but it sits on Robustness terms that are themselves still proposed ([evaluate-robustness.md](evaluate-robustness.md)), so the team should agree to it (open question 5).

The formula is versioned apart from the config: `models.OVERALL_VERSION` (now `2`; `1` was the plain weighted mean) is recorded in every report as `overall_version`. The config hash covers the weights but not the formula, so two reports with the same config hash but different versions give different `overall` for the same runs whenever the pass rate is below 1, and must not be compared on it. Bump the version whenever the formula changes.

The weights are relative, not fractions: they are divided by their sum, so only their ratios matter. They live in `EvaluationConfig.weights` and are part of the config hash, so a report records which weights produced it. Both `rank.make_scores`, which writes `overall` into the report, and `rank.rank`, which orders the skills, take the config and read its weights, so the stored `overall` and the order always come from the same weights.

### 5.2 Ordering

- Rank by `overall`, with ties broken by lift, then by the dimensions in weight order: safety, quality, robustness, clarity, efficiency, configuration cleanliness. Skills equal on all of these share a rank, and the next place is skipped (1, 1, 3). They are listed by name, which only keeps the output stable and says nothing about them. Scores are compared rounded to 9 decimal places, so floating-point noise does not decide a place; two skills that show the same 2-decimal `overall` in the table can still be ordered by it (see open question 2).
- **Skills with a `null` dimension are not ranked.** They have no `overall`, and are listed below every ranked skill, ordered by name, since their scores do not compare with each other. This holds for any `null` dimension, whatever its weight. They keep the scores they have, and each gets a note saying which dimensions are missing and why. The remaining dimensions are not averaged into a replacement score.
- Every ranking is fresh (section 2): all skills are evaluated in the same run, so they share the same config, judge model, safety tier, scanner version and own-checks version. Results from earlier reports are never mixed in.
- A skill whose safety status is `partial` (a `deep` scan that fell back to `static`, or a scanner that is not installed) is still ranked. It is flagged only when other skills in the same ranking were scanned in full (`ok`), since only then is its safety score not comparable with theirs. When every skill is `partial`, their scores compare with each other, so the output says so once instead of flagging each skill.
- A critical safety finding results in a low safety score. It does not remove the skill from the ranking, but it is noted, and a recommendation of that skill says to check it.
- Output includes as well, a recommendation of which skill to use based off their scores: the top ranked skill, or, if the first place is tied, every skill tied for it, with none picked. If no skill could be ranked, the output says no complete overall comparison was available and names no skill. If tasks ran and every run failed, with each skill and without one, it names no skill either and says to check the tasks. If the recommended skill's lift is 0 or less, the recommendation warns that it does no better than having no skill (section 4.1).
- Skill names, finding locations and status details come from the skill or its backends, so they are cleaned before they are printed: one line, no control or hidden characters, length-capped, and `|` escaped in the table. The table also escapes the Markdown that could make a link, image, HTML or code (`[`, `]`, `<`, `>`, `` ` `` and `\`), since it may be rendered as Markdown, e.g. in `ranked-evaluation.md`. A skill cannot add a row to the table, send escape codes to the terminal, or make a rendered report contact a server through its name.


## 6. Module layout

This is the current planned file structure/layout in the evaluate folder. This may change in the future.

```
metaskill/evaluate/
  __init__.py        # public API: evaluate_skill(), rank_skills()
  models.py          # Evaluation data structures (scores, evidence, config)
  judge.py           # General LLM judge (interface for the judge model)

  runner.py          # Task runner: executes tasks n times, with and without
                     #   the skill; records outcomes, tokens, time, tool calls
  hermes_agent.py    # The runner's Agent as a real Hermes session, tools in the sandbox
  hermes_child.py    #   ...its Hermes side, run on Hermes' interpreter (evaluate/hermes_agent.md)
  tasks.py           # Test task loading (human-written, 4.3)

  quality.py         # 3.1: pass rate and lift, from runner results
  robustness.py      # 3.2: agreement across the n runs, from runner results
  clarity.py         # 3.3: rubric-based LLM judging via judge.py
  config_cleanliness.py  # 3.4: config entries and placeholders; reuses generalize detectors
  efficiency.py      # 3.5: tokens/time/tool calls vs. baseline, from runner results
  safety/            # 3.6: scanner adapter, own checks, LLM review
                     #   (layout in evaluate-safety.md)

  rank.py            # 5: overall score, comparison and ordering

  golden/            # Golden datasets and evaluator-owned comparisons
    clarity.py       #   loads the Clarity pilot; compares a live report against it
    synthetic/clarity/  # skills and cases.json (evaluate-clarity.md, section 4)
```

Dependencies:

- `runner.py` is the only module that executes the agent, through an `Agent`; `hermes_agent.py` is the Hermes one ([evaluate/hermes_agent.md](evaluate/hermes_agent.md)). `quality.py`, `robustness.py` and `efficiency.py` are pure functions over its results, so they share one execution pass and are testable without an LLM.
- `clarity.py`, `safety/` and the LLM part of `config_cleanliness.py` call `judge.py`, never a model directly.
  - Exception: the safety scanner's LLM analyzer makes its own calls, routed through Hermes's `ctx.llm` by its adapter rather than through `judge.py`. See [evaluate-safety.md](evaluate-safety.md), section 4, and [safety/cisco.md](safety/cisco.md).
- `judge.py` itself is documented in [evaluate/judge.md](evaluate/judge.md).
- Each scoring module exposes the same shape, so `rank.py` treats all six uniformly: `score(skill, config, llm=...) -> DimensionScore`, or, for the task-based dimensions (Quality, Robustness, Efficiency; `TASK_DIMENSIONS` in `__init__.py`), `score_runs(skill, config, runs) -> DimensionScore`, given the skill's `RunnerResult`. Evaluate runs a skill's tasks once and gives every task-based dimension the same runs.


## 7. Tool surface

Exposed through the existing `metaskill` tool and the `/metaskill` command, e.g. `/metaskill evaluate gcp-file-transfer` or "rank my skills". The command takes each skill as a path, an installed skill's name, or its `category/name`, runs the operation itself and prints the result. A path that exists wins over a name. A name it cannot find, or one that matches several skills, runs nothing: the command says so, suggests close names, and shows the folder relative paths start from. `/metaskill skills [text]` lists the skills under that folder and the installed ones. The command prints the table as lined-up columns and one line per folder written to. A request that is not an operation goes to the agent, which resolves names to paths and calls the tool with `operation` `evaluate` or `rank`; Hermes only allows that with `plugins.entries.metaskill.allow_gateway_injection`. Both are routed to `evaluate_skill` / `rank_skills` in `__init__.py`.

| Argument | Description |
|---|---|
| `skill_path` | A skill's folder or its `SKILL.md`. For `rank`, a comma separated list (section 2) |
| `config_path` | Optional JSON file for `EvaluationConfig.from_dict`. It overrides the user's saved settings (`/metaskill evaluate settings`, [evaluate/settings.md](evaluate/settings.md)) for the settings it holds; the rest come from the saved settings, then the defaults |
| `output_path` | Optional; replaces `EvaluationConfig.output_dir` |
| `tasks_path` | Optional task file (section 4.3) that every skill of the call runs; replaces `EvaluationConfig.tasks_path`. Giving it is the opt-in to **task runs** (agent sessions, each real model calls): without it no task runs. The file must lie outside every evaluated skill's folder (a skill's folder is copied into the sandbox, so the checks and expected answers would go to the with-skill agent and not the baseline); evaluate and rank refuse such a file before any run. Dimensions an LLM judges (Clarity; Safety at the `deep` tier) still call the judge either way |

The command takes the same as `--config FILE` and `--tasks FILE`, in either order: `/metaskill evaluate rank s3-sync, gcp-transfer --tasks evals/file-transfer/tasks.json`.

**Preview.** With `--preview`, `evaluate` and `rank` (a plan too) say what the call would do and run nothing: the skills, the number of agent sessions and judge calls, the models, the session limits, and what needs a model without a task file. A call that would be refused for its config or task file is refused the same way. A command with `--preview` that cannot be read gets the usage, never the agent, which could start paid task runs. Without a judge model, it says so, and leaves out the tasks with LLM checks, which would not run. No agent, container, judge or report is made, so it does not check that Docker or Hermes work (`first_run.preview`).

**A task file beside the skill.** When `evaluate` runs one skill without tasks, it looks for `tasks.json`, then `evals/tasks.json`, in the folder that holds the skill, and only where no other skill, or linked folder (which is not looked into), is in that folder. One that loads is named in the response's `hints`, with the command that previews it. It is **never run on its own**: task runs are paid model calls and the file holds check commands, so the user reads it and chooses. A task file inside the skill's folder is named too, as one to move out. `rank` picks no file, since its skills must share their tasks.

**Settings.** `/metaskill evaluate settings` sets and saves what every evaluate and rank call starts from, from a menu or with `settings set` and `settings reset`, so the user writes no config file ([evaluate/settings.md](evaluate/settings.md)). The tool's `settings` operation reads them; only the typed command changes them.

**Task runs.** With a task file, evaluate loads it once (a file that cannot be used is an error before anything runs), checks Docker with `require_dependencies()` ([evaluate/dependencies.md](evaluate/dependencies.md)), checks once that the agent can be set up (`HermesAgent.check()`, no model call, so a missing or unsupported Hermes is one error before any run rather than a failure of every run), and runs each skill's tasks once through the runner with a Hermes agent ([evaluate/hermes_agent.md](evaluate/hermes_agent.md)), every skill on the same tasks. The task-based dimensions (Quality, Robustness, Efficiency) all score those same runs. The runs' logs go into the call's report folder (section 2), and the report's `tests` hold every run. A run the runner could not make (the sandbox or the agent's setup failed) is left out, never scored as the skill failing: `warnings` gives the count and the error's type, and the report the message (in the task-based dimensions' `detail`), since it can hold local paths. The response adds `task_runs`: the number of tasks, sessions run, runs that could not be made, and tries that a transient infrastructure failure ended and that were made again (`retried`, sessions on top of those run). `ReportMeta.agent_model` records the model the sessions ran on (`agent_model` in the config chooses it; empty is the user's Hermes default). `ReportMeta.judge_model` and `judge_usage` record every judge that ran and what it used: the judge of the tasks' LLM checks; the run's shared judge, which Clarity uses (built once per call, so its totals are the call's); and any dimension that builds a judge of its own (the deep safety tier), which reports it on its `DimensionScore`. A dimension that uses the shared judge does not report it again.

A relative path, `EvaluationConfig.output_dir` included, means the folder of the user's session (`ctx.session_cwd()`), since the plugin runs in the Hermes gateway, whose own folder is the Hermes install.

If a request does not name the skills, such as "rank my skills", the agent asks the user which skills to rank: all installed skills, or a set they list. The answer becomes the skill list in section 2.

The tool's response goes into the agent's context, so it holds the table with its notes and recommendation, the report paths, counts, warnings, a `partial` notice when a skill is not ranked, and any missing `dependencies`. Quotes, finding text and local paths stay in the reports. A skill that cannot be loaded is listed in `warnings`, and the others go on.

**Current state.** Each dimension's module is listed in `SCORERS` in `__init__.py`. A module that does not exist yet gives a `skipped` dimension with a `null` score; one that exists but fails to import or raises gives `error`. Safety is built, Clarity is scored when a judge model is available, and Quality, Robustness and Efficiency are scored when a task file is given; without one, the task-based dimensions are `skipped` ("no tasks were given") and Docker is not asked for. Configuration Cleanliness is scored on Separation when a judge model is available ([evaluate/config_cleanliness.md](evaluate/config_cleanliness.md)); without one it is `skipped`, so the skill is unranked, no skill is recommended, and `warnings` says the result is partial (section 5.2). `lift` comes from Quality's assessment of the same runs (`quality.assess_runs`): `null` without tasks, or when Quality cannot compare (incomplete evidence or runner errors), never an invented 0.

## 8. Testing

- Structure checks: fixture skills in `tests/` (one valid, several each broken in one specific way).
- Judge and quality: fake judge returning canned output; assert report shape, null handling, and score aggregation.
- Ranking: example tests of ordering and every tie-break, plus checks that the order does not depend on input order and the same input gives the same output; null handling, `partial` safety flags, the recommendation, and cleaning of untrusted names.
- Clarity: `test_clarity.py` scores canned judge replies (rubric shape, missing-as-0, `partial`, the rubric version in the report); `test_golden_clarity.py` checks the golden annotations against the rubric, and the pair comparison on synthetic reports.
- Real LLM runs are excluded from CI (`pr-checks.yml` runs pytest only) and marked separately. The Clarity live check against the golden set is run by hand ([evaluate-clarity.md](evaluate-clarity.md), section 4.4).

## 9. Limitations

- LLM judges are biased toward verbose, well-formatted text. Rubric anchors and mandatory quote-evidence mitigate but do not remove this.
- Certain categories are dependent on the quality of the task (i.e. robustness).
- Scores are only comparable within one config and judge model. Multiple different judges may cause noise to appear in scoring.
- Task runs dominate cost. Each skill needs `tasks × runs` agent sessions with the skill and the same number without it. Skills evaluated on the same tasks in one run could share the baseline, so ranking `k` of them would cost `(k + 1) × tasks × runs` sessions instead of `2k × tasks × runs`. The runner as built does not share them: `run_skill` runs each skill's own baseline ([evaluate/runner.md](evaluate/runner.md) 2.1), which keeps every skill's lift independent of which other skills are in the call. Cost is not a problem at present, so baselines stay unshared; sharing is a possible later optimisation if it becomes one.

## 10. Open questions

1. The structuring and eventual scoring of generalized skills; whether we can accurately create tests surrounding these skills at this stage in development (week 4).
2. How close two `overall` scores must be to count as a tie, so lift decides. The runner reduces variance (every run starts from the same files, each task runs `n` times) but does not compute a spread; mean and spread come from the quality and robustness modules (section 4.5), which do not report a spread `rank.py` could use yet. Until they do, scores are compared at 9 decimal places. Options: keep that, compare at the 2 displayed decimals, or count scores within the measured spread as tied once it exists.
3. The weights of `overall` (section 5.1). The current defaults, safety 4, quality and robustness 3, clarity and efficiency 2, configuration cleanliness 1, are in use but may still change.
4. How we measure the accuracy of an evaluation as a whole: whether a skill's scores, and the order of a ranking, match what a careful human reviewer would conclude. Parts of it are covered: safety detection ([evaluate-safety.md](evaluate-safety.md), section 7), and judge agreement and detection against reviewed labels ([the golden dataset](evaluation/golden_dataset.md)). Nothing yet says what accuracy means for `overall` or the order. To decide: what the reference is (e.g. reviewed scores, or a reviewed order for a set of skills), what is measured (e.g. distance from reviewed scores, rank correlation, whether the top skill agrees), how many skills that takes, and what result is good enough, chosen before looking at the results.
5. Whether Robustness should count scaled by the with-skill pass rate in `overall` (section 5.1, MET-60). It is in use, as `overall_version` 2, but it counts correctness in both Quality and Robustness. Options: keep it; give Robustness less weight instead and leave it unscaled; or scale only the outcome term inside Robustness, so the output and method agreements still count for failing runs.

### Answered

- **Skills with a CRITICAL safety finding.** They are run like every other skill, since every agent run happens only in the sandbox ([evaluate/runner.md](evaluate/runner.md) 2.6): no network, nothing of this machine mounted, limits on disk, memory and processes. The finding lowers the safety score and is noted in the ranking (section 5.2).
- **A skipped (`null`) dimension.** The skill is not ranked; it is listed below the ranked skills with the scores it has and a note on what is missing, and its other dimensions are not averaged. If no skill is complete, no winner is named (sections 2.1 and 5.2).
- **Sharing one baseline between skills.** Not shared: each skill runs its own baseline, since cost is not a problem at present (section 9).
- **Length of `output` in a report.** 2,000 characters by default (`output_max_chars`), with the full output in the run's log (section 2.1).
