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
`robustness_version` 3). The formula has had three versions; §6 gives how each was
measured and the results.

- **Version 1** (main before MET-74) compared a line diff of the replies and of the whole
  transcripts. It measured mostly prose and noise: one changed word made a whole
  paragraph differ, and every transcript holds the prompt, the Hermes header, the reply
  again and `ls -la` timestamps. On `ab-test-readout` it held Robustness near 0.67 for a
  skill whose readouts were identical every run, and moved it with the wording (Opus SD
  0.016).
- **Version 2** compared the work instead, and changed twice under the one label. First
  it compared JSON files exactly and tool calls whole, with their arguments, which was
  **noisier** than version 1: every model rounds the same p-value differently from run to
  run (`0.0163`, `0.016341`, `0.03235`), and no two runs write a command alike. Then it
  compared numbers within a tolerance and tools by name only, which **inflated** the
  score. On `ab-test-readout` the only produced file is `readout.json`, whose three values
  are exactly what the checks assert, so any two passing runs agreed on it (output 1.00 on
  every task that passed), and every run used only `terminal` and `write_file`. Opus
  scored 0.977 and its baseline 0.966: Robustness said little beyond "it passed".
- **Version 3** keeps version 2's loose comparisons and gives each term back something to
  measure: the reply is half of output, compared word by word, and method compares each
  call's programs and files as well as its tool (below). Opus scores 0.916 with an SD of
  0.005, the lowest of the three versions, ahead of its baseline in 13 of 14 evaluations;
  Haiku 0.846 (SD 0.039, from its own variation: a with-skill run that sometimes fails,
  tools used in a different order).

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
    decimal place of the less precise one **and** at most `NUMBER_TOLERANCE` (2.5%) of the
    larger one's size apart, computed in decimal as written: `0.0163` and `0.016341` agree,
    as do `0.0323` and `0.03235` (both from 0.032349), and `12500.5` and `12500.6`; `1` and
    `1.4`, `0.0163` and `0.0263`, or `0.001` and `0.002` (a doubling) do not. Two integers
    are counts and agree only when equal (`100` and `101` do not). The tolerance was tuned
    on the p-values of `ab-test-readout`: `0.032` and `0.032349` (one value rounded twice)
    are 1.1% apart, so a 1% bound would count rounding as a difference; a bound above 2.5%
    would let values that differ in correctness pass as rounding (`0.5` and `0.52` do not
    agree). Other values agree
    when equal and of the same type (`true` is not `1`).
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
  alone. A run whose folder could not be read has no entry in `produced`: what it produced
  is unknown, not nothing, so its pairs are compared on the replies alone too. The reply stays in even when there are files because a produced file is often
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
  file: a path with a slash, or a name with a known extension (`scipy.stats` is not a
  file), including an option's value (`--out=result.json`); a folder's trailing slash is
  dropped (`data/` and `/work/data` are `data`). Continued lines (ending in `\`) are
  joined. Heredoc bodies and quoted strings are removed from a command first, except a
  quoted file name, which is kept without its quotes (`cat 'a.csv'` and `cat a.csv`
  agree); a here-string (`<<<`) and a `<<` inside quotes start no heredoc. Also removed
  are `cd` and its folder, variable assignments, `sudo`/`env`/`timeout`/`xargs`-style
  wrappers with their own options (`sudo -u root cat a.json` and `timeout 60 python3`
  run `cat` and `python`), shell keywords and loop headers (`for f in *.csv; do
  python3 …` runs `python`), `$((…))`, fd redirections (`2>&1`, `>&2`; `&> out.txt`
  names `out.txt`), and `/dev/` redirections. A program spelt two ways is one program:
  `python3.12` and `python` are `python`, `[`/`[[` are `test`, `bash`/`zsh` are `sh`,
  `python3 -m pytest` is `pytest`, and a script run directly is its interpreter running
  it (`./run.py` is `python` with `run.py`, `./run.sh` is `sh` with `run.sh`). What a call writes, the tools'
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
   Hermes header, which only diluted the score. Method now compares the tool calls, in
   order, by name, program and file (§1); call counts remain the fallback for an agent
   that records no tool calls.
3. **Long outputs. Closed (MET-74).** Output now compares the files the run produced (§1).
   Changing the measure alone (a word diff of the reply, a tool-name sequence) raised the
   level but left the SD where it was (0.017 against 0.015); comparing the work removed
   most of it. Parsing the files out of the transcript does not work: only 60 of 175 runs
   wrote theirs with `write_file`, the rest through the terminal, and as a proxy it
   doubled the SD, to 0.040, so the runner reads them from the run's folder.
4. **Run count.** Three runs give three pairs, five give ten. On `ab-test-readout` with
   Opus, under version 3, 5 runs per task cut the SD between evaluations by 33%, from
   0.006 to 0.004, at 67% more task runs (with and without the skill); the baseline's SD
   falls by the same share (§6). The default stays 3; the settings menu marks 5 as
   recommended, for ranking skills whose scores are close.
5. **How strict file comparison is. Closed (MET-74).** Exact matching scored correct
   readouts as different whenever the model rounded a number differently, and made the
   output term swing (SD 0.130 across 5 Opus evaluations). Numbers now agree within one
   unit of the coarser one's last decimal place and at most 2.5% of their size apart (§1);
   an absolute 0.01 cap, the first version, made large values never agree and let small
   ones double. The task's
   own check tolerance was the alternative; this needs nothing from the task file.
6. **Tool names or tool calls for method. Closed (MET-74).** Calls with their arguments,
   compared whole, gave 0.31–0.56 on Opus runs that passed every time (SD 0.088): no two
   runs write a command alike. Names alone gave 0.82–1.00 but told nothing apart on a
   skill that uses only the terminal, and scored the baseline as consistent as the skill.
   Version 3 compares names, programs and files (§1): the method term is 0.92–0.99 on
   Opus (SD 0.020) and 0.66–0.85 on Haiku, with "same tool, different approach" told
   apart in part.
7. **The reply's weight in output.** It is half the term whenever files were produced.
   Counting only the files the checks do not grade would be exact, but a task file cannot
   say which those are (an `exit_code` check is any command); a `deliverables` field per
   task would let it.

## 6. Validation (MET-74)

**Method.** Every `ab-test-readout` evaluation whose run logs were kept (14 with
`claude-opus-5-5`, 11 with `claude-haiku-5-5`, 3 runs per task, 5 tasks, with and without
the skill: 750 runs) was rescored offline under each formula version, from the code at
`4ab189a` (version 1), `6ec2d79` (version 2) and this branch (version 3). Each run's
reply, tool calls and verdict come from its log; its `readout.json` is the last readout
the transcript shows (written, printed back, or quoted in the reply). That is a proxy the
runner does not use (open question 3), so it was checked: wherever a report was written by
the formula being rescored, the rescored value matches the reported one to three decimals
(version 1: 6 Haiku reports; version 2: 5 Opus reports; version 3: 4 Opus reports). The
baseline runs are scored as if they were the skill's, which no report does, to see
whether the formula tells a consistent skill from the agent on its own.

**Results**, mean over evaluations (SD between evaluations):

| | Version 1 | Version 2 | Version 3 |
|---|---|---|---|
| Opus, with the skill | 0.673 (0.016) | 0.977 (0.010) | **0.916 (0.005)** |
| Opus, baseline | 0.657 | 0.966 | 0.904 |
| Opus, skill ahead of baseline | 10 of 14 | 13 of 14 | 13 of 14 |
| Haiku, with the skill | 0.642 (0.035) | 0.940 (0.042) | **0.846 (0.039)** |
| Haiku, baseline | 0.620 | 0.884 | 0.805 |
| Haiku, skill ahead of baseline | 9 of 11 | 8 of 11 | 8 of 11 |
| Haiku, the 9 evaluations that passed every run | 0.655 (0.023) | 0.959 (0.009) | 0.865 (0.008) |

- Version 3 is the steadiest on Opus, and as steady as version 2 on Haiku; Haiku's
  spread between evaluations comes from the two in which a with-skill run failed (0.764
  each), not from the formula.
- Version 3 sits about 0.06 (Opus) and 0.09 (Haiku) below version 2, with room above it:
  under version 3 the output term is 0.69–0.73 on Opus, where version 2 gave 1.00.
- The skill's lead over its baseline is small on Opus (+0.012) and larger on Haiku
  (+0.041), under versions 2 and 3 alike. On these tasks Opus is nearly as consistent
  without the skill; the baseline even fails `too-small` the same way every run, which
  is consistent by design.
- **5 runs per task** (open question 4). Two Opus evaluations at 5 runs scored 0.920 and
  0.916. Two values give no spread, so it was measured by resampling: every Opus
  with-skill run of each task (14 evaluations at 3 runs and the 2 at 5, 52 runs a task)
  was pooled, and 2,000 evaluations were drawn from the pool at each run count, `k` runs
  a task without replacement. At 3 runs the SD is 0.0060, close to the 0.005 the 14 real
  3-run evaluations show; at 5 runs it is 0.0040, 33% less. A 3-run evaluation lands
  within ±0.01 of the mean 90% of the time, a 5-run one 99%. The baseline's SD falls by
  the same share (0.0083 to 0.0055). The mean does not move (0.915): every pair is
  weighted alike, whatever the run count.
- Scoring takes about 4 ms per evaluation under version 3 (0.3 ms under version 2, 0.6 ms
  under version 1).

`tests/test_robustness_sanity.py` keeps the formula honest from here: on one recorded Opus
evaluation (`tests/fixtures/robustness/ab-test-readout-opus.json`) neither variant scores
0.95 or more and output is not saturated, and the scores are pinned per
`ROBUSTNESS_VERSION`, so a formula change that moves them fails until the version is
bumped; on designed runs, a steady skill beats a baseline that reaches the same readout
another way each time by at least 0.1, and the same readout alone does not earn full
marks.
