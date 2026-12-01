"""Sanity checks on the Robustness formula itself (docs/evaluate-robustness.md, MET-74).

The other robustness tests check each term on hand-made runs. These check that the formula
as a whole can still tell a consistent skill from an inconsistent one. Version 2 could not:
a produced file is usually exactly what the task's checks grade, and with one or two tools
every run looked alike, so any skill that passed scored near 1, and its baseline did too.

Recorded runs: tests/fixtures/robustness/ab-test-readout-opus.json, from a real evaluation
of ab-test-readout (claude-opus-5-5, 5 tasks, 3 runs per task, with and without the skill).
"""

import json
from pathlib import Path

import pytest

from metaskill.evaluate.models import (
    ROBUSTNESS_VERSION, JudgeType, Metrics, TestResult, Variant)
from metaskill.evaluate.robustness import score_from_runs, task_consistency
from metaskill.evaluate.trace import JSON, ProducedFile, tool_sequence

RECORDED = Path(__file__).parent / "fixtures" / "robustness" / "ab-test-readout-opus.json"
ROOT = "/work"  # the run folder in the recorded runs' sandbox

# Robustness of the recorded runs, (with the skill, the baseline scored as if it were the
# skill), under each formula version. A change to the formula that moves these must bump
# models.ROBUSTNESS_VERSION and add its values here: version 2 changed twice under one
# label, so reports that did not compare looked as if they did.
EXPECTED = {
    "3": (0.9129, 0.9055),
}


def recorded(variant):
    """The recorded runs of one variant, as score_from_runs takes them: results, files and
    tool calls. Baseline runs are relabelled with_skill, to be scored as if a skill."""
    data = json.loads(RECORDED.read_text(encoding="utf-8"))
    results, files, tools = [], {}, {}
    for r in data["runs"]:
        if r["variant"] != variant:
            continue
        results.append(TestResult(
            task_id=r["task"], description="", variant=Variant.WITH_SKILL, run=r["run"],
            judge=JudgeType.DETERMINISTIC, passed=r["passed"], score=r["score"],
            reason=r["reason"], output=r["reply"],
            metrics=Metrics(tool_calls=r["tool_calls"], llm_calls=r["llm_calls"])))
        key = (r["task"], r["run"])
        files[key] = {path: ProducedFile(JSON, content) for path, content in r["files"].items()}
        tools[key] = tool_sequence([tuple(c) for c in r["calls"]], root=ROOT)
    return results, files, tools


def scored(variant):
    results, files, tools = recorded(variant)
    return score_from_runs(results, runs_per_task=3, files=files, tools=tools)


def tasks(variant):
    results, files, tools = recorded(variant)
    by_task = {}
    for r in results:
        by_task.setdefault(r.task_id, []).append(r)
    return {t: task_consistency(runs, files, tools) for t, runs in by_task.items()}


# --- The formula on recorded runs ----------------------------------------------------


def test_recorded_scores_change_only_with_the_formula_version():
    assert ROBUSTNESS_VERSION in EXPECTED, (
        f"no expected scores for robustness_version {ROBUSTNESS_VERSION}: add them here")
    skill, baseline = EXPECTED[ROBUSTNESS_VERSION]
    assert scored("with_skill").value == pytest.approx(skill, abs=5e-4), (
        "Robustness of the recorded runs moved: the formula changed, so bump "
        "models.ROBUSTNESS_VERSION and record the new values in EXPECTED")
    assert scored("baseline").value == pytest.approx(baseline, abs=5e-4)


def test_passing_every_run_does_not_saturate_output_or_method():
    # Every with-skill run passed, so outcome and score are 1 on every task. Output and
    # method must still have something to measure: version 2 gave output 1.00 on every
    # such task, as the readout is exactly what the checks grade.
    for task in tasks("with_skill").values():
        assert task.passed == task.runs and task.outcome == task.score == 1.0
        assert task.output < 0.9, task
        assert task.value < 1.0, task


@pytest.mark.parametrize("variant", ["with_skill", "baseline"])
def test_neither_variant_is_pinned_near_the_ceiling(variant):
    # Version 2 scored these runs 0.973 with the skill and 0.970 without: a skill's
    # Robustness said little beyond "it passed". Whether the skill beats its baseline on
    # recorded runs is the agent's doing, not the formula's (the skill is ahead in 13 of 14
    # recorded Opus evaluations and 8 of 11 Haiku ones, under version 2 and 3 alike), so it
    # is not asserted here; the design tests below check that the formula can tell the two
    # apart.
    assert scored(variant).value < 0.95


# --- The formula by design -------------------------------------------------------------


def runs_of(replies, calls, readout='{"winner":"B","p_value":0.0163}'):
    """Three passing runs of one task, each with its reply, the same readout, and its tool
    calls as (tool, command) pairs."""
    results, files, tools = [], {}, {}
    for n, (reply, commands) in enumerate(zip(replies, calls), start=1):
        results.append(TestResult(
            task_id="t", description="", variant=Variant.WITH_SKILL, run=n,
            judge=JudgeType.DETERMINISTIC, passed=True, score=1.0, reason="ok",
            metrics=Metrics(tool_calls=len(commands), llm_calls=len(commands) + 1),
            output=reply))
        files[("t", n)] = {"readout.json": ProducedFile(JSON, readout)}
        tools[("t", n)] = tool_sequence(
            [(tool, json.dumps({"command": c})) for tool, c in commands], root=ROOT)
    return score_from_runs(results, runs_per_task=3, files=files, tools=tools)


STEADY_REPLY = "B wins: +1.6 points, p = 0.016, so the lift is unlikely to be luck."
STEADY_CALLS = [("terminal", "cat experiment.csv"), ("terminal", "python3 stats.py")]


def test_a_steady_skill_beats_a_baseline_that_gets_the_same_answer_another_way_each_time():
    # The same correct readout every run, with only the terminal: version 2 scored both 1.0.
    steady = runs_of([STEADY_REPLY] * 3, [STEADY_CALLS] * 3)
    erratic = runs_of(
        [STEADY_REPLY,
         "Version B converted better and the gap is statistically significant.",
         "Readout saved. Treatment outperforms control at the 5% level."],
        [STEADY_CALLS,
         [("terminal", "head -3 experiment.csv"),
          ("terminal", "awk -F, '{print $3}' experiment.csv")],
         [("terminal", "ls -la"), ("terminal", "Rscript prop_test.R"),
          ("terminal", "cat readout.json")]])
    assert steady.value == 1.0
    assert steady.value - erratic.value >= 0.1


def test_the_same_readout_every_run_is_not_enough_for_full_marks():
    # A floor check: identical files, but nothing else alike.
    unalike = runs_of(
        ["B wins.", "The test favours version B by a clear margin.", "Significant; ship B."],
        [[("terminal", "python3 a.py")], [("terminal", "Rscript b.R")],
         [("terminal", "awk -f c.awk data.csv")]])
    assert unalike.value <= 0.85
