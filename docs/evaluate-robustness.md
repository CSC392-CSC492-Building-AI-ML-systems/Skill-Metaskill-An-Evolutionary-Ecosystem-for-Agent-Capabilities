# Skill Evaluation: Robustness — Design

Does the skill behave the same way each time it does the same task? Robustness is measured
from repeated task runs ([evaluate.md §3.2](evaluate.md)), never estimated from the skill
text. It measures consistency, not correctness: a skill that fails every run in the same
way is robust and has poor Quality. This note fixes the scoring method.

Extends the proposal in [evaluation/scoring.md](evaluation/scoring.md#robustness)
(pairwise outcome agreement and score spread) with agreement of outputs and methods.
**[PROPOSED]**: the terms and their equal weights are for team review.

## 1. What is measured

Only **with-skill** runs are scored. Each task is run `n` times (`runs_per_task`, default
3), and every distinct pair of runs `i < j` of a task is compared on four agreements, each
in `[0, 1]`:

| Term | Pair agreement | Criterion |
|---|---|---|
| Outcome | both passed: `1`; both failed: `0.5 + 0.5 × sim(reasons)`; one passed: `0` | Passing consistently; repeating the same bug |
| Score | `1 − abs(score_i − score_j)` | Spread of partial credit (scoring.md) |
| Output | the mean of the files the two runs produced (path by path) and a word diff of their replies; the replies alone when neither produced a file | Variance in what the skill produces, including code |
| Method | `seq(tools_i, tools_j)` over each call's tool name and the programs and files it names, or call-count agreement when the agent records no tool calls | Passing by very different routes |

Output and method compare **what the run did** more than how the agent worded it (MET-74,
`robustness_version` 3). Version 1 compared a line diff of the replies and of the whole
transcripts; on `ab-test-readout` that held Robustness near 0.67 for a skill whose
readouts were identical every run, and moved it by ±0.03 with the wording of the prose
(SD 0.018 across 11 evaluations), enough to reorder skills on `overall`. Version 2,
rescored from the logs of all 16 `claude-opus-5-5` evaluations at 3 runs per task, gives
0.981 with an SD of 0.014; with `claude-haiku-5-5`, 0.93 with an SD of about 0.045, most
of it from Haiku's own variation (a with-skill run that sometimes fails, tools used in a
different order).

A first version 2 compared JSON files exactly and tool calls with their arguments, and was
**noisier** than version 1 (Opus SD 0.040): every model rounds the same p-value
differently from run to run (`0.0163`, `0.016341`, `0.03235`), and two runs almost never
write a command or a script the same way. Both are now compared more loosely (below).

Version 2 then went too far the other way, and **inflated** the score. Its output term
compared only the produced files, and on `ab-test-readout` the only file is
`readout.json`, whose three values are exactly what the checks assert: any two passing
runs agreed on it, so output was 1.00 on every task that passed. Its method term compared
tool names only, and every run used just `terminal` and `write_file`. On the 21 recorded
Opus evaluations, the same runs scored 0.655 under version 1 and 0.957 under version 2;
none of the rise came from the agent. The skill's baseline, scored the same way, came to
0.923, and Robustness said little beyond "it passed".

Version 3 keeps the loose comparisons and gives each term back something to measure: the
reply is half of output, and method compares each call's programs and files as well as its
tool (below). On the same 21 evaluations: 0.879 with the skill (SD 0.045, most of it a
change in the agent's behaviour between the two evenings; SD 0.005 over the last five, as
under version 2) and 0.852 for the baseline. The skill is ahead of its baseline in 17 of
21 evaluations, as under version 2: on these tasks Opus is nearly as consistent without
the skill, which is the agent's doing, not the formula's.
`tests/test_robustness_sanity.py` checks the formula itself: on recorded runs, neither
variant sits near the ceiling, and the scores move only with `ROBUSTNESS_VERSION`; on
designed runs, a steady skill beats a baseline that reaches the same readout another way
each time, and the same readout alone does not earn full marks.

- **Output** is the files each run produced (`RunnerResult.produced`): the runner reads
  the copy of the run's folder it makes for the judges, before any check runs, and keeps
  every file added or changed against the task's fixtures, and every fixture deleted
  (`metaskill/evaluate/trace.py`). Each is normalised: JSON parsed and dumped with sorted
  keys, text with each line stripped and blank lines dropped. Caches tools write
  (`__pycache__`, `*.pyc`, `.pytest_cache` and the like) and links are left out. A pair
  agrees by the mean, over every path either run produced, of:
  - JSON: key by key, the mean over every key either run wrote (nested objects and arrays
    the same way, an array position by position over the longer one); a key only one run
    wrote does not agree. Two numbers agree when they are within one unit of the last
    decimal place of the less precise one **and** at most `NUMBER_TOLERANCE` (0.01) apart,
    computed in decimal as written: `0.0163` and `0.016341` agree, as do `0.0323` and
    `0.03235` (both from 0.032349); `1` and `1.4`, or `0.0163` and `0.0263`, do not. Other
    values agree when equal and of the same type (`true` is not `1`).
  - binary, or a deleted fixture: `1` if equal, else `0`.
  - text, code included: a line diff (`sim` below), so code that changes still counts in
    proportion.
  - a path only one run produced: `0`.

  The two `TestResult.output`s (the replies) are compared word by word (difflib's ratio
  over words, at most 5,000 each), without the ` (full log: …)` suffix the runner adds,
  as that path names the run. A word diff, not a line diff: a reply is a few long
  paragraphs, and one changed word made a whole paragraph count as different. When either
  run produced a file, output is the mean of the files' agreement and the replies'; when
  **neither** did, the reply is the deliverable, and output is the replies' agreement
  alone. The reply stays in even when there are files because a produced file is often
  exactly what the task's checks grade, so two passing runs agree on it almost by
  definition, and output would only repeat the outcome term (version 2). Whether the
  checks grade every file cannot be told from a task file (an `exit_code` check is any
  command), so the reply is always counted.
- **Method** is the sequence of the tools each run called, in order
  (`RunnerResult.tool_sequences`, `trace.tool_sequence`), each call as its tool's name
  followed by coarse features of its arguments: `run:<program>` for each program a shell
  command runs, and `path:<file>` for each file the call names, relative to the run's
  folder (`/work/readout.json` and `./readout.json` are both `readout.json`). Commands
  are read from a `command` or `cmd` argument; files from `path`, `paths`, `file`,
  `file_path`, `filename` or `target`, and from the words of a command that look like a
  file. Heredoc bodies and quoted strings are removed from a command first, as are `cd`
  and its folder, variable assignments, `sudo`/`env`/`time`-style wrappers and `/dev/`
  redirections; `python3.12` and `python` are both `python`. What a call writes, the tools'
  results (an `ls -la` with other timestamps, clipped output), the model's prose and the
  prompt are left out: they vary between runs that do the same thing. At most 20 features
  per call are kept. `seq` is difflib's ratio over the two flat sequences, so two calls
  that share most of their features keep most of their credit: `cat experiment.csv`
  then `python3 stats.py` and `head experiment.csv` then `awk … experiment.csv` agree in
  part, where names alone called them the same.
  A run whose agent records no tool calls (`AgentRun.tool_sequence` is `None`) is
  compared on its counts instead: the mean over `tool_calls` and `llm_calls` of
  `(min + 1) / (max + 1)`, the same smoothing efficiency uses; a count not measured
  (`None`) is left out. Token counts are not used: they measure volume. Which source each
  pair used is decided per pair, and `detail` says which were used.
- Neither the files nor the tool calls are written to the report or the logs: either can
  hold anything the session read. They are kept in memory, like the run's other results,
  until the skill is scored.

`sim` is a line diff: difflib's ratio over the two texts' lines, with surrounding
whitespace removed and blank lines dropped, so re-indenting or an extra blank line is not a
different result. Two empty texts are identical. At most 2,000 lines of each are compared.
- **Same bugs.** Two failed runs always agree on the outcome, and agree fully only if they
  failed the same way: `reasons` is the run's check reasons, which the runner joins with
  `; `, compared as a sequence. The same failed checks with the same reasons are the same
  flaw, repeated. That is consistent behaviour, though wrong, so it scores higher than
  failing differently each time, and Quality records that it is wrong.
- **Different outcomes.** A pass and a failure are different results however alike their
  text or call counts, so such a pair scores `0` on output and method; only its score term
  can be above `0`.

## 2. How the terms combine

```
O_t, S_t, X_t, M_t = mean over pairs of the four agreements
R_t = (O_t + S_t + X_t + M_t) / 4
R   = mean over tasks of R_t
```

Unweighted, as for efficiency: no criterion has a backed claim to more weight. For binary
scores, scoring.md's examples hold exactly:

| Runs | Outcome | Score | Output | Method | Robustness |
|---|---|---|---|---|---|
| Pass, pass, pass (same output and method) | 1 | 1 | 1 | 1 | 1.000 |
| Fail, fail, fail (same bug) | 1 | 1 | 1 | 1 | 1.000 |
| Pass, fail, fail (failures alike) | 1/3 | 1/3 | 1/3 | 1/3 | 0.333 |

These are the Robustness scores in the report. In `overall`, Robustness counts scaled by
the with-skill pass rate (evaluate.md §5.1): the "fail, fail, fail" skill above is fully
robust but adds nothing to `overall`, so it cannot outrank a skill that works most of the
time on consistency alone (MET-60). **[PROPOSED]** Like the terms above, the scaling is
for team review: it makes the pass rate count in both Quality and Robustness
(evaluate.md §5.1 and open question 5). Reports record it as `overall_version` 2.

Passing every time, by different code and routes, keeps outcome and score at 1 while
output and method fall, so the skill lands between the two (criterion 3). Failing three
different ways keeps outcome between 0.5 and 1.

The report gives the weakest task in `reason`, and in `detail` the four means and what
output and method were compared on (produced files or replies; tool calls or call counts).

## 3. Evidence rules

- **Baseline** runs are not scored. Their plain pass/fail agreement is added to `detail` as
  context (scoring.md).
- **At least two runs** per task are needed. With one run per task, Robustness is `skipped`.
- **A complete run matrix** is required (scoring.md, scoring conventions). If tasks have
  different numbers of with-skill runs, fewer than `runs_per_task` when the caller gives
  it, run numbers other than 1 to `runs_per_task` (runs 1 and 3 of 2 hide a lost run 2),
  or two results claim the same task and run, Robustness is `error` with no score:
  a lost run must not quietly leave the denominator.
- **Every planned task** must be there when the caller gives the planned task ids, as
  the runner does. A task that lost every with-skill run (for example, its LLM judge was
  unavailable) is `error`, not a task left out of the mean; a run of a task that was not
  planned is `error` too.
- No with-skill runs at all is `skipped`.

## 4. Implementation

- [`metaskill/evaluate/robustness.py`](../metaskill/evaluate/robustness.py) — pure logic
  over runner results, no agent run and no model call.
  - `score_from_runs(results, *, runs_per_task=None, task_ids=None, files=None, tools=None)`
    holds §1–§3. `task_ids` are the planned tasks; `files` and `tools` map
    `(task_id, run)` to what that run produced and the tool calls it made.
  - `score_from_runner(result, config)` scores a
    [`RunnerResult`](evaluate/runner.md#25-what-it-returns) as it is: its `tests`, its
    planned `task_ids`, its with-skill `produced` files and `tool_sequences`, and
    `config.runs_per_task`, so every rule in §3 applies.
  - `task_consistency(runs, files=None, tools=None)` returns one task's four terms
    (`TaskConsistency`, with how many pairs used files and tool calls), for tests and
    diagnostics.
- [`metaskill/evaluate/trace.py`](../metaskill/evaluate/trace.py) — `produced_files`
  (the diff against the fixtures, normalised, with its limits: 256 KB a file and 1 MB a
  run read as content, the rest as digests; 500 files) and `tool_sequence` (the calls,
  normalised). Standard library only.
- The formula is versioned: `models.ROBUSTNESS_VERSION` (now `3`) is recorded in every
  report as `robustness_version`, and shown in the Markdown report. Robustness, and so
  `overall`, from reports of different versions does not compare, even under the same
  config hash; a report without it was written by version 1.
  - `score_runs(skill, config, runs)` is evaluate's entry point when it ran a task file
    (`TASK_DIMENSIONS` in `__init__.py`, [evaluate.md §6](evaluate.md)): the same
    `RunnerResult` that Quality and Efficiency score, through `score_from_runner`. A run the
    runner could not make (`runs.errors`) is missing from the matrix, so Robustness is
    `error`, and its `detail` names the runner's first error; errors that cost only
    baseline runs leave the score standing, with a count in `detail`.
  - `score(skill, config, llm=...)` is the call without a task file: `skipped` ("no tasks
    were given").
- Ranking: [`rank.py`](../metaskill/evaluate/rank.py). The value goes into `overall`
  with weight 3, scaled by the with-skill pass rate (`rank.robustness_credit`,
  evaluate.md §5.1), and when `overall` and lift tie,
  Robustness is the third dimension compared, after Safety and Quality (evaluate.md
  §5.2). A skill whose Robustness is `skipped` (one run per task) or `error` (lost runs)
  has no `overall` and is listed as unranked, with the reason, never ranked on the other
  five.
- Runner: [`metaskill/evaluate/runner.py`](../metaskill/evaluate/runner.py) records
  `RunnerResult.task_ids` and, for with-skill runs, `RunnerResult.produced` (in `_judge`,
  from the judges' copy, before it is removed) and `RunnerResult.tool_sequences` (from
  `AgentRun.tool_sequence`, which `HermesAgent` fills from the session's messages).
- Tests: [`tests/test_robustness.py`](../tests/test_robustness.py) on recorded results,
  [`tests/test_robustness_sanity.py`](../tests/test_robustness_sanity.py) on the formula as
  a whole (recorded runs of a real evaluation in
  `tests/fixtures/robustness/ab-test-readout-opus.json`, with the scores each formula
  version gives them, and designed runs a consistent skill must win),
  [`tests/test_trace.py`](../tests/test_trace.py) on the capture and normalisation,
  [`tests/test_runner.py`](../tests/test_runner.py) from a fake agent's runs through
  `score_from_runner`, and [`tests/test_evaluate_tasks.py`](../tests/test_evaluate_tasks.py)
  through `evaluate_skill` and `rank_skills`, where a skill that answers differently each
  run ranks below one that does not, all else equal.

## 5. Open questions

1. **Weights.** The four terms are equal. Outcome and score overlap for binary scores
   (scoring.md); output and method overlap when the output is the work itself; and the
   produced files overlap with outcome when the checks grade them, which is why the reply
   is half of output (§1).
2. **Method without transcripts. Closed (MET-74).** Comparing whole transcripts did add
   noise: every one of 175 `ab-test-readout` transcripts held the final reply (counting the
   output's wording twice), 35 held `ls -la` timestamps, and all held the prompt and the
   Hermes header, which only diluted the score. Method now compares the names of the tools
   called, in order (§1); call counts remain the fallback for an agent that records no
   tool calls.
3. **Long outputs. Closed (MET-74).** Output now compares the files the run produced (§1).
   Changing the measure alone (a word diff of the reply, a tool-name sequence) raised the
   level but left the SD where it was (0.017 against 0.015); comparing the work removed
   most of it. Parsing the files out of the transcript does not work: only 60 of 175 runs
   wrote theirs with `write_file`, the rest through the terminal, and as a proxy it
   doubled the SD, to 0.040, so the runner reads them from the run's folder.
4. **Run count.** Three runs give three pairs. On `ab-test-readout`, 5 runs per task cut
   the SD by about 35% whatever the terms, at about 67% more task runs (with and without
   the skill). The default stays 3; the settings menu marks 5 as recommended, for
   ranking skills whose scores are close.
5. **How strict file comparison is. Closed (MET-74).** Exact matching scored correct
   readouts as different whenever the model rounded a number differently, and made the
   output term swing (SD 0.130 across 5 Opus evaluations). Numbers now agree within one
   unit of the coarser one's last decimal place and at most 0.01 apart (§1). The task's
   own check tolerance was the alternative; this needs nothing from the task file.
6. **Tool names or tool calls for method. Closed (MET-74).** Calls with their arguments,
   compared whole, gave 0.31–0.56 on Opus runs that passed every time (SD 0.088): no two
   runs write a command alike. Names alone gave 0.82–1.00 but told nothing apart on a
   skill that uses only the terminal, and scored the baseline as consistent as the skill.
   Version 3 compares names, programs and files (§1): 0.90–0.98 on the latest Opus
   evaluations, with "same tool, different approach" told apart in part.
