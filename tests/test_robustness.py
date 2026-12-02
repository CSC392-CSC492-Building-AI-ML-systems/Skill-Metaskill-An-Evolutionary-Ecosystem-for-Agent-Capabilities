"""Robustness scoring (docs/evaluate-robustness.md): agreement of outcomes, scores,
outputs and methods across repeated with-skill runs. Recorded results only; no agent."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from metaskill.evaluate import robustness
from metaskill.evaluate.models import (
    Dimension, EvaluationConfig, JudgeType, Metrics, Skill, Status, TestResult, Variant)
from metaskill.evaluate.robustness import (
    score, score_from_runner, score_from_runs, score_runs, task_consistency)
from metaskill.evaluate.runner import RunnerResult
from metaskill.evaluate.trace import DELETED, DIGEST, JSON, TEXT, ProducedFile, tool_sequence

CODE = "def total(xs):\n    return sum(xs)\n"
OTHER_CODE = "import functools\n\ntotal = lambda xs: functools.reduce(int.__add__, xs, 0)\n"


def run(n, passed=True, *, task="a", score=None, output=CODE, reason="ok", tools=2,
        calls=3, variant=Variant.WITH_SKILL):
    return TestResult(
        task_id=task, description="d", variant=variant, run=n,
        judge=JudgeType.DETERMINISTIC, passed=passed,
        score=(1.0 if passed else 0.0) if score is None else score, reason=reason,
        metrics=Metrics(tool_calls=tools, llm_calls=calls),
        output=f"{output} (full log: s/logs/{task}-{variant}-r{n}.txt)")


def value(*runs, **kwargs):
    return score_from_runs(list(runs), **kwargs).value


def text(content):
    return ProducedFile(TEXT, content)


def as_json(content):
    return ProducedFile(JSON, content)


def file_term(files, runs=None):
    """The files' half of the output term. The runs' replies are identical (run()'s
    default), so output is (files + 1) / 2."""
    return 2 * task_consistency(runs or [run(1), run(2)], files).output - 1


READOUT = {"readout.json": as_json('{"lift":0.0163,"significant":true}')}
CALLS = ["terminal", "write_file"]  # tool names in order (trace.tool_sequence)


# --- The scoring.md examples ------------------------------------------------------


def test_identical_passing_runs_are_fully_robust():
    result = score_from_runs([run(1), run(2), run(3)])
    assert result.status is Status.OK and result.dimension is Dimension.ROBUSTNESS
    assert result.value == 1.0


def test_identical_failures_are_fully_robust_but_not_correct():
    bug = dict(passed=False, output="total = 0", reason="output differs")
    assert value(run(1, **bug), run(2, **bug), run(3, **bug)) == 1.0


def test_one_pass_in_three_is_not_robust():
    mixed = [run(1), run(2, passed=False, output="error", reason="crashed"),
             run(3, passed=False, output="error", reason="crashed")]
    task = task_consistency(mixed)
    assert task.outcome == pytest.approx(1 / 3)  # only the two failures agree
    assert task.score == pytest.approx(1 / 3)
    # Output and method agree only between the two failures, so the doc's 0.333 holds.
    assert value(*mixed) == pytest.approx(1 / 3)


# --- Criterion 1: output variance -------------------------------------------------


def test_output_line_differences_lower_robustness():
    same = value(run(1), run(2), run(3))
    varied = value(run(1), run(2, output=OTHER_CODE), run(3))
    assert varied < same
    assert task_consistency([run(1), run(2, output=OTHER_CODE)]).output < 0.5


def test_whitespace_and_the_log_path_are_not_output_variance():
    reindented = "def total(xs):\n\n        return sum(xs)   \n"
    assert value(run(1), run(2, output=reindented)) == 1.0  # log paths differ by run too


# --- Criterion 2: passing consistently --------------------------------------------


def test_consistent_passing_beats_alternating():
    assert value(run(1), run(2), run(3)) > value(run(1), run(2, passed=False), run(3))


def test_partial_credit_spread_lowers_the_score_term():
    task = task_consistency([run(1, score=1.0), run(2, score=0.9), run(3, score=0.8)])
    assert task.outcome == 1.0 and task.score == pytest.approx(1 - (0.1 + 0.2 + 0.1) / 3)


# --- Criterion 3: passing, but by very different methods ---------------------------


def test_passing_by_different_methods_is_less_robust():
    steady = [run(1), run(2), run(3)]
    erratic = [run(1, tools=1, calls=1), run(2, tools=12, calls=9, output=OTHER_CODE),
               run(3, tools=5, calls=4)]
    task = task_consistency(erratic)
    assert task.outcome == 1.0 and task.method < 0.5
    assert value(*erratic) < value(*steady)


def test_tool_calls_decide_the_method_when_given():
    runs = [run(1), run(2)]  # identical call counts
    alike = {("a", 1): CALLS, ("a", 2): list(CALLS)}
    apart = {("a", 1): CALLS, ("a", 2): ["terminal", *CALLS]}
    assert task_consistency(runs, tools=alike).method == 1.0
    different = task_consistency(runs, tools=apart)
    assert different.tool_pairs == 1 and different.method < 1.0
    assert "method 1.00 (from tool calls)" in score_from_runs(runs, tools=alike).detail


def test_the_same_programs_and_files_written_differently_are_the_same_method():
    # MET-74: comparing whole calls made almost no two runs alike (one rounded with
    # round(p, 6), the other round(p, 4)), so a call is its tool, the programs it runs and
    # the files it names, not how its command or script is written.
    runs = [run(1), run(2)]
    one = tool_sequence([
        ("terminal", json.dumps({"command": "cd /work && cat experiment.csv"})),
        ("terminal", json.dumps({"command": "python3 - <<EOF\nprint(round(p, 6))\nEOF"})),
        ("write_file", json.dumps({"path": "/work/readout.json", "content": "{}"}))], "/work")
    two = tool_sequence([
        ("terminal", json.dumps({"command": "cat ./experiment.csv"})),
        ("terminal", json.dumps({"command": "python3.12 -c 'print(round(p, 4))'"})),
        ("write_file", json.dumps({"path": "readout.json", "content": "{ }"}))], "/work")
    assert one == two == ["terminal", "run:cat", "path:experiment.csv", "terminal",
                          "run:python", "write_file", "path:readout.json"]
    assert task_consistency(runs, tools={("a", 1): one, ("a", 2): two}).method == 1.0


def test_the_same_tool_used_another_way_is_a_different_method():
    # Version 2 compared names only, so these were the same method: every step used the
    # terminal. The programs and files tell them apart, in part.
    python = tool_sequence([
        ("terminal", json.dumps({"command": "cat experiment.csv"})),
        ("terminal", json.dumps({"command": "python3 stats.py > readout.json"}))])
    awk = tool_sequence([
        ("terminal", json.dumps({"command": "head -5 experiment.csv"})),
        ("terminal", json.dumps({"command": "awk -F, '{print $2}' experiment.csv | sort"}))])
    method = task_consistency([run(1), run(2)], tools={("a", 1): python, ("a", 2): awk}).method
    assert 0.3 < method < 0.75


def test_different_tools_or_another_order_are_a_different_method():
    runs = [run(1), run(2)]
    for other in (["execute_code", "write_file"], ["write_file", "terminal"], ["terminal"], []):
        tools = {("a", 1): CALLS, ("a", 2): other}
        assert task_consistency(runs, tools=tools).method < 1.0


def test_a_run_without_recorded_tool_calls_is_compared_on_call_counts():
    runs = [run(1, tools=2), run(2, tools=9)]
    only_one = {("a", 1): CALLS}  # run 2's agent gave no tool calls
    task = task_consistency(runs, tools=only_one)
    assert task.tool_pairs == 0 and task.method < 1.0  # the counts differ
    assert "from call counts" in score_from_runs(runs, tools=only_one).detail
    mixed = [run(1), run(2), run(3)]
    detail = score_from_runs(mixed, tools={("a", 1): CALLS, ("a", 2): CALLS}).detail
    assert "tool calls where recorded, otherwise call counts" in detail


# --- Output: the files the run produced --------------------------------------------


def test_identical_files_and_replies_agree_fully():
    runs = [run(1), run(2)]
    files = {("a", 1): READOUT, ("a", 2): dict(READOUT)}
    task = task_consistency(runs, files)
    assert task.output == 1.0 and task.file_pairs == 1
    assert value(*runs, files=files, tools={("a", 1): CALLS, ("a", 2): CALLS}) == 1.0
    assert ("output 1.00 (from produced files and replies)"
            in score_from_runs(runs, files=files).detail)


def test_identical_files_with_reworded_replies_still_count_the_reply():
    # MET-74, version 3: the readout is what the checks grade, so two passing runs agree on
    # it almost by definition. The reply is half the term; rewording costs only the words
    # that changed, as a word diff.
    reply = "The variant lifted conversion by 1.63 points and the result is significant"
    close = "The variant lifted conversion by 1.63 points and the result is clearly significant"
    other = "Readout written. Treatment beats control (p < 0.05)."
    files = {("a", 1): READOUT, ("a", 2): dict(READOUT)}
    near = task_consistency([run(1, output=reply), run(2, output=close)], files).output
    far = task_consistency([run(1, output=reply), run(2, output=other)], files).output
    assert 0.95 < near < 1.0
    assert 0.5 <= far < 0.6  # the files agree; the replies share almost no words


def test_different_file_contents_lower_the_output_key_by_key():
    runs = [run(1), run(2)]
    other = {"readout.json": as_json('{"lift":0.0263,"significant":true}')}
    # One of the two keys differs: half the readout agrees.
    assert file_term({("a", 1): READOUT, ("a", 2): other}, runs) == 0.5
    both = {"readout.json": as_json('{"lift":0.0263,"significant":false}')}
    assert file_term({("a", 1): READOUT, ("a", 2): both}, runs) == 0.0


def files_with(mine, theirs):
    return {("a", 1): {"readout.json": as_json(json.dumps({"p": mine}))},
            ("a", 2): {"readout.json": as_json(json.dumps({"p": theirs}))}}


@pytest.mark.parametrize("mine, theirs", [
    (0.0163, 0.016341), (0.032, 0.0323), (0.032, 0.032349), (0.293, 0.29296), (-1.0, -1),
    (100, 100.004),
    (0.0323, 0.03235),  # both from 0.032349; 0.03235 rounded again would be 0.0324
    (0.5, 0.51), (8.0, 8.03),
    # The tolerance scales with the number: large values rounded differently agree.
    (12500.5, 12500.6), (99.1, 99.2), (1000000, 1000000.4)])
def test_the_same_number_rounded_differently_agrees(mine, theirs):
    # MET-74: one run wrote 0.0163, the next 0.016341, for the same p-value.
    assert task_consistency([run(1), run(2)], files_with(mine, theirs)).output == 1.0


@pytest.mark.parametrize("mine, theirs", [
    (1, 1.4),  # equal at the lower precision, but 28% apart: the tolerance caps it
    (0.0163, 0.0263), (0.0323, 0.0325),
    (0.5, 0.52),  # one unit at the lower precision, but 3.8% apart
    # One unit of a one-digit value is a doubling, however small the value.
    (0.001, 0.002), (1e-05, 2e-05), (0.0, 0.004),
    (100, 101),  # two integers are counts: equal or not
    (True, 1), ("1", 1), (None, 0)])
def test_numbers_further_apart_or_of_another_type_do_not_agree(mine, theirs):
    assert file_term(files_with(mine, theirs)) == 0.0
    assert robustness.NUMBER_TOLERANCE == Decimal("0.025")


def test_nested_json_and_keys_only_one_run_wrote():
    a = {"winner": "B", "by_category": {"x": 1.0, "y": 2.0}, "rows": [1, 2]}
    b = {"winner": "B", "by_category": {"x": 1.0, "y": 2.5}, "rows": [1, 2, 3], "extra": 1}
    files = {("a", 1): {"r.json": as_json(json.dumps(a))},
             ("a", 2): {"r.json": as_json(json.dumps(b))}}
    # winner 1, by_category 1/2, rows 2/3, extra 0: the mean over the 4 keys either wrote.
    assert file_term(files) == pytest.approx((1 + 0.5 + 2 / 3 + 0) / 4)


def test_code_that_changes_still_counts_line_by_line():
    runs = [run(1), run(2)]
    v1 = "import json\nrows = json.load(open('in.json'))\nprint(sum(rows))"
    v2 = "import json\nrows = json.load(open('in.json'))\nprint(max(rows))"
    files = {("a", 1): {"analyse.py": text(v1)}, ("a", 2): {"analyse.py": text(v2)}}
    output = task_consistency(runs, files).output
    assert 0.5 < output < 1.0  # two of three lines alike: partly the same work


def test_a_file_only_one_run_made_counts_against_the_mean_over_paths():
    runs = [run(1), run(2)]
    extra = {**READOUT, "scratch.py": text("print(1)")}
    assert file_term({("a", 1): READOUT, ("a", 2): extra}, runs) == 0.5
    # Kinds that cannot be diffed agree only when equal.
    deleted = {"input.csv": ProducedFile(DELETED, "")}
    binary = {"chart.png": ProducedFile(DIGEST, "ab12")}
    assert task_consistency(runs, {("a", 1): deleted, ("a", 2): dict(deleted)}).output == 1.0
    assert file_term(
        {("a", 1): binary, ("a", 2): {"chart.png": ProducedFile(DIGEST, "cd34")}}, runs) == 0.0


def test_no_files_in_either_run_falls_back_to_the_replies_word_by_word():
    one = "The variant lifted conversion by 1.63 points and the result is significant"
    reworded = "The variant lifted conversion by 1.63 points and the result is clearly significant"
    runs = [run(1, output=one), run(2, output=reworded)]
    task = task_consistency(runs, {("a", 1): {}, ("a", 2): {}})
    # One word added to a one-line reply: a line diff would give 0, a word diff nearly 1.
    assert task.file_pairs == 0 and task.output > 0.9
    assert "from replies" in score_from_runs(runs).detail


def test_files_in_one_run_only_are_compared_as_files_too():
    runs = [run(1), run(2)]  # identical replies
    task = task_consistency(runs, {("a", 1): READOUT, ("a", 2): {}})
    assert task.file_pairs == 1 and task.output == 0.5  # files 0, replies 1


def test_a_run_whose_files_could_not_be_read_is_compared_on_its_replies():
    # The runner stores nothing for a folder it could not read: that is unknown, not "no
    # files", so the other run's files must not all count as disagreeing.
    runs = [run(1), run(2)]  # identical replies
    task = task_consistency(runs, {("a", 2): READOUT})
    assert task.file_pairs == 0 and task.output == 1.0
    assert "from replies" in score_from_runs(runs, files={("a", 2): READOUT}).detail


def test_unmeasured_tool_calls_are_left_out_of_the_method():
    runs = [run(1, tools=None, calls=3), run(2, tools=None, calls=3)]
    assert task_consistency(runs).method == 1.0


# --- Criterion 4: the same bug every time ------------------------------------------


def test_the_same_bug_each_run_is_more_robust_than_different_bugs():
    same_bug = [run(n, passed=False, output="total = 0", reason="totals wrong")
                for n in (1, 2, 3)]
    different = [run(1, passed=False, output="total = 0", reason="totals wrong"),
                 run(2, passed=False, output="KeyError: team", reason="agent failed: KeyError"),
                 run(3, passed=False, output="", reason="file missing")]
    assert task_consistency(same_bug).outcome == 1.0
    assert 0.5 <= task_consistency(different).outcome < 1.0
    assert value(*same_bug) > value(*different)


def test_any_shared_failure_still_agrees_more_than_pass_versus_fail():
    two_bugs = [run(1, passed=False, reason="x"), run(2, passed=False, reason="y")]
    split = [run(1), run(2, passed=False, reason="y")]
    assert task_consistency(two_bugs).outcome > task_consistency(split).outcome


# --- Aggregation and evidence ------------------------------------------------------


def test_tasks_are_averaged_and_the_weakest_is_named():
    steady = [run(n, task="steady") for n in (1, 2)]
    flaky = [run(1, task="flaky"), run(2, task="flaky", passed=False, output="x", reason="r")]
    result = score_from_runs(steady + flaky)
    expected = (task_consistency(steady).value + task_consistency(flaky).value) / 2
    assert result.value == pytest.approx(expected)
    assert "least consistent: flaky" in result.reason


def test_input_order_does_not_change_the_score():
    runs = [run(1), run(2, output=OTHER_CODE), run(3, passed=False, reason="r"),
            run(1, task="b"), run(2, task="b")]
    assert value(*runs) == value(*reversed(runs))


def test_baseline_is_context_not_score():
    withs = [run(1), run(2)]
    base = [run(1, variant=Variant.BASELINE), run(2, passed=False, variant=Variant.BASELINE)]
    result = score_from_runs(withs + base)
    assert result.value == 1.0
    assert "baseline outcome agreement 0.00" in result.detail


def test_one_run_per_task_is_skipped():
    result = score_from_runs([run(1), run(1, task="b")])
    assert result.value is None and result.status is Status.SKIPPED
    assert "at least two" in result.detail


def test_no_with_skill_runs_is_skipped():
    result = score_from_runs([run(1, variant=Variant.BASELINE)])
    assert result.value is None and result.status is Status.SKIPPED


@pytest.mark.parametrize("runs, kwargs", [
    ([run(1), run(2), run(1, task="b")], {}),                    # a run of b went missing
    ([run(1), run(2)], {"runs_per_task": 3}),                     # fewer than planned
    ([run(1), run(1), run(2)], {}),                               # duplicate identity
    ([run(1), run(3)], {"runs_per_task": 2}),                     # run 2 lost, 3 unplanned
])
def test_incomplete_or_inconsistent_evidence_is_an_error_not_a_score(runs, kwargs):
    result = score_from_runs(runs, **kwargs)
    assert result.value is None and result.status is Status.ERROR


def test_the_right_count_of_runs_with_a_gap_is_an_error():
    result = score_from_runs([run(1), run(3), run(1, task="b"), run(2, task="b")],
                             runs_per_task=2)
    assert result.value is None and result.status is Status.ERROR
    assert "task a has run(s) 1, 3, expected 1 to 2" in result.detail


def test_a_planned_task_with_no_runs_is_an_error_not_a_smaller_mean():
    runs = [run(1), run(2)]  # task "b" was planned but lost every run
    assert score_from_runs(runs, runs_per_task=2).status is Status.OK  # undetectable without
    result = score_from_runs(runs, runs_per_task=2, task_ids=["a", "b"])
    assert result.value is None and result.status is Status.ERROR
    assert "planned task(s) b" in result.detail


def test_runs_of_an_unplanned_task_are_an_error():
    result = score_from_runs([run(1), run(2), run(1, task="x"), run(2, task="x")],
                             task_ids=["a"])
    assert result.value is None and result.status is Status.ERROR
    assert "unplanned task(s): x" in result.detail


def test_planned_tasks_that_all_ran_score_as_usual():
    runs = [run(1), run(2), run(1, task="b"), run(2, task="b")]
    assert value(*runs, task_ids=["b", "a"], runs_per_task=2) == value(*runs)


def test_scoring_is_reproducible_over_identical_evidence():
    runs = [run(1), run(2, output=OTHER_CODE, tools=7), run(3, passed=False, reason="r")]
    assert score_from_runs(runs) == score_from_runs(list(runs))


def test_entry_point_without_runner_results_is_skipped(tmp_path):
    # Without a task file evaluate skips task dimensions itself; score() is the plain skip.
    skill = Skill(path=Path(tmp_path), name="s", body="# s\n")
    result = score(skill, EvaluationConfig())
    assert result.value is None and result.status is Status.SKIPPED
    assert "task runs" in result.detail and "no tasks were given" in result.detail


def test_entry_point_scores_a_runner_result_with_its_plan_files_and_tool_calls(tmp_path):
    skill = Skill(path=Path(tmp_path), name="s", body="# s\n")
    apart = {("a", 1): CALLS, ("a", 2): ["terminal"]}
    result = RunnerResult(tests=[run(1), run(2)], task_ids=["a"],
                          produced={("a", 1): READOUT, ("a", 2): READOUT},
                          tool_sequences=apart)
    scored = score_runs(skill, EvaluationConfig(runs_per_task=2), result)
    assert scored.status is Status.OK and scored.value < 1.0  # the tool calls differ
    assert "(from produced files and replies)" in scored.detail
    assert "(from tool calls)" in scored.detail
    assert score_from_runner(result, EvaluationConfig(runs_per_task=2)) == scored
    # The config's runs_per_task is enforced: three runs were planned, two were made.
    missing = score_from_runner(result, EvaluationConfig(runs_per_task=3))
    assert missing.status is Status.ERROR and "incomplete run matrix" in missing.detail


# --- Runs the runner could not make (score_runs, as evaluate calls it) -------------


def test_runs_the_runner_could_not_make_are_an_error_naming_the_first(tmp_path):
    skill = Skill(path=Path(tmp_path), name="s", body="# s\n")
    errors = ["a with_skill r2: JudgeError: docker went away"]
    lost = RunnerResult(tests=[run(1)], task_ids=["a"], errors=errors)
    scored = score_runs(skill, EvaluationConfig(runs_per_task=2), lost)
    assert scored.status is Status.ERROR and scored.value is None
    assert "incomplete run matrix" in scored.detail
    assert "1 run(s) the runner could not make" in scored.detail
    assert "docker went away" in scored.detail


def test_no_run_made_at_all_is_an_error_not_a_skip(tmp_path):
    skill = Skill(path=Path(tmp_path), name="s", body="# s\n")
    nothing = RunnerResult(tests=[], task_ids=["a"], errors=["a with_skill r1: setup failed"])
    scored = score_runs(skill, EvaluationConfig(runs_per_task=2), nothing)
    assert scored.status is Status.ERROR and "setup failed" in scored.detail


def test_lost_baseline_runs_leave_the_with_skill_score_standing(tmp_path):
    skill = Skill(path=Path(tmp_path), name="s", body="# s\n")
    runs = RunnerResult(tests=[run(1), run(2)], task_ids=["a"],
                        errors=["a baseline r1: setup failed"])
    scored = score_runs(skill, EvaluationConfig(runs_per_task=2), runs)
    assert scored.status is Status.OK and scored.value == 1.0
    assert "1 run(s) the runner could not make were left out (baseline only)" in scored.detail
    assert "setup failed" not in scored.detail  # the cause did not cost the score


def test_one_run_per_task_stays_skipped_when_only_a_baseline_run_was_lost(tmp_path):
    skill = Skill(path=Path(tmp_path), name="s", body="# s\n")
    runs = RunnerResult(tests=[run(1)], task_ids=["a"], errors=["a baseline r1: setup failed"])
    scored = score_runs(skill, EvaluationConfig(runs_per_task=1), runs)
    assert scored.status is Status.SKIPPED and "at least two needed" in scored.detail


def test_a_runner_error_in_the_detail_is_cleaned(tmp_path):
    # Runner errors can carry text the skill shaped: no control characters in the report.
    skill = Skill(path=Path(tmp_path), name="s", body="# s\n")
    lost = RunnerResult(tests=[], task_ids=["a"], errors=["a: bad\x1b[31m\nline"])
    detail = score_runs(skill, EvaluationConfig(runs_per_task=2), lost).detail
    assert "\x1b" not in detail and "\n" not in detail
