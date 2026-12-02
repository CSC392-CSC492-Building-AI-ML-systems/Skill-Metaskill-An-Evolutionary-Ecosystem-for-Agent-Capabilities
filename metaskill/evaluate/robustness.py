"""Robustness dimension (docs/evaluate-robustness.md).

Does the skill behave the same way each time it does the same task? Pure logic over the
runner's with-skill results: it runs no agent and calls no model. Consistency is not
correctness: a skill that fails every run in the same way is robust and has poor Quality.

For every pair of with-skill runs of a task, four agreements in [0, 1] are measured:

- outcome: both passed (1); both failed (0.5, up to 1 the more alike their failures, so
  repeating the same bug is consistent); one passed and one failed (0)
- score: 1 - |score_i - score_j|
- output: the mean of how alike the files the two runs produced are (trace.produced_files)
  and how alike their replies are, word by word. Files path by path: JSON key by key,
  numbers matching when within one unit of the less precise one's last decimal place and
  no further apart than NUMBER_TOLERANCE of their size; text by a line diff, so code that
  changes counts. When neither run produced a file, or either run's files could not be
  read, the replies alone.
- method: how alike the two runs' tool calls are, as a sequence of each call's tool name
  and the programs and files it names (trace.tool_sequence: not how a command or script
  is written, nor results or prose), or, for an agent that does not record them, how
  alike their tool-call and model-call counts are

The reply's wording, the tools' results (timestamps, clipped output), how a command or
script is written and how a number is rounded all vary between runs that do the same thing,
so none of them is compared exactly (MET-74). Exact comparisons made Robustness swing
between identical evaluations: one run wrote a p-value as 0.0163, the next as 0.016341, and
the same calculation was scripted differently each time. Comparing only the files and the
tools' names (robustness_version 2) went too far the other way: a produced file is usually
what the task's checks grade, so any two passing runs agreed on it, and with one or two
tools every run looked alike; Robustness sat near 1 for the skill and its baseline alike.
The reply stays in output and the programs and files in method for that reason (version 3).

Output and method are compared only between runs with the same outcome. A pass and a
failure are different results however alike their text or call counts, so such a pair
agrees on nothing but its score term, which keeps scoring.md's binary examples exact.

A task's value is the unweighted mean of the four, each averaged over its run pairs, and
Robustness is the mean over tasks. `score_from_runs` holds the method. `score_from_runner`
scores a runner.RunnerResult as it is: the planned tasks and runs per task, so a lost run
is an error rather than a smaller denominator, and the with-skill runs' produced files
and tool calls for the output and method terms.

Evaluate's entry points (evaluate.md 6): `score_runs(skill, config, runs)` when it ran a
task file, the same RunnerResult Quality and Efficiency score (TASK_DIMENSIONS); `score`
without one, which is `skipped`. The overall score and the ranking then use the value like
any other dimension's (rank.py).
"""

from __future__ import annotations

import dataclasses
import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from itertools import combinations
from statistics import mean
from typing import TYPE_CHECKING, Any

from .judge import MAX_REASON_CHARS, clean
from .models import (
    NO_TASKS, Dimension, DimensionScore, EvaluationConfig, Metrics, Skill, Status, TestResult,
    Variant)
from .trace import JSON, TEXT, ProducedFile, ProducedFiles

if TYPE_CHECKING:  # runner imports the sandbox; scoring does not need it
    from .runner import RunnerResult

# The runner appends " (full log: <folder>/logs/<task>-<variant>-r<run>.txt)" to every
# output (runner.md 2.4). The path differs on every run, so it is removed before comparing.
_LOG_SUFFIX = re.compile(r" \(full log: [^()\n]*\)\Z")

# Lines compared per text file, and words per reply. Diffs are quadratic in the worst
# case; the start of a text is compared when it is longer.
MAX_LINES = 2000
MAX_WORDS = 5000
# Two numbers in a produced JSON file match when they are within one unit of the last
# decimal place of the less precise one (0.0163 and 0.016341; 0.0323 and 0.03235, both
# rounded from 0.032349) and at most this fraction of the larger one apart, so a coarse
# value never matches a different one (1 and 1.4, 0.001 and 0.002) whatever its scale
# (12500.5 and 12500.6 match). Tuned on p-values (MET-74): 0.032 and 0.032349 are 1.1%
# apart, so 1% would count a value rounded twice as a different one; more than 2.5% would
# let values that differ in their correctness pass as rounding.
NUMBER_TOLERANCE = Decimal("0.025")

# Call counts that describe how a run went about the task, when its tool calls were not
# recorded.
# Token counts are left out: they measure volume, which the output comparison covers.
_METHOD_SIGNALS = (lambda m: m.tool_calls, lambda m: m.llm_calls)

RunKey = tuple[str, int]  # (task_id, run)
Files = Mapping[RunKey, ProducedFiles]  # what each run produced (RunnerResult.produced)
Tools = Mapping[RunKey, list[str]]  # each run's tool calls in order (RunnerResult.tool_sequences)


@dataclass(frozen=True)
class TaskConsistency:
    """One task's agreements, each the mean over its distinct run pairs, in [0, 1]."""

    task_id: str
    runs: int
    passed: int
    outcome: float
    score: float
    output: float
    method: float
    # Of the pairs alike in outcome (the only ones output and method compare): how many
    # were compared on produced files rather than replies, and on tool calls rather than
    # call counts.
    compared: int = 0
    file_pairs: int = 0
    tool_pairs: int = 0

    @property
    def value(self) -> float:
        return (self.outcome + self.score + self.output + self.method) / 4


def score(skill: Skill, config: EvaluationConfig, llm: Any = None) -> DimensionScore:
    """Robustness without task runs: skipped. Evaluate calls score_runs when it ran tasks."""
    return _unscored(Status.SKIPPED,
                     NO_TASKS)


def score_runs(skill: Skill, config: EvaluationConfig, runs: RunnerResult) -> DimensionScore:
    """Robustness from one skill's task runs, as evaluate passes them; the skill is not
    re-read.

    A run the runner could not make (runs.errors: the sandbox or the agent's setup failed)
    is missing from the run matrix, so it can only make Robustness an `error`, never a
    score over fewer runs; the detail then names the runner's first error, which is the
    cause. An error that cost only baseline runs leaves the with-skill result standing
    (a score, or `skipped` for one run per task), and the detail says how many runs were
    left out.
    """
    result = score_from_runner(runs, config)
    if not runs.errors:
        return result
    count = f"{len(runs.errors)} run(s) the runner could not make"
    made_with_skill = any(t.variant is Variant.WITH_SKILL for t in runs.tests)
    if result.status is Status.ERROR or not made_with_skill:
        return _unscored(Status.ERROR, clean(
            f"{result.detail}; {count}; first: {runs.errors[0]}", MAX_REASON_CHARS))
    # The with-skill matrix is complete (score_from_runner checked it), so only baseline
    # runs were lost.
    return dataclasses.replace(result, detail=f"{result.detail}; {count} were left out "
                                              "(baseline only)")


def score_from_runner(result: RunnerResult, config: EvaluationConfig) -> DimensionScore:
    """Robustness of one skill's RunnerResult, with the evidence rules applied in full:
    every planned task must have config.runs_per_task with-skill runs, and the files and
    tool calls the runner recorded decide the output and method terms."""
    return score_from_runs(result.tests, runs_per_task=config.runs_per_task,
                           task_ids=result.task_ids or None,
                           files=result.produced, tools=result.tool_sequences)


def score_from_runs(results: Iterable[TestResult], *, runs_per_task: int | None = None,
                    task_ids: Iterable[str] | None = None, files: Files | None = None,
                    tools: Tools | None = None) -> DimensionScore:
    """Robustness in [0, 1] from the runner's results (docs/evaluate-robustness.md 2-4).

    Only with-skill runs are scored; baseline runs, if given, are reported as context.
    runs_per_task, when given (config.runs_per_task), is the number of runs every task
    must have: a task with fewer lost runs, and scoring it anyway would hide that.
    task_ids, when given, are the planned tasks: one with no with-skill run at all lost
    them all, and must not quietly leave the mean, and a run of an unplanned task is not
    this evaluation's. files and tools map (task_id, run) to what that run produced and
    the tool calls it made (RunnerResult.produced, .tool_sequences), for the output and
    method agreements; a run missing from files produced none, and one missing from tools
    is compared on its call counts.
    """
    records = list(results)
    with_skill = [r for r in records if r.variant == Variant.WITH_SKILL]
    baseline = [r for r in records if r.variant == Variant.BASELINE]
    if not with_skill:
        return _unscored(Status.SKIPPED, "no with-skill task runs")

    by_task, problem = _group(with_skill)
    if problem:
        return _unscored(Status.ERROR, problem)
    if task_ids is not None:
        planned = set(task_ids)
        if unplanned := sorted(set(by_task) - planned):
            return _unscored(Status.ERROR,
                             f"with-skill runs of unplanned task(s): {', '.join(unplanned)}")
        if lost := sorted(planned - set(by_task)):
            return _unscored(Status.ERROR,
                             f"incomplete run matrix: no with-skill runs of planned "
                             f"task(s) {', '.join(lost)}")
    counts = {len(runs) for runs in by_task.values()}
    if runs_per_task is not None and counts != {runs_per_task}:
        return _unscored(Status.ERROR,
                         f"incomplete run matrix: expected {runs_per_task} with-skill "
                         f"run(s) per task, found {_counts(by_task)}")
    if runs_per_task is not None:
        # The right count of runs can still hide a lost one: runs 1 and 3 of 2 planned
        # mean run 2 is missing and run 3 is not this plan's.
        expected = set(range(1, runs_per_task + 1))
        for task_id, runs in sorted(by_task.items()):
            if (numbers := {r.run for r in runs}) != expected:
                return _unscored(Status.ERROR,
                                 f"incomplete run matrix: task {task_id} has run(s) "
                                 f"{', '.join(map(str, sorted(numbers)))}, expected "
                                 f"1 to {runs_per_task}")
    if max(counts) < 2:
        return _unscored(Status.SKIPPED,
                         "one run per task cannot measure consistency; at least two needed")
    if len(counts) > 1 or min(counts) < 2:
        return _unscored(Status.ERROR,
                         f"incomplete run matrix: tasks have different numbers of "
                         f"with-skill runs ({_counts(by_task)})")

    tasks = [task_consistency(runs, files, tools) for _, runs in sorted(by_task.items())]
    value = mean(t.value for t in tasks)
    weakest = min(tasks, key=lambda t: (t.value, t.task_id))
    runs = tasks[0].runs
    compared = sum(t.compared for t in tasks)
    output_source = _source(sum(t.file_pairs for t in tasks), compared,
                            "produced files and replies", "replies",
                            "produced files and replies, replies alone where neither run "
                            "wrote one")
    method_source = _source(sum(t.tool_pairs for t in tasks), compared, "tool calls",
                            "call counts", "tool calls where recorded, otherwise call counts")
    detail = (f"outcome {mean(t.outcome for t in tasks):.2f}, "
              f"score {mean(t.score for t in tasks):.2f}, "
              f"output {mean(t.output for t in tasks):.2f} (from {output_source}), "
              f"method {mean(t.method for t in tasks):.2f} (from {method_source})")
    context = _baseline_agreement(baseline)
    if context is not None:
        detail += f"; baseline outcome agreement {context:.2f} (context, not scored)"
    return DimensionScore(
        Dimension.ROBUSTNESS, value, Status.OK,
        reason=(f"{len(tasks)} task(s), {runs} runs each; least consistent: "
                f"{weakest.task_id} ({weakest.value:.2f})"),
        detail=detail)


def task_consistency(runs: list[TestResult], files: Files | None = None,
                     tools: Tools | None = None) -> TaskConsistency:
    """The agreements of one task's runs (at least two, all with the skill). files and
    tools are score_from_runs's."""
    if len(runs) < 2:
        raise ValueError("consistency needs at least two runs")
    files, tools = files or {}, tools or {}
    outcome, scores, outputs, methods = [], [], [], []
    compared = file_pairs = tool_pairs = 0
    for a, b in combinations(runs, 2):
        outcome.append(_outcome_agreement(a, b))
        scores.append(1 - abs(a.score - b.score))
        if a.passed != b.passed:  # different results: their work and method cannot agree
            outputs.append(0.0)
            methods.append(0.0)
            continue
        compared += 1
        # None: the run's folder could not be read, so what it produced is unknown, not
        # nothing. Such a pair is compared on its replies, as if neither wrote a file.
        made_a, made_b = files.get(_key(a)), files.get(_key(b))
        replies = _word_similarity(_output(a), _output(b))
        if made_a is not None and made_b is not None and (made_a or made_b):
            # The files are often exactly what the checks grade, so two passing runs agree
            # on them almost by definition; the reply is what is left free to vary.
            outputs.append((_files_agreement(made_a, made_b) + replies) / 2)
            file_pairs += 1
        else:  # the reply is all either run left
            outputs.append(replies)
        calls_a, calls_b = tools.get(_key(a)), tools.get(_key(b))
        if calls_a is not None and calls_b is not None:
            methods.append(_sequence_similarity(calls_a, calls_b))
            tool_pairs += 1
        else:
            methods.append(_call_agreement(a.metrics, b.metrics))
    return TaskConsistency(
        task_id=runs[0].task_id, runs=len(runs), passed=sum(r.passed for r in runs),
        outcome=mean(outcome), score=mean(scores), output=mean(outputs),
        method=mean(methods), compared=compared, file_pairs=file_pairs,
        tool_pairs=tool_pairs)


def _outcome_agreement(a: TestResult, b: TestResult) -> float:
    """1 if both passed; 0 if only one did. Two failures agree on the outcome, and agree
    fully only if they failed the same way: the same failed checks, with the same reasons,
    are the same bug repeated, which is consistent behaviour even though it is wrong."""
    if a.passed != b.passed:
        return 0.0
    if a.passed:
        return 1.0
    return 0.5 + 0.5 * SequenceMatcher(
        None, a.reason.split("; "), b.reason.split("; "), autojunk=False).ratio()


def _call_agreement(a: Metrics, b: Metrics) -> float:
    """How alike two runs' call counts are: per signal the smoothed ratio
    (min + 1) / (max + 1), averaged. A signal not measured on either run is left out."""
    ratios = []
    for signal in _METHOD_SIGNALS:
        x, y = signal(a), signal(b)
        if x is None or y is None:
            continue
        ratios.append((min(x, y) + 1) / (max(x, y) + 1))
    return mean(ratios) if ratios else 1.0


def _key(result: TestResult) -> RunKey:
    return (result.task_id, result.run)


def _output(result: TestResult) -> str:
    return _LOG_SUFFIX.sub("", result.output)


def _files_agreement(a: ProducedFiles, b: ProducedFiles) -> float:
    """The mean, over every path either run produced, of how alike its two versions are."""
    return mean(_file_agreement(a.get(path), b.get(path)) for path in sorted({*a, *b}))


def _file_agreement(a: ProducedFile | None, b: ProducedFile | None) -> float:
    """1 for the same normalised content; JSON key by key (_value_agreement); a line diff
    for two texts, so code that changes still counts; otherwise (binary, deleted, or a file
    only one run made) 0."""
    if a is None or b is None or a.kind != b.kind:
        return 0.0
    if a == b:
        return 1.0
    if a.kind == JSON:
        try:
            return _value_agreement(json.loads(a.content), json.loads(b.content))
        except (ValueError, RecursionError):
            return 0.0
    return _similarity(a.content, b.content) if a.kind == TEXT else 0.0


def _value_agreement(a: Any, b: Any) -> float:
    """How alike two JSON values are, in [0, 1]: objects key by key over every key either
    has (a key only one has does not agree), arrays position by position over the longer,
    anything else matching or not (_same_value)."""
    if isinstance(a, dict) and isinstance(b, dict):
        keys = sorted({*a, *b})
        if not keys:
            return 1.0
        return mean(_value_agreement(a[k], b[k]) if k in a and k in b else 0.0 for k in keys)
    if isinstance(a, list) and isinstance(b, list):
        longer = max(len(a), len(b))
        if not longer:
            return 1.0
        return sum(_value_agreement(x, y) for x, y in zip(a, b)) / longer
    return 1.0 if _same_value(a, b) else 0.0


def _same_value(a: Any, b: Any) -> bool:
    """Two JSON scalars match: numbers as _same_number, anything else equal and of the
    same type (true is not 1)."""
    if _is_number(a) and _is_number(b):
        return _same_number(a, b)
    return type(a) is type(b) and a == b


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _same_number(a: float, b: float) -> bool:
    """Within one unit of the last decimal place of the less precise number, and at most
    NUMBER_TOLERANCE of the larger one's size apart. One unit, not half: a value rounded
    twice (0.032349 to 0.03235, then to 0.0324) lands a full unit from one rounded once
    (0.0323). Two integers are counts, not rounded values: they match only when equal.
    Computed in decimal, as written, so 0.5 and 0.51 are exactly 0.01 apart."""
    if a == b:
        return True
    if isinstance(a, int) and isinstance(b, int):
        return False
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    try:
        x, y = Decimal(repr(a)), Decimal(repr(b))
    except InvalidOperation:
        return False
    apart = abs(x - y)
    unit = Decimal(1).scaleb(-min(_places(a), _places(b)))
    return apart <= unit and apart <= NUMBER_TOLERANCE * max(abs(x), abs(y))


def _places(number: float) -> int:
    """Decimal places the number is written with, as JSON gives it (0.0163 has 4, 8.0 has
    1, an integer 0)."""
    exponent = Decimal(repr(number)).as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _sequence_similarity(a: list[str], b: list[str]) -> float:
    """difflib's ratio over two sequences of items; two empty ones are identical."""
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _word_similarity(a: str, b: str) -> float:
    """Word similarity in [0, 1]: a reworded sentence keeps most of its words, where a
    line diff would count the whole paragraph as different."""
    return _sequence_similarity(a.split()[:MAX_WORDS], b.split()[:MAX_WORDS])


def _similarity(a: str | None, b: str | None) -> float:
    """Line similarity in [0, 1] (difflib's ratio over lines). Lines are compared with
    surrounding whitespace removed and blank lines dropped, so re-indentation or an extra
    blank line is not a different result. Two empty texts are identical."""
    return _sequence_similarity(_lines(a), _lines(b))


def _lines(text: str | None) -> list[str]:
    lines = (line.strip() for line in (text or "").splitlines())
    return [line for line in lines if line][:MAX_LINES]


def _group(results: list[TestResult]) -> tuple[dict[str, list[TestResult]], str]:
    """{task_id: runs in run order}, or a reason the evidence cannot be scored."""
    by_task: dict[str, list[TestResult]] = {}
    seen: set[tuple[str, int]] = set()
    for r in results:
        if (r.task_id, r.run) in seen:
            return {}, f"duplicate run {r.run} of task {r.task_id}"
        seen.add((r.task_id, r.run))
        by_task.setdefault(r.task_id, []).append(r)
    return {t: sorted(runs, key=lambda r: r.run) for t, runs in by_task.items()}, ""


def _baseline_agreement(baseline: list[TestResult]) -> float | None:
    """Plain pass/fail agreement of the baseline runs, for context (scoring.md: baseline
    consistency is retained but not part of the skill's score)."""
    by_task: dict[str, list[bool]] = {}
    for r in baseline:
        by_task.setdefault(r.task_id, []).append(r.passed)
    pairs = [float(a == b) for outcomes in by_task.values()
             for a, b in combinations(outcomes, 2)]
    return mean(pairs) if pairs else None


def _source(used: int, compared: int, every: str, none: str, some: str) -> str:
    """Which evidence a term was compared on, over `compared` pairs."""
    if compared == 0:
        return "no pair alike in outcome"
    return every if used == compared else none if used == 0 else some


def _counts(by_task: Mapping[str, list[TestResult]]) -> str:
    return ", ".join(f"{t}: {len(runs)}" for t, runs in sorted(by_task.items()))


def _unscored(status: Status, detail: str) -> DimensionScore:
    return DimensionScore(Dimension.ROBUSTNESS, None, status, reason="Not scored",
                          detail=detail)
