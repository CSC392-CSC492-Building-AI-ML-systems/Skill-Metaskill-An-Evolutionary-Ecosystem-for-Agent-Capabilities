"""Runs that infrastructure failed are made again (MET-50, runner.md 2.8, evaluate.md 4.4):
Docker failing, or the provider failing a session in a way that passes, is tried again in a
fresh workspace after a growing wait. Every try Docker, Hermes or the provider failed is
logged in full and recorded apart from the run, the last one too; what the run, the task or
the skill did, and what would fail the same way again, never is tried again. Fakes only: no
Docker, no model."""

import errno
import functools
import json
import os
import sys
import threading
from types import SimpleNamespace

import pytest

from metaskill.evaluate import backoff as backoff_module
from metaskill.evaluate import hermes_agent, rank, runner
from metaskill.evaluate.backoff import Backoff
from metaskill.evaluate.hermes_agent import HermesAgentUnavailable
from metaskill.evaluate.judge import (
    JudgeCallFailed, JudgeError, JudgeNoVerdict, JudgeRefused, JudgeUnavailable, Verdict,
    _transient)
from metaskill.evaluate.models import (
    DEFAULT_INFRA_RETRIES, MAX_INFRA_RETRIES, Dimension, EvaluationConfig, JudgeType, Metrics,
    RetriedAttempt, Scores, Skill, SkillResult, Variant)
from metaskill.evaluate.runner import INFRA_RETRY_DELAY, INFRA_RETRY_MAX, AgentRun, run_tasks
from metaskill.evaluate.sandbox import DockerSandbox, RunFailed, SandboxError
from sandbox_helpers import FakeSandbox
from test_hermes_agent import docker_workspace, fake_agent
from test_runner import (
    LLM_CHECK, MET, FakeAgent, Outage, ScriptedLlm, task, writes_report_with_skill)


@pytest.fixture(autouse=True)
def no_docker(monkeypatch):
    monkeypatch.setattr(runner, "DockerSandbox", FakeSandbox)


@pytest.fixture(autouse=True)
def slept(monkeypatch):
    """Every Backoff the runner makes records its waits instead of sleeping them, on a fake
    clock the fake sleep moves on (a rate-limit pause waits for the clock)."""
    waits, now, lock = [], [0.0], threading.Lock()

    def sleep(seconds):
        with lock:
            waits.append(seconds)
            now[0] += seconds

    def clock():
        with lock:
            return now[0]

    monkeypatch.setattr(runner, "Backoff", functools.partial(Backoff, sleep=sleep, clock=clock,
                                                             jitter=0))
    return waits


@pytest.fixture
def skill(tmp_path):
    path = tmp_path / "cleanup"
    path.mkdir()
    (path / "SKILL.md").write_text("# Cleanup\n", encoding="utf-8")
    return Skill(path=path, name="cleanup", body="# Cleanup\n")


def config(runs=1, parallel=1, **kwargs):
    return EvaluationConfig(runs_per_task=runs, max_parallel_runs=parallel, **kwargs)


def provider_error(reason, error="the provider said no"):
    """The HermesAgentUnavailable HermesAgent raises for a session Hermes marked failed."""
    try:
        hermes_agent._agent_run({"status": "provider_error", "failure_reason": reason,
                                 "error": error})
    except HermesAgentUnavailable as e:
        return e
    raise AssertionError("not raised")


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


class FailingExport(FakeSandbox):
    """Docker fails copying the first `times` with_skill runs' folders out, after the session."""

    def __init__(self, times):
        super().__init__()
        self.left = times

    def open(self, fixtures):
        workspace = super().open(fixtures)
        sandbox, export = self, workspace.export

        def failing_export(dest):
            if sandbox.left and (workspace.path / "report.txt").exists():
                sandbox.left -= 1
                raise SandboxError("Docker stopped answering: EOF")
            export(dest)
        workspace.export = failing_export
        return workspace


# --- Transient: tried again in a fresh workspace, after a growing wait ---------------------


@pytest.mark.parametrize("error", [
    provider_error("server_error", "502 Bad Gateway"),
    provider_error("timeout", "the provider's API timed out"),
    provider_error("empty_response"),
    SandboxError("Docker stopped answering: EOF"),
], ids=["server-error", "provider-timeout", "empty-response", "docker"])
def test_a_run_a_transient_failure_ended_once_is_one_accepted_run(skill, tmp_path, error, slept):
    sandbox = FakeSandbox()
    agent = FakeAgent(failing(error, 1))
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path,
                       sandbox=sandbox, log_folder="skill-01")
    assert result.errors == []
    assert [(t.variant, t.run, t.passed) for t in result.tests] == [
        (Variant.WITH_SKILL, 1, True), (Variant.BASELINE, 1, False)]
    [retry] = result.retries
    assert (retry.task_id, retry.variant, retry.run, retry.attempt, retry.error, retry.retried,
            retry.log) == ("write-report", Variant.WITH_SKILL, 1, 1, type(error).__name__, True,
                           "skill-01/logs/write-report-with_skill-r1-attempt1.txt")
    assert retry.metrics is None  # the session itself failed: no usage to record
    assert slept == [INFRA_RETRY_DELAY]  # waited before the try that passed
    # Each try in a fresh workspace: 2 for with_skill, 1 for the baseline, all closed.
    assert len(agent.calls) == 3 and len(sandbox.opened) == 3
    assert len({c.workdir for c in agent.calls}) == 3
    assert all(w.closed for w in sandbox.opened)
    logs = tmp_path / "skill-01" / "logs"
    attempt = (logs / "write-report-with_skill-r1-attempt1.txt").read_text(encoding="utf-8")
    assert "attempt: 1" in attempt and f"{type(error).__name__}: {error}" in attempt
    assert "tried again in a fresh workspace" in attempt
    assert "passed: True" in (logs / "write-report-with_skill-r1.txt").read_text(encoding="utf-8")


def test_docker_failing_to_start_the_workspace_is_tried_again(skill, tmp_path):
    result = run_tasks(skill, [task()], FakeAgent(writes_report_with_skill), config=config(),
                       run_dir=tmp_path, sandbox=FailingOpen(times=1))
    assert result.errors == [] and len(result.tests) == 2
    assert [(r.error, r.retried) for r in result.retries] == [("SandboxError", True)]


def test_the_wait_before_each_retry_grows_up_to_a_limit(skill, tmp_path, slept):
    agent = FakeAgent(failing(SandboxError("Docker stopped answering"), 100))
    run_tasks(skill, [task()], agent, config=config(infra_retries=MAX_INFRA_RETRIES),
              run_dir=tmp_path)
    assert slept == [10.0, 20.0, 40.0, INFRA_RETRY_MAX, INFRA_RETRY_MAX]


def test_a_stop_ends_the_wait_before_a_retry():
    backoff = Backoff()  # the real, interruptible wait
    backoff.cancel()
    done = threading.Event()
    thread = threading.Thread(target=lambda: (backoff.pause(3600), done.set()))
    thread.start()
    assert done.wait(5)


def test_exhausted_retries_leave_the_run_in_errors_with_every_try_logged(skill, tmp_path):
    agent = FakeAgent(failing(provider_error("server_error", "503"), 100))
    result = run_tasks(skill, [task()], agent, config=config(infra_retries=2), run_dir=tmp_path,
                       log_folder="skill-01")
    assert [e.split(": ")[1] for e in result.errors] == ["HermesAgentUnavailable"]
    assert [t.variant for t in result.tests] == [Variant.BASELINE]
    assert [(r.attempt, r.retried) for r in result.retries] == [(1, True), (2, True), (3, False)]
    assert len(agent.calls) == 3 + 1
    logs = tmp_path / "skill-01" / "logs"
    assert sorted(p.name for p in logs.iterdir()) == [
        "write-report-baseline-r1.txt", "write-report-with_skill-r1-attempt1.txt",
        "write-report-with_skill-r1-attempt2.txt", "write-report-with_skill-r1-attempt3.txt"]
    last = (logs / "write-report-with_skill-r1-attempt3.txt").read_text(encoding="utf-8")
    assert "not tried again: no tries left" in last


def test_with_infra_retries_0_the_one_try_is_still_logged(skill, tmp_path, slept):
    agent = FakeAgent(failing(SandboxError("Docker stopped answering"), 1))
    result = run_tasks(skill, [task()], agent, config=config(infra_retries=0), run_dir=tmp_path)
    assert len(result.errors) == 1 and len(agent.calls) == 2 and slept == []
    assert [(r.attempt, r.retried) for r in result.retries] == [(1, False)]
    assert (tmp_path / result.retries[0].log).exists()


def test_retries_are_in_plan_order_with_parallel_runs(skill, tmp_path):
    seen, lock = set(), threading.Lock()

    def flaky_first_try(prompt, skill, workdir):
        key = (prompt, skill is not None)
        with lock:
            first = key not in seen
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


# --- A finished session's cost is recorded on its failed try ---------------------------------


def test_a_session_that_finished_before_docker_failed_has_its_cost_recorded(skill, tmp_path):
    result = run_tasks(skill, [task()], FakeAgent(writes_report_with_skill), config=config(),
                       run_dir=tmp_path, sandbox=FailingExport(times=1), log_folder="skill-01")
    assert result.errors == [] and len(result.tests) == 2
    [retry] = result.retries
    assert retry.metrics is not None
    assert (retry.metrics.input_tokens, retry.metrics.output_tokens, retry.metrics.llm_calls,
            retry.metrics.tool_calls) == (70, 40, 2, 3)
    log = (tmp_path / retry.log).read_text(encoding="utf-8")
    assert "tokens: 120" in log and "llm_calls: 2" in log
    # Never counted with the accepted run: the with_skill test has its own session's cost.
    with_skill = next(t for t in result.tests if t.variant is Variant.WITH_SKILL)
    assert with_skill.metrics.input_tokens == 70


# --- Lasting: recorded and logged, never tried again -------------------------------------------


@pytest.mark.parametrize("error", [
    provider_error("billing", "402 insufficient credit"),
    provider_error("auth", "401 invalid key"),
    provider_error("model_not_found", "404 no such model"),
    provider_error("format_error"),
    provider_error(None),
    provider_error("a reason Hermes adds later"),
    HermesAgentUnavailable("Hermes setup failed"),
    HermesAgentUnavailable("the Hermes session process exited 1 without a result: boom"),
], ids=["billing", "auth", "model-not-found", "format", "no-reason", "unknown", "setup",
        "no-result"])
def test_a_failure_that_would_happen_again_is_logged_but_not_retried(skill, tmp_path, error,
                                                                     slept):
    agent = FakeAgent(failing(error, 100))
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path)
    assert len(result.errors) == 1 and len(agent.calls) == 2 and slept == []
    assert [(r.attempt, r.retried) for r in result.retries] == [(1, False)]
    log = (tmp_path / result.retries[0].log).read_text(encoding="utf-8")
    assert "not tried again: it would fail the same way" in log


def test_hermes_error_output_reaches_the_tries_log_in_full(skill, tmp_path):
    # Through the adapter: a dead child's stderr is on the exception, not only (cut) in its
    # message, and the log has all of it, its last line included.
    long_output = "x" * 5000 + "\nModuleNotFoundError: No module named 'run_agent'"
    agent = fake_agent(tmp_path, f"sys.stderr.write({long_output!r})\nsys.exit(1)\n")
    with pytest.raises(HermesAgentUnavailable) as raised:
        agent.run("p", None, docker_workspace())
    error = raised.value
    assert error.stderr.endswith("ModuleNotFoundError: No module named 'run_agent'")
    assert len(error.stderr) > hermes_agent._STDERR_TAIL  # more than the message keeps

    result = run_tasks(skill, [task()], FakeAgent(failing(error, 1)), config=config(),
                       run_dir=tmp_path / "out", log_folder="skill-01")
    retry = result.retries[0]
    log = (tmp_path / "out" / retry.log).read_text(encoding="utf-8")
    assert "--- stderr ---" in log and log.rstrip().endswith("No module named 'run_agent'")
    # The whole message, not the report's line, which is cut to MAX_REASON_CHARS.
    assert str(error) in log and len(str(error)) > runner.MAX_REASON_CHARS
    assert all(len(e) <= runner.MAX_REASON_CHARS for e in result.errors)
    assert "run_agent" not in json.dumps(retry.to_dict())  # the report has the kind only


def test_a_full_disk_while_keeping_dockers_output_is_not_retried(tmp_path):
    class Full:
        def write(self, data):
            raise OSError(errno.ENOSPC, "No space left on device")

        def flush(self):
            pass

    sandbox = DockerSandbox(docker=sys.executable)
    with pytest.raises(JudgeError) as raised:
        sandbox._stream(["-c", "print('x' * 100000)"], None, 30, stdout_file=Full(),
                        stdout_limit=10 ** 7)
    assert not isinstance(raised.value, SandboxError)
    assert runner._infrastructure(raised.value) is False


# --- The judge: a transient failure is tried again in place, a lasting one not at all ---------


def judged(skill, tmp_path, behaviour):
    return run_tasks(skill, [task(checks=[LLM_CHECK])], FakeAgent(writes_report_with_skill),
                     config=config(), run_dir=tmp_path, ctx=SimpleNamespace(llm=ScriptedLlm(behaviour)))


class NotFound(Exception):
    status_code = 404


def test_a_judge_that_would_fail_every_time_makes_no_more_sessions(skill, tmp_path, slept):
    def wrong_model(material):
        raise NotFound("model not found")

    agent_calls = []
    result = run_tasks(skill, [task(checks=[LLM_CHECK])],
                       FakeAgent(lambda p, s, w: agent_calls.append(1) or AgentRun(output="x")),
                       config=config(), run_dir=tmp_path,
                       ctx=SimpleNamespace(llm=ScriptedLlm(wrong_model)))
    assert len(result.errors) == 2 and all("JudgeCallFailed" in e for e in result.errors)
    assert len(agent_calls) == 2 and result.retries == [] and slept == []


def test_a_judge_outage_is_tried_again_in_place_without_a_new_session(skill, tmp_path, slept):
    calls = []

    def flaky(material):
        calls.append(material)
        if len(calls) == 1:
            raise Outage("503 Service Unavailable")
        return MET

    agent = FakeAgent(writes_report_with_skill)
    result = run_tasks(skill, [task(checks=[LLM_CHECK])], agent, config=config(),
                       run_dir=tmp_path, ctx=SimpleNamespace(llm=ScriptedLlm(flaky)))
    assert result.errors == [] and len(result.tests) == 2
    assert len(agent.calls) == 2 and result.retries == []  # no session made again
    assert slept == [backoff_module.INITIAL_DELAY]


def test_a_lasting_judge_outage_keeps_its_own_four_tries(skill, tmp_path, slept):
    # Rate limits get more tries (backoff.ATTEMPTS) to outlast a provider's window; an
    # outage does not, or every judge call would wait 135 s through it in turn.
    calls = []

    def down(material):
        calls.append(material)
        raise Outage("503 Service Unavailable")

    result = run_tasks(skill, [task(checks=[LLM_CHECK])], FakeAgent(writes_report_with_skill),
                       config=config(runs=1), run_dir=tmp_path,
                       ctx=SimpleNamespace(llm=ScriptedLlm(down)))
    assert len(result.errors) == 2
    assert backoff_module.TRANSIENT_ATTEMPTS < backoff_module.ATTEMPTS
    assert len(calls) == 2 * backoff_module.TRANSIENT_ATTEMPTS  # with and without the skill
    assert slept[:3] == [5.0, 10.0, 20.0] and max(slept) == 20.0


class APIConnectionError(Exception):
    pass


@pytest.mark.parametrize("status, transient", [
    (500, True), (502, True), (503, True), (504, True), (408, True),
    (400, False), (401, False), (403, False), (404, False), (413, False), (429, False),
])
def test_a_judge_failure_is_transient_by_its_status(status, transient):
    error = type("Failed", (Exception,), {"status_code": status})("failed")
    assert _transient(error) is transient


def test_a_judge_failure_without_a_status_is_transient_only_if_it_timed_out_or_lost_its_link():
    assert _transient(TimeoutError("read timed out"))
    assert _transient(ConnectionResetError("reset"))
    assert _transient(APIConnectionError("could not connect"))
    assert not _transient(ValueError("bad"))
    wrapped = RuntimeError("judge failed")
    wrapped.__cause__ = TimeoutError("read timed out")
    assert _transient(wrapped)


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
    JudgeCallFailed("judge request failed", transient=True),  # the judge tried it again itself
])
def test_judging_errors_are_not_retried(skill, tmp_path, error):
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


def test_a_rate_limit_keeps_its_own_tries_and_is_not_given_more(skill, tmp_path):
    agent = FakeAgent(failing(HermesAgentUnavailable("rate_limit", rate_limited=True), 100))
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path)
    assert len(result.errors) == 1 and result.retries == []
    assert len(agent.calls) == backoff_module.ATTEMPTS + 1


def test_a_rate_limit_then_an_outage_counts_every_try(skill, tmp_path):
    errors = [HermesAgentUnavailable("rate_limit", rate_limited=True),
              SandboxError("Docker stopped answering")]

    def act(prompt, skill, workdir):
        if skill is not None and errors:
            raise errors.pop(0)
        return writes_report_with_skill(prompt, skill, workdir)

    result = run_tasks(skill, [task()], FakeAgent(act), config=config(), run_dir=tmp_path)
    assert result.errors == [] and len(result.tests) == 2
    assert [(r.attempt, r.error) for r in result.retries] == [(2, "SandboxError")]


def test_a_stopped_evaluation_is_not_tried_again(skill, tmp_path, monkeypatch):
    holder = {}

    def act(prompt, skill, workdir):
        holder["pool"].halt()  # the stop comes while this session fails
        raise SandboxError("Docker stopped answering")

    real = runner._Judges

    def capture(*args, **kwargs):
        holder["pool"] = real(*args, **kwargs)
        return holder["pool"]

    monkeypatch.setattr(runner, "_Judges", capture)
    agent = FakeAgent(act)
    result = run_tasks(skill, [task()], agent, config=config(), run_dir=tmp_path)
    assert result.retries == [] and len(agent.calls) == 1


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


def retry(**kwargs):
    fields = dict(task_id="t", variant=Variant.BASELINE, run=2, attempt=1, error="SandboxError",
                  seconds=1.5, log="skill-01/logs/t-baseline-r2-attempt1.txt")
    return RetriedAttempt(**{**fields, **kwargs})


def test_retries_round_trip_in_the_report_and_are_left_out_when_none():
    tries = [retry(), retry(attempt=2, retried=False,
                            metrics=Metrics(input_tokens=70, output_tokens=40, llm_calls=2))]
    result = SkillResult(name="s", scores=scores(), lift=None, retries=tries)
    data = json.loads(json.dumps(result.to_dict()))
    assert data["retries"][0] == {"task_id": "t", "variant": "baseline", "run": 2, "attempt": 1,
                                  "error": "SandboxError", "seconds": 1.5,
                                  "log": "skill-01/logs/t-baseline-r2-attempt1.txt",
                                  "retried": True, "metrics": None}
    assert data["retries"][1]["metrics"]["input_tokens"] == 70
    assert SkillResult.from_dict(data).retries == tries
    plain = SkillResult(name="s", scores=scores(), lift=None).to_dict()
    assert "retries" not in plain and SkillResult.from_dict(plain).retries == []


def test_the_markdown_report_says_when_runs_were_retried():
    result = SkillResult(name="s", scores=scores(), lift=None, log_folder="skill-01",
                         retries=[retry(), retry(attempt=2, retried=False)])
    text = "\n".join(rank._task_results(result, 1))
    assert "No run could be made." in text  # every run failed: still a section to point to
    assert "2 tries failed for an infrastructure reason" in text
    assert "1 made again, 1 the last try of a run that could not be made" in text
    assert "one file per run, and one per failed try (-attempt<k>)" in text
    assert rank._task_results(SkillResult(name="s", scores=scores(), lift=None), 1) == []
