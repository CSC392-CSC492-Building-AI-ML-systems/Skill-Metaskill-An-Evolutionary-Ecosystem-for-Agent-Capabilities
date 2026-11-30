"""Runs that infrastructure failed are made again (MET-50, runner.md 2.8, evaluate.md 4.4):
Docker, Hermes or a provider failing is tried again in a fresh workspace, each failed try
logged and recorded apart from the run; what the run, the task or the skill did never is.
Fakes only: no Docker, no model."""

import json
import os
import threading

import pytest

from metaskill.evaluate import runner
from metaskill.evaluate.hermes_agent import HermesAgentUnavailable
from metaskill.evaluate.judge import (
    JudgeCallFailed, JudgeError, JudgeNoVerdict, JudgeRefused, JudgeUnavailable, Verdict)
from metaskill.evaluate.models import (
    DEFAULT_INFRA_RETRIES, MAX_INFRA_RETRIES, Dimension, EvaluationConfig, JudgeType,
    RetriedAttempt, Scores, SkillResult, Variant)
from metaskill.evaluate.runner import AgentRun, run_tasks
from metaskill.evaluate.sandbox import RunFailed, SandboxError
from sandbox_helpers import FakeSandbox
from test_runner import FakeAgent, task, writes_report_with_skill
from test_runner_parallel import no_waiting  # noqa: F401  (fixture: backoff pauses not slept)


@pytest.fixture(autouse=True)
def no_docker(monkeypatch):
    monkeypatch.setattr(runner, "DockerSandbox", FakeSandbox)


@pytest.fixture
def skill(tmp_path):
    from metaskill.evaluate.models import Skill

    path = tmp_path / "cleanup"
    path.mkdir()
    (path / "SKILL.md").write_text("# Cleanup\n", encoding="utf-8")
    return Skill(path=path, name="cleanup", body="# Cleanup\n")


def config(runs=1, parallel=1, **kwargs):
    return EvaluationConfig(runs_per_task=runs, max_parallel_runs=parallel, **kwargs)


def failing(error, times, then=writes_report_with_skill):
    """An agent act that raises `error` on its first `times` with_skill sessions."""
    lock, count = threading.Lock(), [0]

    def act(prompt, skill, workdir):
        if skill is not None:
            with lock:
                count[0] += 1
                fail = count[0] <= times
            if fail:
                raise error
        return then(prompt, skill, workdir)
    return act


class FailingOpen(FakeSandbox):
    """A sandbox whose first `times` workspaces Docker fails to start."""

    def __init__(self, times, error=None):
        super().__init__()
        self.left, self.error = times, error or SandboxError("could not start Docker: gone")

    def open(self, fixtures):
        if self.left:
            self.left -= 1
            raise self.error
        return super().open(fixtures)


# --- Retried: infrastructure --------------------------------------------------------------


@pytest.mark.parametrize("error", [
    HermesAgentUnavailable("the Hermes session process exited 1 without a result"),
    HermesAgentUnavailable("the model provider could not serve the session (billing): 402"),
    SandboxError("Docker stopped answering: EOF"),
])
def test_a_run_infrastructure_failed_once_is_one_accepted_run(skill, tmp_path, error):
    sandbox = FakeSandbox()
    agent = FakeAgent(failing(error, 1))
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path,
                       sandbox=sandbox, log_folder="skill-01")
    assert result.errors == []
    assert [(t.variant, t.run, t.passed) for t in result.tests] == [
        (Variant.WITH_SKILL, 1, True), (Variant.BASELINE, 1, False)]
    # The failed try is recorded apart from the run, with its kind only.
    assert result.retries == [RetriedAttempt(
        task_id="write-report", variant=Variant.WITH_SKILL, run=1, attempt=1,
        error=type(error).__name__, seconds=result.retries[0].seconds,
        log="skill-01/logs/write-report-with_skill-r1-attempt1.txt")]
    # Each try in a fresh workspace: 2 for with_skill, 1 for the baseline, all closed.
    assert len(agent.calls) == 3 and len(sandbox.opened) == 3
    assert len({c.workdir for c in agent.calls}) == 3
    assert all(w.closed for w in sandbox.opened)
    # Both logs are kept: the failed try's and the accepted run's.
    logs = tmp_path / "skill-01" / "logs"
    attempt = (logs / "write-report-with_skill-r1-attempt1.txt").read_text(encoding="utf-8")
    assert "attempt: 1" in attempt and type(error).__name__ in attempt and str(error)[:20] in attempt
    assert "passed: True" in (logs / "write-report-with_skill-r1.txt").read_text(encoding="utf-8")


def test_docker_failing_to_start_the_workspace_is_tried_again(skill, tmp_path):
    sandbox = FailingOpen(times=1)
    result = run_tasks(skill, [task()], FakeAgent(writes_report_with_skill), config=config(),
                       run_dir=tmp_path, sandbox=sandbox)
    assert result.errors == [] and len(result.tests) == 2
    assert [r.error for r in result.retries] == ["SandboxError"]


def test_a_judge_provider_that_did_not_answer_is_tried_again(skill, tmp_path):
    class Flaky:
        def __init__(self):
            self.calls = 0

        def judge(self, task, check, output):
            self.calls += 1
            if self.calls == 1:
                raise JudgeCallFailed("the provider timed out")
            return Verdict(passed=True, score=1.0, reason="ok", evidence=None)

    judge = Flaky()
    agent = FakeAgent(writes_report_with_skill)
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path,
                       judges={JudgeType.DETERMINISTIC: judge})
    assert result.errors == [] and len(result.tests) == 2
    assert [r.error for r in result.retries] == ["JudgeCallFailed"]
    assert len(agent.calls) == 3  # the session is made again: its workspace is gone


def test_exhausted_retries_leave_the_run_in_errors(skill, tmp_path):
    error = HermesAgentUnavailable("Hermes setup failed")
    agent = FakeAgent(failing(error, 100))
    result = run_tasks(skill, [task()], agent, config=config(infra_retries=2), run_dir=tmp_path,
                       log_folder="skill-01")
    assert result.errors == ["write-report with_skill r1: HermesAgentUnavailable: Hermes setup failed"]
    assert [t.variant for t in result.tests] == [Variant.BASELINE]
    assert [r.attempt for r in result.retries] == [1, 2]  # the third try is the error
    assert len(agent.calls) == 3 + 1
    logs = tmp_path / "skill-01" / "logs"
    assert sorted(p.name for p in logs.iterdir()) == [
        "write-report-baseline-r1.txt", "write-report-with_skill-r1-attempt1.txt",
        "write-report-with_skill-r1-attempt2.txt"]


def test_no_retries_with_infra_retries_0(skill, tmp_path):
    agent = FakeAgent(failing(SandboxError("Docker stopped answering"), 1))
    result = run_tasks(skill, [task()], agent, config=config(infra_retries=0), run_dir=tmp_path)
    assert len(result.errors) == 1 and result.retries == [] and len(agent.calls) == 2


def test_the_stderr_of_a_hermes_failure_is_in_the_attempts_log_only(skill, tmp_path):
    error = HermesAgentUnavailable("exited 1", stderr="Traceback: C:\\Users\\me\\hermes.py")
    result = run_tasks(skill, [task()], FakeAgent(failing(error, 1)), config=config(),
                       run_dir=tmp_path, log_folder="skill-01")
    retry = result.retries[0]
    assert "Users" not in json.dumps(retry.to_dict())
    assert "C:\\Users\\me" in (tmp_path / retry.log).read_text(encoding="utf-8")


def test_retries_are_in_plan_order_with_parallel_runs(skill, tmp_path):
    def flaky_first_try(prompt, skill, workdir, seen=set(), lock=threading.Lock()):
        key = (prompt, skill is not None, workdir.name)
        with lock:
            first = (prompt, skill is not None) not in {k[:2] for k in seen}
            seen.add(key)
        if first:
            raise SandboxError("Docker stopped answering")
        return writes_report_with_skill(prompt, skill, workdir)

    tasks = [task("a"), task("b")]
    for t in tasks:
        t.prompt = f"do {t.task_id}"
    result = run_tasks(skill, tasks, FakeAgent(flaky_first_try), config=config(parallel=4),
                       run_dir=tmp_path)
    assert result.errors == [] and len(result.tests) == 4
    assert [(r.task_id, r.variant) for r in result.retries] == [
        ("a", Variant.WITH_SKILL), ("a", Variant.BASELINE),
        ("b", Variant.WITH_SKILL), ("b", Variant.BASELINE)]


def test_a_rate_limit_keeps_its_own_tries_and_is_not_given_more(skill, tmp_path, no_waiting):
    from metaskill.evaluate import backoff as backoff_module

    agent = FakeAgent(failing(HermesAgentUnavailable("rate_limit", rate_limited=True), 100))
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path)
    assert len(result.errors) == 1 and result.retries == []
    assert len(agent.calls) == backoff_module.ATTEMPTS + 1


def test_a_judge_still_rate_limited_after_its_own_tries_is_not_given_more(skill, tmp_path):
    class Limited:
        def judge(self, task, check, output):
            raise JudgeCallFailed("the judge's provider said: 429 Too Many Requests")

    agent = FakeAgent(writes_report_with_skill)
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path,
                       judges={JudgeType.DETERMINISTIC: Limited()})
    assert len(result.errors) == 2 and result.retries == [] and len(agent.calls) == 2


def test_a_rate_limit_then_an_outage_counts_every_try(skill, tmp_path, no_waiting):
    errors = [HermesAgentUnavailable("rate_limit", rate_limited=True),
              SandboxError("Docker stopped answering")]

    def act(prompt, skill, workdir):
        if skill is not None and errors:
            raise errors.pop(0)
        return writes_report_with_skill(prompt, skill, workdir)

    result = run_tasks(skill, [task()], FakeAgent(act), config=config(), run_dir=tmp_path)
    assert result.errors == [] and len(result.tests) == 2
    assert [(r.attempt, r.error) for r in result.retries] == [(2, "SandboxError")]


def test_a_stopped_evaluation_is_not_tried_again(skill, tmp_path):
    holder = {}

    def act(prompt, skill, workdir):
        holder["pool"].halt()  # the stop comes while this session fails
        raise SandboxError("Docker stopped answering")

    real = runner._Judges

    def capture(*args, **kwargs):
        holder["pool"] = real(*args, **kwargs)
        return holder["pool"]

    runner._Judges, agent = capture, FakeAgent(act)
    try:
        result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path)
    finally:
        runner._Judges = real
    assert result.retries == [] and len(agent.calls) == 1


# --- Never retried: the task, the run or the skill, or a cause not known ------------------


def raises(error):
    def act(prompt, skill, workdir):
        raise error
    return act


@pytest.mark.parametrize("act, failed", [
    (raises(RuntimeError("the agent's session failed (max_iterations)")), True),
    (raises(TimeoutError("the Hermes session ran past 600 s")), True),  # a task timeout
    (raises(RunFailed("the run stopped its sandbox container")), True),
    (lambda prompt, skill, workdir: AgentRun(output="nothing written"), True),  # a failed check
])
def test_task_outcomes_are_never_retried(skill, tmp_path, act, failed):
    agent = FakeAgent(act)
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path)
    assert result.retries == [] and result.errors == [] and len(agent.calls) == 2
    assert all(not t.passed for t in result.tests) is failed


@pytest.mark.parametrize("error", [
    JudgeError("invalid regex in a check"),  # the task's check is broken
    JudgeUnavailable("no provider configured"),
])
def test_errors_that_would_happen_again_are_not_retried(skill, tmp_path, error):
    class Raising:
        def judge(self, task, check, output):
            raise error

    agent = FakeAgent(writes_report_with_skill)
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path,
                       judges={JudgeType.DETERMINISTIC: Raising()})
    assert len(result.errors) == 2 and result.retries == [] and len(agent.calls) == 2


def test_this_machine_failing_is_not_retried(skill, tmp_path):
    # e.g. its disk full: trying again would only make another paid session fail the same way.
    sandbox = FailingOpen(times=1, error=OSError("No space left on device"))
    agent = FakeAgent(writes_report_with_skill)
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path, sandbox=sandbox)
    assert result.errors[0].startswith("write-report with_skill r1: OSError")
    assert result.retries == [] and len(agent.calls) == 1


def test_a_judge_with_no_verdict_or_a_refusal_is_not_retried(skill, tmp_path):
    for error in (JudgeNoVerdict("no JSON"), JudgeRefused("content filter")):
        class Raising:
            def judge(self, task, check, output, error=error):
                raise error

        agent = FakeAgent(writes_report_with_skill)
        result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path,
                           judges={JudgeType.DETERMINISTIC: Raising()})
        assert result.retries == [] and len(agent.calls) == 2


def test_an_unexpected_error_is_not_presumed_infrastructure(skill, tmp_path):
    sandbox = FailingOpen(times=1, error=ValueError("a bug of ours"))
    agent = FakeAgent(writes_report_with_skill)
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path, sandbox=sandbox)
    assert result.errors == ["write-report with_skill r1: ValueError"] and result.retries == []


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_skill_md_that_is_a_link_is_not_retried(tmp_path):
    from metaskill.evaluate.models import Skill

    path = tmp_path / "linked"
    path.mkdir()
    (tmp_path / "secret.md").write_text("# Secret\n", encoding="utf-8")
    (path / "SKILL.md").symlink_to(tmp_path / "secret.md")
    linked = Skill(path=path, name="linked", body="# Secret\n")
    agent = FakeAgent(writes_report_with_skill)
    result = run_tasks(linked, [task()], agent, config=config(), run_dir=tmp_path / "out")
    assert len(result.errors) == 1 and result.retries == []


def test_fixtures_that_cannot_be_copied_are_not_retried(skill, tmp_path):
    (tmp_path / "gone.txt").write_text("x", encoding="utf-8")
    broken = task("broken", fixtures=[tmp_path / "gone.txt"])
    (tmp_path / "gone.txt").unlink()
    sandbox = FakeSandbox()
    result = run_tasks(skill, [broken], FakeAgent(), config=config(), run_dir=tmp_path / "out",
                       sandbox=sandbox)
    assert len(result.errors) == 2 and result.retries == [] and len(sandbox.opened) == 2


# --- The setting and the report -----------------------------------------------------------


def test_infra_retries_defaults_to_two_and_is_hashed():
    assert EvaluationConfig().infra_retries == DEFAULT_INFRA_RETRIES == 2
    assert EvaluationConfig(infra_retries=0).hash() != EvaluationConfig().hash()
    again = EvaluationConfig.from_dict(json.loads(json.dumps(EvaluationConfig(infra_retries=4).to_dict())))
    assert again.infra_retries == 4
    assert EvaluationConfig.from_dict({}).infra_retries == 2


@pytest.mark.parametrize("value", [-1, MAX_INFRA_RETRIES + 1, 1.0, True, "2", None])
def test_invalid_infra_retries_are_rejected(value):
    with pytest.raises(ValueError, match="infra_retries"):
        EvaluationConfig(infra_retries=value)
    with pytest.raises(ValueError, match="infra_retries"):
        EvaluationConfig.from_dict({"infra_retries": value})


def scores():
    return Scores(**{d.value: None for d in Dimension}, overall=None)


def test_retries_round_trip_in_the_report_and_are_left_out_when_none():
    retry = RetriedAttempt(task_id="t", variant=Variant.BASELINE, run=2, attempt=1,
                           error="SandboxError", seconds=1.5, log="skill-01/logs/t-baseline-r2-attempt1.txt")
    result = SkillResult(name="s", scores=scores(), lift=None, retries=[retry])
    data = json.loads(json.dumps(result.to_dict()))
    assert data["retries"] == [{"task_id": "t", "variant": "baseline", "run": 2, "attempt": 1,
                                "error": "SandboxError", "seconds": 1.5,
                                "log": "skill-01/logs/t-baseline-r2-attempt1.txt"}]
    assert SkillResult.from_dict(data).retries == [retry]
    plain = SkillResult(name="s", scores=scores(), lift=None).to_dict()
    assert "retries" not in plain and SkillResult.from_dict(plain).retries == []
