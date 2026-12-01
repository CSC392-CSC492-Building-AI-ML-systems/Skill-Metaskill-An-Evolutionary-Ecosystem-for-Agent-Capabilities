import functools
import json
import os
import shutil
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from metaskill.evaluate import runner
from metaskill.evaluate.judge import MAX_REASON_CHARS, Judge, JudgeError, TokenUsage
from metaskill.evaluate.models import (
    Check,
    CheckKind,
    EvaluationConfig,
    JudgeType,
    Skill,
    Status,
    Task,
    TestResult,
    Variant,
)
from metaskill.evaluate import efficiency, quality, robustness
from sandbox_helpers import FakeSandbox, FakeWorkspace
from metaskill.evaluate.runner import (
    AgentRun,
    agent_run_from_hermes_usage,
    report_dir,
    run_skill,
    run_tasks,
    timestamp,
)
from metaskill.evaluate.sandbox import RunFailed


class FakeAgent:
    """Stands in for a Hermes session. `act(prompt, skill, workdir)` returns an AgentRun
    (or raises); every call is recorded with the files the agent found in its folder."""

    def __init__(self, act=None):
        self.act = act or (lambda prompt, skill, workdir: AgentRun(output="done"))
        self.calls = []

    def run(self, prompt, skill, workspace):
        workdir = workspace.path
        self.calls.append(SimpleNamespace(
            skill=skill.name if skill else None, workdir=workdir, root=workspace.root,
            files=sorted(p.name for p in workdir.iterdir())))
        return self.act(prompt, skill, workdir)


class FakeLlm:
    def __init__(self, *replies):
        self.replies = list(replies)

    def complete_structured(self, **kwargs):
        reply = self.replies.pop(0)
        # Like Hermes: parsed only when JSON output is asked for; the judge asks for text.
        structured = bool(kwargs.get("json_mode") or kwargs.get("json_schema"))
        return SimpleNamespace(provider="fake", model="judge-model", text=json.dumps(reply),
                               parsed=reply if structured else None,
                               content_type="json" if structured else "text",
                               usage=SimpleNamespace(input_tokens=50, output_tokens=5))


@pytest.fixture(autouse=True)
def no_docker(monkeypatch):
    """Runs without a `sandbox` get a FakeSandbox, never Docker or this machine."""
    monkeypatch.setattr(runner, "DockerSandbox", FakeSandbox)


@pytest.fixture
def skill(tmp_path):
    path = tmp_path / "cleanup"
    path.mkdir()
    (path / "SKILL.md").write_text("# Cleanup\n", encoding="utf-8")
    return Skill(path=path, name="cleanup", body="# Cleanup\n")


@pytest.fixture
def run_dir(tmp_path):
    return tmp_path / "reports" / "2026-10-14-T15-30-02"


def config(runs=2, **kwargs):
    return EvaluationConfig(runs_per_task=runs, **kwargs)


def file_check(target="report.txt"):
    return Check(judge=JudgeType.DETERMINISTIC, kind=CheckKind.FILE_EXISTS, target=target)


def output_check(pattern):
    return Check(judge=JudgeType.DETERMINISTIC, kind=CheckKind.OUTPUT_MATCHES, expected=pattern)


def exit_check(command="python test.py"):
    return Check(judge=JudgeType.DETERMINISTIC, kind=CheckKind.EXIT_CODE, target=command)


def task(task_id="write-report", checks=None, fixtures=()):
    return Task(task_id=task_id, description="Write a report", prompt="Write report.txt",
                checks=checks or [file_check()], fixtures=list(fixtures))


def writes_report_with_skill(prompt, skill, workdir):
    if skill is not None:
        (workdir / "report.txt").write_text("ok", encoding="utf-8")
    output = "wrote the report to report.txt" if skill else "could not"
    return AgentRun(output=output, input_tokens=70, output_tokens=40, reasoning_tokens=5,
                    cache_read_tokens=10, llm_calls=2, tool_calls=3)


# --- Running ----------------------------------------------------------------


def test_every_task_runs_n_times_per_variant(skill, run_dir):
    agent = FakeAgent()
    result = run_tasks(skill, [task("a"), task("b")], agent, config=config(runs=3),
                       run_dir=run_dir)
    assert [(t.task_id, t.variant, t.run) for t in result.tests] == [
        (task_id, variant, n)
        for task_id in ("a", "b")
        for variant in (Variant.WITH_SKILL, Variant.BASELINE)
        for n in (1, 2, 3)
    ]
    # Sessions may start in any order when they run in parallel; the results above may not.
    assert sorted(c.skill or "" for c in agent.calls) == [""] * 6 + ["cleanup"] * 6


def test_runs_are_judged_and_measured(skill, run_dir):
    result = run_tasks(skill, [task()], FakeAgent(writes_report_with_skill),
                       config=config(runs=1), run_dir=run_dir)
    with_skill, baseline = result.tests
    assert (with_skill.passed, with_skill.score) == (True, 1.0)
    assert (baseline.passed, baseline.score) == (False, 0.0)
    assert with_skill.judge is JudgeType.DETERMINISTIC
    # total = reproducible_input 80 + output 40 + reasoning 5
    # total = reproducible_input 80 + output 40 (reasoning is already inside output)
    assert (with_skill.metrics.total_tokens, with_skill.metrics.tool_calls) == (120, 3)
    assert with_skill.metrics.reproducible_input == 80  # input 70 + cache_read 10
    assert with_skill.metrics.reasoning_tokens == 5
    assert with_skill.metrics.llm_calls == 2
    assert with_skill.metrics.seconds >= 0
    # Metrics round-trips through the report JSON unchanged.
    assert TestResult.from_dict(with_skill.to_dict()).metrics == with_skill.metrics
    assert result.errors == [] and result.judge_model == ""


def test_hermes_usage_file_maps_to_agent_run_excluding_auxiliary():
    # The real usage file captured from `hermes -z --usage-file`. The mapper must read the
    # top-level counts (the agent's own turns), not the `auxiliary` title-generation call.
    usage = json.loads((Path(__file__).parent / "fixtures" / "hermes_usage.json").read_text())
    run = agent_run_from_hermes_usage("ok", usage)
    assert run.input_tokens == 12699
    assert run.output_tokens == 5
    assert run.reasoning_tokens == 0
    assert (run.cache_read_tokens, run.cache_write_tokens) == (0, 0)
    assert run.llm_calls == 1  # api_calls, not total_including_auxiliary.api_calls (2)
    assert run.tool_calls is None  # not reported in the usage file -> unmeasured


def cheaper_with_skill(prompt, skill, workdir):
    """With the skill the task passes and costs less; the baseline costs more and fails."""
    if skill is not None:
        (workdir / "report.txt").write_text("ok", encoding="utf-8")
        return AgentRun(output="wrote report.txt", input_tokens=50, output_tokens=10,
                        llm_calls=1, tool_calls=1)
    return AgentRun(output="could not", input_tokens=120, output_tokens=30,
                    llm_calls=3, tool_calls=2)


def test_runner_results_feed_the_efficiency_scorer(skill, run_dir):
    # End to end: the runner's TestResults go straight into efficiency.score_from_runs.
    result = run_tasks(skill, [task()], FakeAgent(cheaper_with_skill),
                       config=config(runs=1), run_dir=run_dir)
    with_skill = [t for t in result.tests if t.variant is Variant.WITH_SKILL]
    baseline = [t for t in result.tests if t.variant is Variant.BASELINE]
    assert all(t.passed for t in with_skill) and not any(t.passed for t in baseline)

    dimension = efficiency.score_from_runs(with_skill, baseline)
    assert dimension.status is Status.OK
    assert dimension.value > 0.5  # the skill made the task cheaper than no skill


def with_transcript(prompt, skill, workdir):
    run = writes_report_with_skill(prompt, skill, workdir)
    run.transcript = "read SKILL.md\nwrite report.txt" if skill else "gave up"
    run.tool_sequence = ([("read_file", '{"path": "/tmp/skill/SKILL.md"}'),
                          ("write_file", '{"path": "/work/report.txt", "content": "ok"}')]
                         if skill else [("terminal", '{"command": "ls"}')])
    return run


def test_runner_keeps_planned_tasks_and_with_skill_files_and_tool_calls(skill, run_dir):
    from metaskill.evaluate.trace import TEXT, ProducedFile

    result = run_tasks(skill, [task("a"), task("b")], FakeAgent(with_transcript),
                       config=config(runs=2), run_dir=run_dir)
    assert result.task_ids == ["a", "b"]
    # Only with_skill runs, keyed by (task_id, run); the baseline's stay in its logs.
    keys = {(t, n) for t in ("a", "b") for n in (1, 2)}
    assert set(result.produced) == set(result.tool_sequences) == keys
    assert all(files == {"report.txt": ProducedFile(TEXT, "ok")}
               for files in result.produced.values())
    # Each call's name and the files it names, relative to the run's folder (/work); not
    # what it wrote, so nothing a call carried is kept.
    assert all(calls == ["read_file", "path:/tmp/skill/SKILL.md", "write_file", "path:report.txt"]
               for calls in result.tool_sequences.values())


def test_robustness_weighs_the_work_more_than_the_wording(skill, run_dir):
    """MET-74: identical readouts worded differently are nearly consistent; differing
    readouts worded the same are less so, so wording does not hide real inconsistency. The
    reply still counts (robustness_version 3): the readout is what the checks grade, so on
    its own any two passing runs would agree on it."""
    counter = iter(range(1000))

    def identical(prompt, skill, workdir):
        (workdir / "readout.json").write_text('{"lift": 0.0163}', encoding="utf-8")
        return AgentRun(output="The readout is written.", tool_calls=2,
                        tool_sequence=[("write_file", '{"path": "readout.json"}')])

    def same_work(prompt, skill, workdir):
        n = next(counter)
        (workdir / "readout.json").write_text('{"lift": 0.0163}', encoding="utf-8")
        return AgentRun(output=f"Reply number {n}, phrased in its own way {n * 7}.",
                        tool_calls=2, tool_sequence=[("write_file", '{"path": "readout.json"}')])

    def varying_work(prompt, skill, workdir):
        n = next(counter)
        # Values further apart than robustness.NUMBER_TOLERANCE: 0.0, 0.1, 0.2 ...
        (workdir / "readout.json").write_text(f'{{"lift": {n / 10}}}', encoding="utf-8")
        return AgentRun(output="The readout is written.", tool_calls=2,
                        tool_sequence=[("write_file", '{"path": "readout.json"}')])

    scores = {}
    for name, act in (("identical", identical), ("same", same_work),
                      ("varying", varying_work)):
        result = run_tasks(skill, [task("a", checks=[file_check("readout.json")])],
                           FakeAgent(act), config=config(runs=3), run_dir=run_dir / name)
        scores[name] = robustness.score_from_runner(result, config(runs=3)).value
    assert scores["identical"] == 1.0
    assert scores["varying"] < scores["same"] < 1.0
    assert scores["varying"] <= 0.875  # output 1/2: every pair's readout differs


def test_produced_files_are_a_diff_against_the_fixtures_and_stay_out_of_the_report(
        skill, run_dir, tmp_path):
    from metaskill.evaluate.trace import DELETED, JSON, TEXT, ProducedFile

    data = tmp_path / "data"
    data.mkdir()
    (data / "input.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (data / "notes.txt").write_text("keep\n", encoding="utf-8")
    (data / "old.txt").write_text("remove me\n", encoding="utf-8")
    secret = "a secret value the run wrote"

    def act(prompt, skill, workdir):
        if skill is not None:
            (workdir / "readout.json").write_text('{"b": 2,\n "a": 1}', encoding="utf-8")
            (workdir / "notes.txt").write_text(f"keep\n  {secret}  \n", encoding="utf-8")
            (workdir / "old.txt").unlink()
            (workdir / "__pycache__").mkdir()
            (workdir / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\0volatile")
        return AgentRun(output="done", tool_sequence=[("write_file", f'{{"c": "{secret}"}}')])

    fixtures = [data / "input.csv", data / "notes.txt", data / "old.txt"]
    result = run_tasks(skill, [task("a", checks=[output_check("done")], fixtures=fixtures)],
                       FakeAgent(act), config=config(runs=1), run_dir=run_dir)
    assert result.produced == {("a", 1): {
        "notes.txt": ProducedFile(TEXT, f"keep\n{secret}"),   # changed: stripped lines
        "old.txt": ProducedFile(DELETED, ""),                 # a fixture it removed
        "readout.json": ProducedFile(JSON, '{"a":1,"b":2}'),   # sorted, compact
    }}  # input.csv is unchanged; the cache is not the run's work
    # In memory only: neither the files nor the tool calls reach the report or the logs.
    record = json.dumps([t.to_dict() for t in result.tests])
    assert secret not in record
    assert not any(secret in p.read_text(encoding="utf-8") for p in run_dir.rglob("*.txt"))


def test_a_baseline_run_and_a_failed_agent_record_nothing_for_robustness(skill, run_dir):
    def act(prompt, skill, workdir):
        raise RuntimeError("the session crashed")

    result = run_tasks(skill, [task("a")], FakeAgent(act), config=config(runs=1),
                       run_dir=run_dir)
    assert [t.passed for t in result.tests] == [False, False]
    assert result.produced == {} and result.tool_sequences == {}


def test_files_that_cannot_be_read_leave_the_verdict_alone(skill, run_dir, monkeypatch):
    def broken(workdir, fixtures):
        raise PermissionError("unreadable")

    monkeypatch.setattr(runner, "produced_files", broken)
    result = run_tasks(skill, [task("a")], FakeAgent(writes_report_with_skill),
                       config=config(runs=1), run_dir=run_dir)
    assert [t.passed for t in result.tests] == [True, False]  # with the skill, then without
    assert result.produced == {}  # robustness compares the replies instead


def test_runner_results_feed_the_robustness_scorer(skill, run_dir):
    # End to end: a RunnerResult goes straight into robustness.score_from_runner.
    result = run_tasks(skill, [task("a"), task("b")], FakeAgent(with_transcript),
                       config=config(runs=3), run_dir=run_dir)
    dimension = robustness.score_from_runner(result, config(runs=3))
    assert dimension.status is Status.OK and dimension.value == 1.0
    assert "(from produced files and replies)" in dimension.detail
    assert "(from tool calls)" in dimension.detail
    assert "baseline outcome agreement 1.00" in dimension.detail  # context only
    # Evaluate's entry point (score_runs) scores the same runner result.
    assert robustness.score_runs(skill, config(runs=3), result) == dimension


def test_a_task_that_lost_every_run_is_a_robustness_error(skill, run_dir):
    # No judge for the LLM task, so none of its runs is made (they are runner errors).
    result = run_tasks(skill, [task("judged", checks=[LLM_CHECK]), task("other")],
                       FakeAgent(writes_report_with_skill), config=config(runs=2),
                       run_dir=run_dir)
    assert {t.task_id for t in result.tests} == {"other"}
    dimension = robustness.score_from_runner(result, config(runs=2))
    assert dimension.status is Status.ERROR and dimension.value is None
    assert "judged" in dimension.detail


def test_one_lost_run_is_a_robustness_error(skill, run_dir):
    with_skill, lock = [], threading.Lock()

    def fails_once(prompt, skill, workdir):
        # The second with_skill session to start, whatever order parallel runs start in.
        if skill is not None:
            with lock:
                with_skill.append(skill)
                second = len(with_skill) == 2
            if second:
                raise JudgeError("docker went away")
        return writes_report_with_skill(prompt, skill, workdir)

    result = run_tasks(skill, [task()], FakeAgent(fails_once), config=config(runs=3),
                       run_dir=run_dir)
    assert len(result.errors) == 1
    dimension = robustness.score_from_runner(result, config(runs=3))
    assert dimension.status is Status.ERROR and "incomplete run matrix" in dimension.detail


def test_each_run_gets_a_fresh_workspace_with_the_fixtures(skill, run_dir, tmp_path):
    (tmp_path / "data.csv").write_text("a,b\n", encoding="utf-8")
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "x.txt").write_text("x", encoding="utf-8")
    fixtures = [tmp_path / "data.csv", tmp_path / "inputs"]
    agent, sandbox = FakeAgent(writes_report_with_skill), FakeSandbox()
    run_tasks(skill, [task(fixtures=fixtures)], agent, config=config(runs=2), run_dir=run_dir,
              sandbox=sandbox)

    assert all(c.files == ["data.csv", "inputs"] for c in agent.calls)  # no report.txt left over
    assert all(c.root == "/work" for c in agent.calls)
    assert len({c.workdir for c in agent.calls}) == 4
    assert sandbox.asked == 1 and len(sandbox.opened) == 4
    assert all(w.closed for w in sandbox.opened)


def test_checks_are_combined(skill, run_dir):
    checks = [file_check(), output_check("wrote"), output_check("never")]
    result = run_tasks(skill, [task(checks=checks)], FakeAgent(writes_report_with_skill),
                       config=config(runs=1), run_dir=run_dir)
    with_skill = result.tests[0]
    assert not with_skill.passed and with_skill.score == pytest.approx(2 / 3)
    assert "report.txt exists" in with_skill.reason and "does not match /never/" in with_skill.reason


def test_agent_failure_is_a_failed_run(skill, run_dir):
    def crash(prompt, skill, workdir):
        raise RuntimeError("session died")

    sandbox = FakeSandbox()
    result = run_tasks(skill, [task()], FakeAgent(crash), config=config(runs=1),
                       run_dir=run_dir, sandbox=sandbox)
    assert all(not t.passed and t.score == 0.0 for t in result.tests)
    assert result.tests[0].reason == "agent failed: RuntimeError: session died"
    assert all(w.closed for w in sandbox.opened)


def test_an_agent_failure_is_cleaned_before_it_is_stored(skill, run_dir):
    def crash(prompt, skill, workdir):
        raise RuntimeError("bad\x1b[31m\nnext​ " + "x" * 2000)

    result = run_tasks(skill, [task()], FakeAgent(crash), config=config(runs=1),
                       run_dir=run_dir)
    reason = result.tests[0].reason
    assert reason.startswith("agent failed: RuntimeError: bad [31m next x")
    assert len(reason) == MAX_REASON_CHARS


def test_an_error_is_cleaned_before_it_is_listed(skill, run_dir):
    def docker_failed(prompt, skill, workdir):
        raise JudgeError("docker said\x1b[2J\nbad")

    result = run_tasks(skill, [task()], FakeAgent(docker_failed), config=config(runs=1),
                       run_dir=run_dir)
    assert result.errors[0] == "write-report with_skill r1: JudgeError: docker said [2J bad"


# --- Logs and output --------------------------------------------------------


def test_full_log_is_written_and_output_points_to_it(skill, run_dir):
    def chatty(prompt, skill, workdir):
        return AgentRun(output="x" * 50, transcript="tool: ls")

    result = run_tasks(skill, [task()], FakeAgent(chatty),
                       config=config(runs=1, output_max_chars=10), run_dir=run_dir)
    log = "skill-01/logs/write-report-with_skill-r1.txt"
    assert result.tests[0].output == f"{'x' * 10}... (full log: {log})"
    text = (run_dir / log).read_text(encoding="utf-8")
    assert "x" * 50 in text and "tool: ls" in text and "Write report.txt" in text
    assert (run_dir / "skill-01/logs/write-report-baseline-r1.txt").exists()


def test_output_that_cannot_be_encoded_does_not_stop_the_runs(skill, run_dir):
    def cut_emoji(prompt, skill, workdir):
        return AgentRun(output="half \ud83d an emoji", transcript="\ud83d")

    result = run_tasks(skill, [task(checks=[output_check("half")])], FakeAgent(cut_emoji),
                       config=config(runs=1), run_dir=run_dir)
    assert [t.passed for t in result.tests] == [True, True] and result.errors == []
    log = run_dir / "skill-01/logs/write-report-with_skill-r1.txt"
    assert r"half \ud83d an emoji" in log.read_text(encoding="utf-8")


def test_timestamp_and_report_dir():
    now = datetime(2026, 10, 14, 15, 30, 2)
    assert timestamp(now) == "2026-10-14-T15-30-02"
    assert report_dir(EvaluationConfig(), now) == Path("evaluation-reports/2026-10-14-T15-30-02")


# --- Judges -----------------------------------------------------------------


LLM_CHECK = Check(judge=JudgeType.LLM, checklist=["says it wrote the report"])


def test_llm_checks_without_a_judge_are_errors_and_not_run(skill, run_dir):
    agent = FakeAgent()
    result = run_tasks(skill, [task(checks=[LLM_CHECK]), task("other")], agent,
                       config=config(runs=1), run_dir=run_dir)
    assert [t.task_id for t in result.tests] == ["other", "other"]
    assert len(result.errors) == 2 and "JudgeUnavailable" in result.errors[0]
    assert len(agent.calls) == 2  # only the deterministic task ran


def test_llm_judge_is_built_once_and_reports_its_model(skill, run_dir):
    # The judge needs a quote of at least 3 words or 15 characters (judge.MIN_QUOTE_WORDS).
    quote = "wrote the report to report.txt"
    reply = {"items": [{"item": 1, "met": True, "reason": "", "quote": quote}]}
    ctx = SimpleNamespace(llm=FakeLlm(reply, reply))
    result = run_tasks(skill, [task(checks=[LLM_CHECK])], FakeAgent(writes_report_with_skill),
                       config=config(runs=1, judge_retries=0), run_dir=run_dir, ctx=ctx)
    with_skill, baseline = result.tests
    assert with_skill.passed and with_skill.judge is JudgeType.LLM
    assert with_skill.evidence == quote
    assert not baseline.passed  # the quote is not in the baseline's output
    assert result.judge_model == "fake/judge-model"
    assert result.judge_usage == TokenUsage(100, 10, 2)


def test_a_broken_check_is_an_error_not_a_failed_run(skill, run_dir):
    sandbox = FakeSandbox()
    result = run_tasks(skill, [task(checks=[output_check("(")])], FakeAgent(),
                       config=config(runs=1), run_dir=run_dir, sandbox=sandbox)
    assert result.tests == []
    assert result.errors[0].startswith("write-report with_skill r1: JudgeError")
    assert all(w.closed for w in sandbox.opened)


def test_a_run_that_cannot_copy_its_fixtures_is_an_error_and_the_rest_still_run(
        skill, run_dir, tmp_path):
    (tmp_path / "gone.txt").write_text("x", encoding="utf-8")
    broken = task("broken", fixtures=[tmp_path / "gone.txt"])
    (tmp_path / "gone.txt").unlink()  # removed after the task file was loaded
    result = run_tasks(skill, [broken, task("fine")], FakeAgent(), config=config(runs=1),
                       run_dir=run_dir)
    assert [t.task_id for t in result.tests] == ["fine", "fine"]
    assert result.errors[0].startswith("broken with_skill r1: FileNotFoundError")


@pytest.mark.parametrize("name", [
    "../escape", "/abs", "C:\\abs", "", ".hidden", "NUL", "ranked-evaluation.json", "foo.", 123])
def test_the_skills_name_is_never_the_log_folder(skill, run_dir, name):
    skill.name = name
    result = run_tasks(skill, [task()], FakeAgent(), config=config(runs=1), run_dir=run_dir)
    assert len(result.tests) == 2 and result.errors == []
    assert [p.name for p in run_dir.iterdir()] == ["skill-01"]


def test_calls_without_a_log_folder_never_share_one(skill, run_dir):
    (run_dir / "skill-02").mkdir(parents=True)  # taken by something else
    first, second = (run_tasks(skill, [task()], FakeAgent(), config=config(runs=1),
                               run_dir=run_dir) for _ in range(2))
    assert "(full log: skill-01/logs/" in first.tests[0].output
    assert "(full log: skill-03/logs/" in second.tests[0].output


@pytest.mark.parametrize("folder", ["../escape", "/abs", "C:\\abs", "", ".hidden", "a/b", 123])
def test_a_log_folder_that_is_not_a_plain_name_is_refused(skill, run_dir, folder):
    with pytest.raises(ValueError, match="log folder"):
        run_tasks(skill, [task()], FakeAgent(), config=config(runs=1), run_dir=run_dir,
                  log_folder=folder)
    assert not run_dir.exists()


def test_exit_code_checks_run_in_the_runs_workspace(skill, run_dir):
    sandbox = FakeSandbox(code=lambda workdir: 0 if (workdir / "report.txt").exists() else 1)
    result = run_tasks(skill, [task(checks=[exit_check()])], FakeAgent(writes_report_with_skill),
                       config=config(runs=1), run_dir=run_dir, sandbox=sandbox)
    with_skill, baseline = result.tests
    assert with_skill.passed and not baseline.passed
    assert baseline.reason == "`python test.py` exited 1, expected 0: AssertionError"
    # Run in the workspace the agent ran in, after the agent, before it is closed. Runs can
    # overlap (max_parallel_runs), so the commands are compared as a set of what each saw.
    assert sorted(sandbox.commands) == [("python test.py", []), ("python test.py", ["report.txt"])]
    assert result.errors == []


def test_checks_read_the_folder_as_the_agent_left_it(skill, run_dir):
    def deletes_report(workdir):
        (workdir / "report.txt").unlink()
        return 0

    sandbox = FakeSandbox(code=deletes_report)
    result = run_tasks(skill, [task(checks=[exit_check("rm report.txt"), file_check()])],
                       FakeAgent(writes_report_with_skill), config=config(runs=1),
                       run_dir=run_dir, sandbox=sandbox)
    assert result.tests[0].passed  # copied out before the exit_code check ran


def test_without_a_sandbox_nothing_runs(skill, run_dir):
    agent = FakeAgent()
    sandbox = FakeSandbox(reason="Docker is not installed")
    result = run_tasks(skill, [task(checks=[exit_check()]), task("other")], agent,
                       config=config(runs=2), run_dir=run_dir, sandbox=sandbox)
    assert result.tests == [] and len(result.errors) == 8
    assert result.errors[0] == (
        "write-report with_skill r1: SandboxUnavailable: agent runs and exit_code checks "
        "run in a sandbox, which cannot run: Docker is not installed")
    assert agent.calls == [] and sandbox.opened == []
    assert sandbox.asked == 1


def test_default_sandbox_is_docker_and_never_the_host(skill, run_dir, monkeypatch):
    from metaskill.evaluate.sandbox import DockerSandbox

    built = []

    class NoDocker(DockerSandbox):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            built.append(self)

        def unavailable(self):
            return "Docker is not installed"

    monkeypatch.setattr(runner, "DockerSandbox", NoDocker)
    agent = FakeAgent()
    result = run_tasks(skill, [task(checks=[exit_check("touch ran")])], agent,
                       config=config(runs=1, sandbox_disk="32m"), run_dir=run_dir)
    assert len(built) == 1 and result.tests == [] and agent.calls == []
    assert built[0].disk == "32m"  # the run folder's size comes from the config
    assert "Docker is not installed" in result.errors[0]


@pytest.mark.parametrize("disk", ["16m,suid", "16", "0m", "", 16])
def test_sandbox_disk_must_be_a_plain_size(disk):
    # It goes into the tmpfs mount's options, so nothing but a size is accepted.
    with pytest.raises(ValueError, match="sandbox_disk"):
        EvaluationConfig(sandbox_disk=disk)


@pytest.mark.parametrize("disk", ["512m", "1g", "600000k"])
def test_sandbox_disk_must_be_under_the_memory_limit(disk):
    with pytest.raises(ValueError, match="under the sandbox's memory limit"):
        EvaluationConfig(sandbox_disk=disk)


def test_sandbox_disk_just_under_the_memory_limit_is_allowed():
    assert EvaluationConfig(sandbox_disk="511m").sandbox_disk == "511m"


def test_sandbox_disk_round_trips_and_changes_the_hash():
    custom = EvaluationConfig(sandbox_disk="64m")
    assert EvaluationConfig.from_dict(custom.to_dict()).sandbox_disk == "64m"
    assert EvaluationConfig.from_dict({}).sandbox_disk == "16m"
    assert custom.hash() != EvaluationConfig().hash()


def test_judges_can_be_injected(skill, run_dir):
    class AlwaysPass:
        judge_type = JudgeType.LLM

        def judge(self, task, check, run):
            from metaskill.evaluate.judge import Verdict
            return Verdict(passed=True, score=1.0, reason="fake", evidence=None)

    result = run_tasks(skill, [task(checks=[LLM_CHECK])], FakeAgent(), config=config(runs=1),
                       run_dir=run_dir, judges={JudgeType.LLM: AlwaysPass()})
    assert [t.passed for t in result.tests] == [True, True] and result.errors == []


# --- Loading tasks ------------------------------------------------------------


def test_run_skill_loads_the_task_file(skill, run_dir, tmp_path):
    tasks_file = tmp_path / "tasks.json"
    tasks_file.write_text(json.dumps([task().to_dict()]), encoding="utf-8")
    result = run_skill(skill, tasks_file, FakeAgent(writes_report_with_skill),
                       config=config(runs=1), run_dir=run_dir)
    assert [t.passed for t in result.tests] == [True, False]


# --- The skill's files ---------------------------------------------------------


def test_with_skill_runs_get_the_skill_in_skill_dir_and_baselines_none(skill, run_dir):
    (skill.path / "scripts").mkdir()
    (skill.path / "scripts" / "go.sh").write_bytes(b"exit 0\n")
    (skill.path / "notes.md").write_bytes(b"\x00binary")  # copied as bytes, not text
    skill.files = [Path("notes.md"), Path("scripts/go.sh")]
    sandbox = FakeSandbox()
    run_tasks(skill, [task()], FakeAgent(), config=config(runs=1), run_dir=run_dir,
              sandbox=sandbox)
    # Both runs start at once (max_parallel_runs), so either may open its workspace first.
    [with_skill] = [w for w in sandbox.opened if w.skill]
    [baseline] = [w for w in sandbox.opened if w is not with_skill]
    skill_md = (skill.path / "SKILL.md").read_bytes()
    assert with_skill.skill == {
        "/tmp/skill": {"SKILL.md": skill_md, "notes.md": b"\x00binary"},
        "/tmp/skill/scripts": {"go.sh": b"exit 0\n"},
    }
    assert baseline.skill == {}


def test_copied_is_the_one_rule_for_what_reaches_the_sandbox(skill, tmp_path):
    from metaskill.evaluate.runner import copied

    (skill.path / "scripts").mkdir()
    (skill.path / "scripts/go.sh").write_text("exit 0\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.env").write_text("KEY=x", encoding="utf-8")
    try:
        (skill.path / "linked-dir").symlink_to(outside, target_is_directory=True)
        os.link(outside / "secret.env", skill.path / "hard.md")
    except OSError:
        pytest.skip("cannot create links here")
    assert copied(skill, Path("scripts/go.sh"))
    assert not copied(skill, Path("linked-dir/secret.env"))  # not a link itself, but outside the skill
    assert not copied(skill, Path("hard.md"))
    assert not copied(skill, Path("missing.md"))


def test_the_agents_own_seconds_replace_the_runners_clock(skill, run_dir):
    # The runner's clock includes the agent's start-up; an agent that measures its session says so.
    agent = FakeAgent(lambda prompt, s, workdir: AgentRun(output="done", seconds=1.25))
    [with_skill, baseline] = run_tasks(skill, [task()], agent, config=config(runs=1),
                                       run_dir=run_dir, sandbox=FakeSandbox()).tests
    assert with_skill.metrics.seconds == baseline.metrics.seconds == 1.25


@pytest.mark.parametrize("seconds", [None, -1, True, "5"])
def test_an_unusable_agent_time_falls_back_to_the_runners_clock(skill, run_dir, seconds):
    agent = FakeAgent(lambda prompt, s, workdir: AgentRun(output="done", seconds=seconds))
    [with_skill, _] = run_tasks(skill, [task()], agent, config=config(runs=1),
                                run_dir=run_dir, sandbox=FakeSandbox()).tests
    assert 0 <= with_skill.metrics.seconds < 5


@pytest.mark.parametrize("make_link", [
    lambda secret, link: link.symlink_to(secret),
    lambda secret, link: os.link(secret, link),
], ids=["symlink", "hard link"])
def test_links_in_the_skill_are_not_copied(skill, run_dir, tmp_path, make_link):
    # Either could be a file outside the skill, e.g. ~/.hermes/.env.
    secret = tmp_path / "secret.env"
    secret.write_text("KEY=x", encoding="utf-8")
    try:
        make_link(secret, skill.path / "notes.md")
    except OSError:
        pytest.skip("cannot create this link here")
    skill.files = [Path("notes.md")]
    sandbox = FakeSandbox()
    run_tasks(skill, [task()], FakeAgent(), config=config(runs=1), run_dir=run_dir,
              sandbox=sandbox)
    [with_skill] = [w for w in sandbox.opened if w.skill]  # runs open in either order
    assert with_skill.skill == {
        "/tmp/skill": {"SKILL.md": (skill.path / "SKILL.md").read_bytes()}}
    # The log says what was left out, so a run that needed it is not a mystery.
    logs = run_dir / "skill-01" / "logs"
    assert "skill files left out (links): notes.md\n" in (
        logs / "write-report-with_skill-r1.txt").read_text(encoding="utf-8")
    assert "left out" not in (logs / "write-report-baseline-r1.txt").read_text(
        encoding="utf-8")


def test_a_hard_linked_skill_md_is_a_run_error(skill, run_dir, tmp_path):
    (skill.path / "SKILL.md").unlink()
    secret = tmp_path / "secret.env"
    secret.write_text("KEY=x", encoding="utf-8")
    try:
        os.link(secret, skill.path / "SKILL.md")
    except OSError:
        pytest.skip("cannot create hard links here")
    agent, sandbox = FakeAgent(), FakeSandbox()
    result = run_tasks(skill, [task()], agent, config=config(runs=1), run_dir=run_dir,
                       sandbox=sandbox)
    assert [t.variant for t in result.tests] == [Variant.BASELINE]
    assert "SKILL.md is a link or hard link" in result.errors[0]
    assert all(w.closed for w in sandbox.opened) and len(agent.calls) == 1


class RaisingJudge:
    """A judge that raises `error`, as one did on a link loop the run left behind."""

    def __init__(self, error):
        self.error = error

    def judge(self, task, check, run):
        raise self.error


def test_a_check_that_raises_on_what_the_run_left_fails_the_run(skill, run_dir):
    # Raised past the runner, it dropped the whole skill (safety included) from evaluate.
    result = run_tasks(skill, [task()], FakeAgent(writes_report_with_skill),
                       config=config(runs=1), run_dir=run_dir, sandbox=FakeSandbox(),
                       judges={JudgeType.DETERMINISTIC: RaisingJudge(RuntimeError("loop"))})
    assert result.errors == []
    assert [t.passed for t in result.tests] == [False, False]
    assert all("could not be judged (RuntimeError)" in t.reason for t in result.tests)


def test_a_judge_error_is_still_a_run_error(skill, run_dir):
    result = run_tasks(skill, [task()], FakeAgent(writes_report_with_skill),
                       config=config(runs=1), run_dir=run_dir, sandbox=FakeSandbox(),
                       judges={JudgeType.DETERMINISTIC: RaisingJudge(JudgeError("broken check"))})
    assert result.tests == [] and len(result.errors) == 2


def test_an_unexpected_failure_costs_that_run_only(skill, run_dir):
    # Anything else that escapes a run (here an agent result the runner cannot use) is an
    # error for that run; the other runs are still made and the call returns.
    calls = []

    def bad_once(prompt, skill, workdir):
        calls.append(skill)
        if len(calls) == 1:
            return AgentRun(output=None)  # not text: the runner's _truncate raises TypeError
        return writes_report_with_skill(prompt, skill, workdir)

    result = run_tasks(skill, [task()], FakeAgent(bad_once), config=config(runs=2),
                       run_dir=run_dir, sandbox=FakeSandbox())
    assert len(result.errors) == 1 and "TypeError" in result.errors[0]
    assert len(result.tests) == 3


class BrokenWorkspace(FakeWorkspace):
    """A workspace whose `export` or `run_command` raises `error`."""

    error, method = None, "export"

    def export(self, dest):
        if self.method == "export":
            raise self.error
        super().export(dest)

    def run_command(self, command, timeout, input=None):
        if self.method == "run_command":
            raise self.error
        return super().run_command(command, timeout, input)


class BrokenSandbox(FakeSandbox):
    def __init__(self, error, method="export"):
        super().__init__()
        self.error, self.method = error, method

    def open(self, fixtures):
        workspace = BrokenWorkspace(self)
        workspace.error, workspace.method = self.error, self.method
        self.opened.append(workspace)
        return workspace


@pytest.mark.parametrize("method", ["export", "run_command"])
def test_a_run_that_breaks_its_workspace_fails_rather_than_being_left_out(
        skill, run_dir, method):
    sandbox = BrokenSandbox(RunFailed("the run stopped its sandbox container"), method)
    result = run_tasks(skill, [task(checks=[exit_check()])], FakeAgent(),
                       config=config(runs=1), run_dir=run_dir,
                       sandbox=sandbox)
    assert result.errors == [] and len(result.tests) == 2
    assert not any(t.passed for t in result.tests)
    assert "stopped its sandbox container" in result.tests[0].reason
    assert all(w.closed for w in sandbox.opened)


def test_docker_failing_during_a_run_is_an_error_not_a_failed_run(skill, run_dir):
    result = run_tasks(skill, [task(checks=[exit_check()])], FakeAgent(),
                       config=config(runs=1), run_dir=run_dir,
                       sandbox=BrokenSandbox(JudgeError("Docker stopped answering")))
    assert result.tests == [] and len(result.errors) == 2


@pytest.mark.parametrize("error, counted", [
    (JudgeError("Docker stopped answering"), False),
    (RunFailed("the run stopped its sandbox container"), True),
])
def test_an_agent_failing_through_the_workspace(skill, run_dir, error, counted):
    class Raising:
        def run(self, prompt, skill, workspace):
            raise error

    result = run_tasks(skill, [task(checks=[exit_check()])], Raising(),
                       config=config(runs=1), run_dir=run_dir,
                       sandbox=FakeSandbox())
    assert len(result.tests) == (2 if counted else 0)
    assert len(result.errors) == (0 if counted else 2)


class TooLargeWorkspace(FakeWorkspace):
    def put(self, paths, folder):
        if folder != self.root:
            raise RunFailed("the skill is too large for the sandbox")
        super().put(paths, folder)


class TooLargeSandbox(FakeSandbox):
    def open(self, fixtures):
        workspace = TooLargeWorkspace(self)
        self.opened.append(workspace)
        return workspace


def test_a_skill_too_large_for_the_sandbox_is_a_failed_run(skill, run_dir):
    agent, sandbox = FakeAgent(), TooLargeSandbox()
    result = run_tasks(skill, [task()], agent, config=config(runs=1), run_dir=run_dir,
                       sandbox=sandbox)
    assert result.errors == []
    runs = {t.variant: t for t in result.tests}
    assert not runs[Variant.WITH_SKILL].passed and runs[Variant.WITH_SKILL].score == 0.0
    assert "too large" in runs[Variant.WITH_SKILL].reason
    # The agent was not started for it, and the baseline ran as usual.
    assert [c.skill for c in agent.calls] == [None]
    assert all(w.closed for w in sandbox.opened)
    assert (run_dir / "skill-01" / "logs" / "write-report-with_skill-r1.txt").is_file()


# --- Runs that would leave the skill unscored --------------------------------


class ScriptedLlm:
    """Judges a run by its output: `behaviour(material)` gives a reply, or raises."""

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.materials = []

    def complete_structured(self, **kwargs):
        material = kwargs["input"][0]["text"]
        self.materials.append(material)
        return SimpleNamespace(provider="fake", model="judge-model",
                               text=self.behaviour(material), parsed=None,
                               content_type="text",
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))


class Refusal(Exception):
    status_code = 400


class Outage(Exception):
    status_code = 503


MET = json.dumps({"items": [{"item": 1, "met": True, "reason": "r",
                             "quote": "wrote the report to report.txt"}]})
SKILL_OUTPUT = "wrote the report"  # only the with_skill output holds it


def on_skill_output(action, otherwise=MET):
    def behaviour(material):
        if SKILL_OUTPUT not in material:
            return otherwise
        if isinstance(action, Exception):
            raise action
        return action
    return behaviour


def judged_runs(skill, run_dir, behaviour, act=writes_report_with_skill, runs=2):
    return run_tasks(skill, [task(checks=[LLM_CHECK])], FakeAgent(act),
                     config=config(runs=runs), run_dir=run_dir,
                     ctx=SimpleNamespace(llm=ScriptedLlm(behaviour)))


def quality_of(result, runs=2):
    return quality.assess_runs(config(runs=runs), result).dimension_score


@pytest.mark.parametrize("action, reason", [
    ("I would rather not answer in JSON.", "not a JSON object"),
    (Refusal("content_filter"), "refused to judge"),
])
def test_output_that_stops_the_judge_fails_the_run_and_quality_is_scored(
        skill, run_dir, action, reason):
    result = judged_runs(skill, run_dir, on_skill_output(action))
    assert result.errors == []
    with_skill = [t for t in result.tests if t.variant is Variant.WITH_SKILL]
    assert len(with_skill) == 2
    assert all(not t.passed and t.score == 0.0 and reason in t.reason for t in with_skill)
    assert quality_of(result).status is Status.OK and quality_of(result).value is not None
    # Still results, so robustness compares what they wrote, not just their replies.
    assert set(result.produced) == {("write-report", 1), ("write-report", 2)}
    assert all("report.txt" in files for files in result.produced.values())


def test_an_unusable_reply_fails_a_baseline_run_the_same_way(skill, run_dir):
    result = judged_runs(skill, run_dir, lambda material: "prose")
    assert result.errors == []
    assert [t.passed for t in result.tests] == [False] * 4


@pytest.mark.parametrize("behaviour", [
    # Refused whatever the output, so the check or the provider, not the skill.
    lambda material: (_ for _ in ()).throw(Refusal("bad request")),
    # Refused for the baseline only.
    on_skill_output(MET, otherwise=None),
])
def test_a_refusal_the_skill_did_not_cause_is_an_error(skill, run_dir, behaviour):
    def refuse_baseline(material):
        reply = behaviour(material)
        if reply is None:
            raise Refusal("bad request")
        return reply

    result = judged_runs(skill, run_dir, refuse_baseline)
    assert all("JudgeRefused" in e for e in result.errors)
    assert any("baseline r1" in e for e in result.errors)
    assert all(t.passed for t in result.tests)
    assert quality_of(result).value is None


def test_a_refusal_with_no_judged_baseline_is_an_error(skill, run_dir):
    def act(prompt, skill, workdir):
        if skill is None:
            raise RuntimeError("no session")  # a failed run, which no judge saw
        return writes_report_with_skill(prompt, skill, workdir)

    result = judged_runs(skill, run_dir, on_skill_output(Refusal("bad request")), act=act)
    assert [t.variant for t in result.tests] == [Variant.BASELINE] * 2
    assert [e.split(":")[0] for e in result.errors] == [
        "write-report with_skill r1", "write-report with_skill r2"]
    assert result.produced == {} and result.tool_sequences == {}


def test_a_provider_outage_is_still_an_error(skill, run_dir, monkeypatch):
    # A 503 is tried again in place, after pauses (judge.md 2.4); recorded here, not slept.
    from metaskill.evaluate import backoff as backoff_module

    slept = []
    monkeypatch.setattr(runner, "Backoff", functools.partial(backoff_module.Backoff,
                                                             sleep=slept.append))
    result = judged_runs(skill, run_dir, on_skill_output(Outage("unavailable")))
    assert [t.variant for t in result.tests] == [Variant.BASELINE] * 2
    assert all("JudgeCallFailed" in e for e in result.errors) and len(result.errors) == 2
    assert slept[:3] == [5.0, 10.0, 20.0] and result.retries == []  # no session made again


def test_a_lone_surrogate_in_the_output_is_not_sent_to_the_judge(skill, run_dir):
    def act(prompt, skill, workdir):
        return AgentRun(output="wrote the report \ud800to report.txt")

    llm = ScriptedLlm(lambda material: MET)
    result = run_tasks(skill, [task(checks=[LLM_CHECK])], FakeAgent(act),
                       config=config(runs=1), run_dir=run_dir, ctx=SimpleNamespace(llm=llm))
    assert result.errors == [] and all(t.passed for t in result.tests)
    for material in llm.materials:
        material.encode("utf-8")


def test_planned_task_ids_include_tasks_whose_runs_all_failed_to_be_made(skill, run_dir):
    # Quality's assess counts a task that never ran against the skill, so the plan comes
    # from the loaded tasks, not from the runs that happened.
    result = run_tasks(skill, [task("judged", checks=[LLM_CHECK]), task("other")], FakeAgent(),
                       config=config(runs=1), run_dir=run_dir)
    assert [t.task_id for t in result.tests] == ["other", "other"]  # "judged" had no judge
    assert result.task_ids == ["judged", "other"]
