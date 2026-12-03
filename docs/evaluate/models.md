# `models.py` — Evaluation data models

Code: [`metaskill/evaluate/models.py`](../../metaskill/evaluate/models.py). Design: [evaluate.md](../evaluate.md), section 2.1 (report format).

These are the data structures shared by the scoring modules, `runner.py` and `rank.py`. They mirror the report format in evaluate.md 2.1. Models with invariants check them on construction, including scores in `[0, 1]`, `run ≥ 1`, required checks and the status/value rule. Every report model round-trips through `to_dict()` / `from_dict()`.

## 1. Overview

```
Inputs                       Scoring output               Report
------                       --------------               ------
Skill                        DimensionScore  ─┐           Report
EvaluationConfig ─► ReportMeta                ├─► SkillResult ─┘ (meta + skills)
Task ─► Check                TestResult      ─┤
                             RubricRating    ─┤
                             Finding         ─┘
                             Scores, DimensionStatus
```

## 2. Enums

All are `StrEnum`s, so they serialise as their plain string value.

| Enum | Values | Meaning |
|---|---|---|
| `Dimension` | `quality`, `robustness`, `clarity`, `config_cleanliness`, `efficiency`, `safety` | The six scored criteria (evaluate.md 1) |
| `Variant` | `with_skill`, `baseline` | Whether a task run had the skill; needed for lift |
| `JudgeType` | `deterministic`, `llm` | How a task check is judged (evaluate.md 4.2). Selects the judge in `make_judge` ([judge.md](judge.md)) |
| `CheckKind` | `file_exists`, `exit_code`, `output_matches` | The deterministic checks |
| `SafetyTier` | `static`, `deep` | Safety scan depth ([evaluate-safety.md](../evaluate-safety.md)) |
| `Severity` | `CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `INFO` | Severity of a finding |
| `Status` | `ok`, `partial`, `skipped`, `error` | Whether a dimension ran as configured (section 4) |

`TIMESTAMP_FORMAT = "%Y-%m-%d-T%H-%M-%S"` (e.g. `2026-10-14-T15-30-02`) is used for both the run folder name and `ReportMeta.timestamp`.

## 3. Inputs

### `Skill`

A skill loaded from disk. Every scoring module takes one.

| Field | Description |
|---|---|
| `path` | The skill directory |
| `name` | `name` from the frontmatter if it is text or a number (as text), otherwise the directory name. Any other value is ignored: printing a crafted YAML value, such as aliases nested in lists, can take minutes |
| `body` | The full contents of `SKILL.md`, frontmatter included, so line numbers match the file |
| `frontmatter` | Parsed YAML frontmatter; `{}` if there is none |
| `files` | Bundled files relative to `path`, sorted. Excludes `SKILL.md`, anything under a dot-prefixed path, `__pycache__` and `node_modules` |

`Skill.load(path)` builds one from a directory. Frontmatter is parsed by Hermes' own YAML loader (`load_yaml`, over `hermes_yaml`), since Hermes' runtime has no PyYAML, so it only loads inside Hermes. That loader rejects duplicate keys. Frontmatter that is not a mapping raises `ValueError`.

### `EvaluationConfig`

Settings for one `evaluate` or `rank` call. A call starts from the user's saved settings ([settings.md](settings.md)), then a `--config` file's, setting by setting.

| Field | Default | Description |
|---|---|---|
| `runs_per_task` | `3` | `n` in evaluate.md 4.5. An integer from 1 to 100 (`MAX_RUNS_PER_TASK`) |
| `judge_provider` | `""` | Provider override for the LLM judge; empty follows Hermes config ([judge.md](judge.md) 2.1). Text |
| `judge_model` | `""` | Model override for the LLM judge. Text |
| `judge_retries` | `1` | Times a judge reply that does not fit its schema is asked for again ([judge.md](judge.md) 2.4), and, in an LLM task check, a reply that marks an item met with a quote not in the output (1.4). The two share this budget: one check makes at most 1 + `judge_retries` calls. An integer from 0 to 10 (`MAX_JUDGE_RETRIES`) |
| `judge_max_chars` | `100000` | Characters of a skill sent to the judge; larger skills are cut ([judge.md](judge.md) 2.3). An integer ≥ 1 |
| `safety_tier` | `static` | Safety scan depth. A `SafetyTier` |
| `weights` | `DEFAULT_WEIGHTS`: safety 4, quality 3, robustness 3, clarity 2, efficiency 2, config cleanliness 1 | Relative weight of each dimension in `overall` (evaluate.md 5.1), divided by their sum. `weights` must be a mapping. Each must be a number (not text or `true`/`false`, as a config file could give), ≥ 0 and finite (an integer too large for a float is refused), with at least one above 0 and a finite sum, taken as floats as `overall` takes them (two integer weights of 10**308 sum to infinity), since `overall` divides by it, and each key must be a `Dimension` (`check_weights`, which raises `ConfigError`). A dimension left out weighs 0, but still needs a score: without one, `overall` is `None`. `DEFAULT_WEIGHTS` is read-only; each config gets its own copy |
| `output_max_chars` | `2000` | Truncation length for `TestResult.output`; the full output is in the run's log ([runner.md](runner.md) 2.4). An integer ≥ 1: 0 would keep none of the output for the report or Robustness, and a negative count would cut the end off instead |
| `sandbox_disk` | `16m` | Size of each run's folder in the sandbox ([runner.md](runner.md) 2.6); the task's fixtures must fit in it too. A number and `k`, `m` or `g`, nothing else, since it goes into the volume's mount options. Must be under the sandbox's 512 MB memory limit, which the folder counts against |
| `output_dir` | `evaluation-reports` | Each run writes `[timestamp]/` here. Non-empty text in a config file: `""` is refused rather than taken as the current folder |
| `tasks_path` | `None` | The task file every skill of the call runs ([evaluate.md](../evaluate.md) 7). `None` runs no tasks, and the task-based dimensions are `skipped`. Non-empty text or `null` in a config file: `false` or `""` is refused rather than taken as no task file |
| `agent_model`, `agent_provider` | `""` | The Hermes model and provider the task sessions use; empty is the user's Hermes default. Text |
| `agent_max_iterations` | `30` | Model turns the agent may take in one task session. An integer >= 1; a boolean, a float or a string is refused |
| `agent_timeout` | `600.0` | Seconds for a whole task session, after which the session and everything it started are stopped. A number > 0 and at most 86400 (a day, `MAX_AGENT_TIMEOUT`), checked before it is made a float, so `10**400` is refused rather than overflowing; past a day, waiting on the session's process overflows on some systems. `600` and `600.0` are the same limit and hash alike |
| `max_parallel_runs` | `16` | Task sessions of one skill run at once ([runner.md](runner.md) 2.7), an integer from 1 to 16; capped at what Docker has room for, and at what the host's available memory holds at about 860 MB a session, Hermes plus its container's limit (`host.capacity`). 1 runs them one at a time. Not hashed: it changes how long runs take, not their results |
| `infra_retries` | `2` | Times a run that a transient infrastructure failure ended (Docker, or a provider's server error, timeout or empty reply; never the task or the skill, nor a failure that would happen again) is made again ([runner.md](runner.md) 2.8). An integer from 0 to 5. Hashed |
| `prewarm_agents` | `true` | Start the Hermes process of upcoming sessions ahead of them, so each skips Hermes' ~2 s import ([hermes_agent.md](hermes_agent.md), warm start). Costs up to `max_parallel_runs` idle Hermes processes. A boolean. Not hashed |

- `hash()` returns the first 16 hex characters of a SHA-256 over every setting (`infra_retries` included) except `output_dir`, `tasks_path`, `max_parallel_runs` and `prewarm_agents` (so it covers `agent_max_iterations` and `agent_timeout`: a lower limit can turn a pass into a failure), since where the reports and the task file are does not affect scores (the tasks do, and the agent model is hashed). The result becomes `ReportMeta.config`.
- `to_meta(timestamp, skills, scanner_version, checks_version, clarity_rubric_version="", config_cleanliness_version="")` builds the `ReportMeta` for a run. It sets `overall_version` to `OVERALL_VERSION` and `robustness_version` to `ROBUSTNESS_VERSION` itself, since the formulas belong to the code, not to the config.
- Every setting is checked when the config is made, so a bad value is a `ConfigError` (a `ValueError`) before any task runs, not a failure in the runner or a scorer after them. Integer settings refuse booleans, floats (`100000.0` too) and text, as a JSON config could give.
- A `ConfigError`'s message names the setting and what it must be, and says what kind of value was given (`text`, `a list`, `a number out of range`), never the value itself, since a config file can hold anything. `evaluate` shows it after `config_path is not a valid evaluation config: `, so the user knows which setting to fix. Other failures to read the file (not JSON, unreadable) keep the generic message, since their text can quote the file.
- `from_dict` also refuses, each naming the setting: a config that is not a JSON object; an unknown setting (a misspelling such as `runs_per_tasks` would otherwise be ignored and its default used), named only if it looks like a setting name, since a key can be a pasted value; a `safety_tier` other than `static` or `deep`; and an unknown `weights` dimension. It re-validates `weights` after loading them.

### `Check`

How one task outcome is judged (evaluate.md 4.2). A task can have several.

| Field | Used by | Description |
|---|---|---|
| `judge` | both | `JudgeType`; picks the judge |
| `kind` | deterministic | `CheckKind`. Required when `judge` is `deterministic` |
| `target` | deterministic | File path for `file_exists`; shell command for `exit_code`; unused for `output_matches` |
| `expected` | deterministic | Exit code for `exit_code` (as text, default `0`); regex for `output_matches` |
| `checklist` | LLM | Items the output must meet. Required (non-empty) when `judge` is `llm` |

See [judge.md](judge.md), section 1.3, for exactly how each kind is evaluated.

### `Task`

One human-written test task (evaluate.md 4.3), run with and without the skill.

| Field | Description |
|---|---|
| `task_id` | Stable identifier, so results can be compared across reports |
| `description` | One-line summary |
| `prompt` | What the agent is asked to do |
| `checks` | `list[Check]`; must not be empty |
| `fixtures` | Files copied into the run folder before each run |

## 4. Scoring output

### `DimensionScore`

What every scoring module's `score(skill, ...)` returns.

| Field | Description |
|---|---|
| `dimension` | Which dimension |
| `value` | Score in `[0, 1]`, or `None` |
| `status` | `Status`; default `ok` |
| `reason` | Why it scored what it did |
| `detail` | What was missing or went wrong when `status` is not `ok` |
| `rubric` | `RubricRating`s, for Clarity |
| `findings` | `Finding`s, for Safety and Configuration Cleanliness |
| `judge_model`, `judge_usage` | The model(s) an LLM judged this dimension with (`provider/model`, `, `-joined) and their tokens and calls; empty when no model ran. Evaluate merges every dimension's into `ReportMeta.judge_model`/`judge_usage`, with the task runs' judge and the run's shared judge. For a dimension that builds a judge of its own (Safety's deep tier); one that uses the shared judge (Clarity) leaves them empty, since evaluate totals the shared judge once |

Invariant: `value` is `None` **exactly** when `status` is `skipped` or `error`. This keeps a skill from being penalised for a missing key or backend (evaluate.md 2.1). `partial` still has a value. `to_status()` returns the `DimensionStatus` part kept in the report.

### `TestResult`

One task, one variant, one run. A single record feeds Quality, Robustness and Efficiency.

| Field | Description |
|---|---|
| `task_id`, `description` | Copied from the `Task` |
| `variant` | `with_skill` or `baseline` |
| `run` | Run index, `1..n` |
| `judge` | `JudgeType` that judged it |
| `passed`, `score`, `reason`, `evidence` | Copied from the judge's `Verdict` ([judge.md](judge.md) 1.2). `score` must be in `[0, 1]`; `evidence` is `None` unless judged by the LLM |
| `metrics` | `Metrics(tokens, seconds, tool_calls)`; cost of the run, for Efficiency |
| `output` | Agent output, truncated to `output_max_chars`, with the path to the full log |

### `RubricRating`

One Clarity rubric criterion (evaluate.md 3.3), produced by `Judge.rate`.

| Field | Description |
|---|---|
| `criterion` | e.g. `purpose_and_trigger` |
| `rating` | Anchored level normalised to `[0, 1]` |
| `reason` | Why the judge chose this level |
| `quote` | Verified text from the skill |

### `Finding`

A problem found in a skill's files, for Safety or Configuration Cleanliness.

| Field | Description |
|---|---|
| `dimension` | Dimension it counts towards |
| `category` | Kind of problem; for safety, see [evaluate-safety.md](../evaluate-safety.md) section 2 |
| `severity` | `Severity` |
| `source` | Which checker reported it: `cisco`, `own-checks`, `llm-review` |
| `rule` | Identifier of the check that fired |
| `quote` | The offending text |
| `location` | `path:line`, e.g. `SKILL.md:42` |
| `message` | What is wrong, in plain words |

## 5. Report

### `Scores`

One value per dimension plus `overall`, each in `[0, 1]` or `None` (skipped or failed). `overall` is the weighted mean of the six ([rank.md](rank.md)), with Robustness counted scaled by the with-skill pass rate (`rank.robustness_credit`, evaluate.md 5.1), and `None` if any dimension is `None`, whatever its weight; such a skill is listed below the ranked ones (evaluate.md 5.2). The `robustness` field itself stays the unscaled consistency score, so `overall` is not the plain weighted mean of the six fields shown when the pass rate is below 1. `rank.make_scores(dimension_scores, config, tests)` builds it from the scoring modules' `DimensionScore`s, with `config.weights` and the skill's task runs for the pass rate. Which formula produced it is `ReportMeta.overall_version`.

### `DimensionStatus`

`status`, `reason`, `detail`: the part of a `DimensionScore` that the report keeps for each dimension.

### `SkillResult`

Everything evaluated for one skill.

| Field | Description |
|---|---|
| `name` | Skill name |
| `scores` | `Scores` |
| `lift` | `pass_rate(with_skill) - pass_rate(baseline)`, in `[-1, 1]` (evaluate.md 4.1), or `None` if no tasks ran, as `0` would say the skill adds nothing. Checked on construction; NaN is refused |
| `dimensions` | `{Dimension: DimensionStatus}` |
| `tests`, `rubric`, `findings` | All `TestResult`s, `RubricRating`s and `Finding`s for the skill |
| `retries` | `RetriedAttempt`s: tries Docker, Hermes or the provider failed ([runner.md](runner.md) 2.8), each with its task, variant, run, try number, error kind, seconds, log, `retried` (false for a run's last try) and `metrics` (a finished session's usage, or `None`). Never scored. Left out of `to_dict()` when empty |

### `ReportMeta`

The settings a run used, so a reader can tell what produced the scores. It is a record, not a comparison check, since every ranking is fresh (evaluate.md 5).

| Field | Description |
|---|---|
| `timestamp` | In `TIMESTAMP_FORMAT` |
| `skills` | Skills evaluated |
| `config` | `EvaluationConfig.hash()` |
| `runs_per_task` | `n` |
| `judge_model` | Model(s) that judged. Set from `Judge.judge_model` after the run, so a mid-run fallback is visible |
| `safety_tier` | Tier used |
| `scanner_version` | External scanner version; empty if it did not run |
| `checks_version` | Version of our own safety rule set |
| `agent_model` | The model(s) the task sessions ran on, as Hermes resolved them; empty if no task ran |
| `judge_usage` | Tokens and calls the judge(s) used (`input_tokens`, `output_tokens`, `calls`): the task runs' LLM checks, the run's shared judge (Clarity, Configuration Cleanliness), and any dimension that built its own (`DimensionScore.judge_usage`: the deep safety tier, and Configuration Cleanliness's `gpt-5.4-mini` judge); empty if no model judged |
| `clarity_rubric_version` | `clarity.RUBRIC_VERSION` for the run; empty in reports written before it was recorded |
| `config_cleanliness_version` | `config_cleanliness.METHOD_VERSION` for the run; empty in reports written before it was recorded (version 1) |
| `check_prompt_version` | `judge.CHECK_PROMPT_VERSION` when tasks ran: how their LLM checks were judged (the prompt, asking again for a quote not found, and how quotes are matched, [judge.md](judge.md) 1.4). Pass rates from different versions do not compare, even with the same config hash. Empty if no task ran, or in reports written before it was recorded; the Markdown header prints it only when set |
| `plan_id` | The evaluation plan the run used ([plans.md](plans.md)); left out without one |
| `settings` | Each setting that was not its default, `{name: {value, source}}`, the source being `saved`, `--config` or `plan` ([settings.md](settings.md) 6); left out when empty |
| `settings_override` | `true` for a plan run with the user's settings (`--override`); left out otherwise |
| `overall_version` | `models.OVERALL_VERSION`, the version of the `overall` formula: `1` the plain weighted mean, `2` with Robustness scaled by the with-skill pass rate (MET-60). `config` hashes the weights, not the formula, so the same config hash with different versions gives different `overall` for the same runs. Empty in reports written before it was recorded |
| `robustness_version` | `models.ROBUSTNESS_VERSION`, the version of the Robustness formula ([evaluate-robustness.md](../evaluate-robustness.md) 1): `1` compared a line diff of the replies and of the transcripts, `2` the files each run produced (JSON key by key, numbers with a small tolerance) and the names of the tools it called, `3` the files and the reply together, and each tool call's name with the programs and files it names (MET-74: version 2 scored any two passing runs alike). Robustness, and so `overall`, from different versions does not compare, even under the same config hash. Empty in reports written before it was recorded, which are version 1 |

### `Report`

`meta: ReportMeta` plus `skills: list[SkillResult]`. These are the contents of `evaluation-reports/[timestamp]/ranked-evaluation.json`.

## 6. Serialisation

- `to_dict()` returns JSON-ready dicts. Enums are `StrEnum`s, so `json.dumps` writes them as plain strings.
- `from_dict()` rebuilds the object. It runs the same validation as construction, so a hand-edited report with an out-of-range score or an inconsistent status fails to load.
- Optional fields fall back to their defaults when missing (e.g. `DimensionScore.status` → `ok`, `TestResult.evidence` → `None`).
