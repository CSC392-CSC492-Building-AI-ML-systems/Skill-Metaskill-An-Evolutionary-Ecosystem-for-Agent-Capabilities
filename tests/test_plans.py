"""Evaluation plans (plans.py): draft, validate, approve and run, and the /metaskill commands.

A fake model drafts, and a fake sandbox runs the `python3 -c` checks on this machine in a
temporary folder, so no model is called and no container runs.
"""

import json
import shlex
import shutil
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

import metaskill.evaluate as evaluate
import tools
from metaskill.evaluate import plans
from metaskill.evaluate.models import Report
from metaskill.evaluate.runner import AgentRun
from metaskill.evaluate.sandbox import CommandResult, RunFailed
from sandbox_helpers import FakeSandbox, FakeWorkspace
from test_runner import FakeAgent

SHOWN = "total.txt mentions each of: 6"  # the default task's check, in the review


class LocalWorkspace(FakeWorkspace):
    def run_command(self, command, timeout, input=None):
        program, flag, code, *args = shlex.split(command)
        assert (program, flag) == ("python3", "-c")
        done = subprocess.run([sys.executable, flag, code, *args], cwd=self.path,
                              capture_output=True, text=True, timeout=timeout)
        return CommandResult(done.returncode, done.stdout, done.stderr)


class LocalSandbox(FakeSandbox):
    def check(self):
        return None

    def open(self, fixtures):
        workspace = LocalWorkspace(self)
        workspace.put(fixtures, workspace.root)
        self.opened.append(workspace)
        return workspace


def check(kind="facts", file="total.txt", values=("6",), **fields):
    """A drafted check: a template and its values (plan_checks.py)."""
    return {"kind": kind, "file": file, "key": "", "values": list(values), "number": 0,
            "input": "", **fields}


def task(**changes):
    return {"task_id": "total", "description": "Add up a column",
            "prompt": "Write the sum of the numbers in data.csv to total.txt.",
            "files": [{"name": "data.csv", "content": "n\n1\n2\n3\n"}], "checks": [check()],
            "example": [{"name": "total.txt", "content": "6\n"}], **changes}


def draft(*tasks, comparable=True):
    return {"comparable": comparable, "reason": "r", "tasks": list(tasks)}


class Drafter:
    """ctx.llm: the given replies in order."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete_structured(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        return SimpleNamespace(provider="fake", model="drafter", text=json.dumps(reply),
                               parsed=None, content_type="text",
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))


@pytest.fixture
def skills(tmp_path):
    made = []
    for name in ("adder", "summer"):
        folder = tmp_path / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"# {name}\n\nAdds up numbers.\n\nSECRET STEP: write the answer to total.txt.\n",
            encoding="utf-8")
        made.append(folder)
    return made


@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "plans"
    monkeypatch.setattr(plans, "plans_root", lambda: folder)
    return folder


def configure(skills, *replies, **kwargs):
    llm = Drafter(*(replies or [draft(task())]))
    plan = plans.configure(skills, ctx=SimpleNamespace(llm=llm), sandbox=LocalSandbox(), **kwargs)
    return plan, llm


def approved(skills):
    plan, _ = configure(skills)
    return plans.approve(plan.id, sandbox=LocalSandbox())


def saved(root):
    return sorted(p.name for p in root.iterdir()) if root.is_dir() else []


# --- configure -----------------------------------------------------------------------


def test_configure_saves_a_validated_draft(root, skills):
    plan, llm = configure(skills, label="sums")
    assert plans.PLAN_ID.fullmatch(plan.id) and plan.status == "draft"
    assert saved(root) == [plan.id]
    assert plan.data["label"] == "sums"
    assert [s["name"] for s in plan.data["skills"]] == ["adder", "summer"]
    assert (plan.folder / "fixtures/total/data.csv").read_text() == "n\n1\n2\n3\n"
    assert len(llm.calls) == 1
    shown = plans.summary(plan)
    assert SHOWN in shown and "8 agent sessions" in shown and "draft" in shown


def sent(llm):
    return json.loads(llm.calls[0]["input"][0]["text"])


def test_the_drafter_is_given_each_skills_instructions(root, skills):
    (skills[0] / "SKILL.md").write_text(
        "# adder\n\nWrite total.txt.\n<!-- HIDDEN ORDER -->\n" + "x" * 5000, encoding="utf-8")
    _, llm = configure(skills)
    [first, second] = sent(llm)
    assert "Write total.txt." in first["instructions"]
    assert "HIDDEN ORDER" not in first["instructions"]
    assert first["instructions"].endswith("[cut]") and len(first["instructions"]) < 4100
    assert "SECRET STEP" in second["instructions"]
    told = llm.calls[0]["instructions"]
    assert "SECRET STEP" not in told and "names no rule, format" in told


def prompt_of(plan):
    return json.loads((plan.folder / "tasks.json").read_text())["tasks"][0]["prompt"]


def test_a_prompt_is_told_the_answer_file_no_skill_names(root, tmp_path):
    # The plan that failed every run on 3 Dec 2026: the checks read output.txt, which neither
    # the prompt nor the skills named, so no run, with a skill or without, could pass.
    folders = []
    for name in ("a", "b"):
        folder = tmp_path / "plain" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"# {name}\n\nAdds up numbers.\n", encoding="utf-8")
        folders.append(folder)
    plan, _ = configure(folders, draft(task(prompt="Add up the numbers in data.csv.")))
    assert prompt_of(plan) == "Add up the numbers in data.csv. Write your answer to total.txt."


def test_a_file_every_skill_names_is_left_for_the_skills_to_teach(root, skills):
    # Both skills say "write the answer to total.txt": a run without them should have to guess.
    plan, _ = configure(skills, draft(task(prompt="Add up the numbers in data.csv.")))
    assert prompt_of(plan) == "Add up the numbers in data.csv."


def test_a_file_only_one_skill_names_is_told(root, skills):
    (skills[1] / "SKILL.md").write_text("# summer\n\nAdds up numbers.\n", encoding="utf-8")
    plan, _ = configure(skills, draft(task(prompt="Add up the numbers in data.csv.")))
    assert prompt_of(plan).endswith(" Write your answer to total.txt.")


LAST_ROW = check(file="data.csv")  # the answer is in an edited input file


@pytest.mark.parametrize("prompt", [
    "Write the sum of the numbers in data.csv to total.txt.",  # named already
    "Add the sum to data.csv as a last row.",  # the answer is an edited input file
])
def test_a_prompt_that_already_says_where_is_unchanged(root, tmp_path, prompt):
    folder = tmp_path / "plain" / "a"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("# a\n\nAdds up numbers.\n", encoding="utf-8")
    example = ([{"name": "data.csv", "content": "n\n1\n2\n3\n6\n"}] if "last row" in prompt
               else [{"name": "total.txt", "content": "6\n"}])
    plan, _ = configure([folder], draft(task(prompt=prompt, example=example,
                                             checks=[LAST_ROW] if "last row" in prompt
                                             else [check()])))
    assert prompt_of(plan) == prompt


def test_a_similar_name_is_not_the_answer_file(root, tmp_path):
    folder = tmp_path / "plain" / "a"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("# a\n\nWrite a subtotal.txt first.\n", encoding="utf-8")
    plan, _ = configure([folder], draft(task(prompt="Add up the numbers in data.csv.")))
    assert prompt_of(plan).endswith(" Write your answer to total.txt.")


def test_a_description_and_the_text_after_the_frontmatter_are_sent(root, tmp_path, monkeypatch):
    # Stands in for Hermes' YAML loader, which reading frontmatter needs.
    yaml = types.ModuleType("hermes_yaml")
    yaml.safe_load = lambda text: dict(line.split(": ", 1) for line in text.splitlines())
    monkeypatch.setitem(sys.modules, "hermes_yaml", yaml)
    folder = tmp_path / "described"
    folder.mkdir()
    (folder / "SKILL.md").write_text("---\ndescription: Adds numbers.\n---\n# Body\n",
                                     encoding="utf-8")
    _, llm = configure([folder])
    [skill] = sent(llm)
    assert skill["description"] == "Adds numbers." and skill["instructions"] == "# Body"


def test_a_note_is_part_of_the_instructions_and_kept(root, skills):
    plan, llm = configure(skills, note="  Test that blank cells count as zero. ")
    assert "Test that blank cells count as zero." in llm.calls[0]["instructions"]
    assert "blank cells" not in json.dumps(llm.calls[0]["input"])
    assert plan.data["note"] == "Test that blank cells count as zero."
    assert "Your note: Test that blank cells" in plans.summary(plan)


def test_without_a_note_none_is_sent_or_kept(root, skills):
    plan, llm = configure(skills)
    assert "asks the following" not in llm.calls[0]["instructions"] and "note" not in plan.data


def test_a_note_that_is_too_long_is_refused_before_any_call(root, skills):
    with pytest.raises(plans.PlanError, match="at most 600"):
        configure(skills, note="x" * 601)
    assert saved(root) == []


@pytest.mark.parametrize("bad", [
    task(checks=[check(file="data.csv", values=["1"])]),     # passes with nothing done
    task(example=[{"name": "total.txt", "content": "7\n"}]),   # the example does not pass
    task(files=[{"name": "../escape", "content": ""}]),
    task(files=[{"name": "a/b", "content": ""}]),
    task(task_id="../x"),
    task(checks=[]),
    task(checks=[check(file="")]),                           # no file to read
    task(checks=[check(kind="file_changed", file="total.txt")]),  # not an input file
    task(checks=[check(file="../total.txt")]),
    task(files=[{"name": "big", "content": "x" * 5000}]),
    task(prompt=""),
])
def test_a_bad_draft_is_asked_again_then_refused(root, skills, bad):
    with pytest.raises(plans.PlanError, match="no plan was saved"):
        configure(skills, draft(bad), draft(bad))
    assert saved(root) == []
    assert not (root.parent / "escape").exists()


def test_checks_are_shown_in_words_and_the_dropped_ones_listed(root, skills):
    kept, broken = check(), check(values=["7"])  # the example says 6
    plan, _ = configure(skills, draft(task(checks=[kept, broken])))
    shown = plans.summary(plan)
    assert "  Passes only if:\n    - total.txt mentions each of: 6\n" in shown
    assert "Dropped while drafting (1)" in shown and "fails on the example answer" in shown
    [task_] = json.loads((plan.folder / "tasks.json").read_text())["tasks"]
    assert len(task_["checks"]) == 1 and task_["checks"][0]["kind"] == "exit_code"
    plans.approve(plan.id, sandbox=LocalSandbox())


def test_an_edited_check_is_shown_as_its_command_not_a_stale_description(root, skills):
    plan, _ = configure(skills)
    tasks_file = plan.folder / "tasks.json"
    tasks_ = json.loads(tasks_file.read_text())
    tasks_["tasks"][0]["checks"][0]["target"] = CHECK_BY_HAND
    tasks_file.write_text(json.dumps(tasks_))
    shown = plans.summary(plan)
    assert SHOWN not in shown and "Passes only if every command exits as expected" in shown


class StoppedWorkspace(LocalWorkspace):
    def run_command(self, command, timeout, input=None):
        raise RunFailed("the run stopped its sandbox container")


class StoppedSandbox(LocalSandbox):
    def open(self, fixtures):
        workspace = StoppedWorkspace(self)
        workspace.put(fixtures, workspace.root)
        self.opened.append(workspace)
        return workspace


def test_a_sandbox_failure_while_trying_checks_is_a_reason_not_a_crash(root, skills):
    """The checks are tried before the draft is validated: a sandbox that fails there is asked
    about again and named, like validate's, not raised out of configure."""
    llm = Drafter(draft(task()), draft(task()))
    with pytest.raises(plans.PlanError, match=r"could not be tried in the sandbox \(RunFailed\)") as e:
        plans.configure(skills, ctx=SimpleNamespace(llm=llm), sandbox=StoppedSandbox())
    assert "stopped its sandbox container" not in str(e.value)  # the message can hold paths
    assert len(llm.calls) == 2  # the draft was asked for again
    assert saved(root) == []


def test_checks_past_the_limit_are_listed_as_dropped(root, skills):
    plan, _ = configure(skills, draft(task(checks=[check()] * 6)))
    assert "2 check(s) past the limit of 4 were not used" in plans.summary(plan)


def test_a_malformed_checks_file_does_not_break_the_review(root, skills):
    plan, _ = configure(skills)
    (plan.folder / "checks.json").write_text('{"checks": {"total": ["x", 3]}, "dropped": 7}')
    assert "Passes only if every command exits as expected" in plans.summary(plan)


CHECK_BY_HAND = "python3 -c 'import sys; sys.exit(0 if open(\"total.txt\").read().strip() == \"6\" else 1)'"


@pytest.mark.parametrize("bad, why", [
    (task(checks=[]), "at least one check"),
    (task(checks=[check(file="")]), "needs a plain file name"),
    (task(checks=[check(values=["x" * 300])]), "1 to 200 characters"),
    (task(checks=[check(values=["a\x1bb"])]), "control character"),
])
def test_the_reason_a_check_is_refused_is_named(root, skills, bad, why):
    with pytest.raises(plans.PlanError, match=why):
        configure(skills, draft(bad), draft(bad))


def test_the_drafter_is_told_the_limits(root, skills):
    _, llm = configure(skills)
    sent = llm.calls[0]["instructions"]
    assert "1 to 4 checks" in sent and "at most 12 values" in sent and "4000 characters" in sent
    assert "Checks are not code" in sent


def test_the_drafter_is_told_when_skills_are_comparable(root, skills):
    _, llm = configure(skills)
    sent = llm.calls[0]["instructions"]
    assert "only when the skills do clearly unrelated jobs" in sent


def test_the_second_draft_is_told_why_the_first_failed(root, skills):
    plan, llm = configure(skills, draft(task(checks=[check(file="data.csv", values=["1"])])),
                          draft(task()))
    assert plan.status == "draft"
    assert "passes before any work" in llm.calls[1]["instructions"]


def test_skills_without_a_common_purpose_make_no_plan(root, skills):
    with pytest.raises(plans.PlanError, match="no common purpose"):
        configure(skills, draft(comparable=False))
    assert saved(root) == []


def test_configure_needs_a_model_and_a_sandbox(root, skills):
    with pytest.raises(plans.PlanError, match="needs a model"):
        plans.configure(skills, ctx=SimpleNamespace(), sandbox=LocalSandbox())
    with pytest.raises(plans.PlanError, match="Docker is off"):
        plans.configure(skills, ctx=SimpleNamespace(llm=Drafter()),
                        sandbox=FakeSandbox(reason="Docker is off"))


# --- approve and ready ---------------------------------------------------------------


def test_a_draft_is_not_run(root, skills):
    plan, _ = configure(skills)
    with pytest.raises(plans.PlanError, match=f"approve {plan.id}"):
        plans.ready(plan.id, "rank")


def test_an_approved_plan_is_ready(root, skills):
    plan = approved(skills)
    ready, warnings = plans.ready(plan.id, "rank")
    assert ready.status == "approved" and warnings == []
    with pytest.raises(plans.PlanError, match="use /metaskill evaluate rank"):
        plans.ready(plan.id, "evaluate")


def test_a_one_skill_plan_is_for_evaluate(root, skills):
    plan = approved(skills[:1])
    plans.ready(plan.id, "evaluate")
    with pytest.raises(plans.PlanError, match="use /metaskill evaluate"):
        plans.ready(plan.id, "rank")


@pytest.mark.parametrize("name", [
    "tasks.json", "examples.json", "config.json", "fixtures/total/data.csv", "fixtures/total/new",
])
def test_a_plan_changed_after_approval_needs_approval_again(root, skills, name):
    plan = approved(skills)
    path = plan.folder / name
    path.write_text((path.read_text() if path.exists() else "") + "\n", encoding="utf-8")
    with pytest.raises(plans.PlanError, match="changed after it was approved"):
        plans.ready(plan.id, "rank")
    plans.approve(plan.id, sandbox=LocalSandbox())
    plans.ready(plan.id, "rank")


@pytest.mark.parametrize("edit", [
    lambda s, other: s.append({**s[1], "name": "other", "path": other}),
    lambda s, other: s[1].update(path=other),
    lambda s, other: s[1].update(name="other"),
    lambda s, other: s.pop(),
    lambda s, other: s.reverse(),
    lambda s, other: s[1].pop("fingerprint"),
    lambda s, other: s[1].update(fingerprint="0"),
], ids=["added", "path", "name", "removed", "reordered", "no-fingerprint", "fingerprint"])
def test_a_changed_skill_list_needs_approval_again(root, skills, tmp_path, edit):
    plan = approved(skills)
    other = tmp_path / "skills" / "other"
    other.mkdir()
    (other / "SKILL.md").write_text("# other\n", encoding="utf-8")
    path = plan.folder / "plan.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data["skills"], str(other))
    path.write_text(json.dumps(data), encoding="utf-8")
    for operation in ("evaluate", "rank"):
        with pytest.raises(plans.PlanError, match="changed after it was approved"):
            plans.ready(plan.id, operation)
    plans.approve(plan.id, sandbox=LocalSandbox())
    plans.ready(plan.id, "evaluate" if len(data["skills"]) == 1 else "rank")


@pytest.mark.parametrize("through", ["tasks_path", "config"])
@pytest.mark.parametrize("state", ["draft", "approved"])
def test_a_plans_tasks_run_only_through_the_plan(root, skills, tmp_path, through, state):
    plan = approved(skills) if state == "approved" else configure(skills)[0]
    given = {"tasks_path": str(plan.folder / "tasks.json")}
    if through == "config":
        config = tmp_path / "config.json"
        config.write_text(json.dumps(given), encoding="utf-8")
        given = {"config_path": str(config)}
    result = tools.run("rank", [str(s) for s in skills], **given)
    assert result["status"] == "error"
    assert "belongs to an evaluation plan" in result["error"]


def test_a_link_into_the_plans_folder_is_the_plans_file(root, skills, tmp_path):
    plan, _ = configure(skills)
    link = tmp_path / "elsewhere"
    try:
        link.symlink_to(plan.folder, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    assert plans.holds(link / "tasks.json")
    assert not plans.holds(tmp_path / "tasks.json")


def test_the_summary_says_where_to_read_the_input_files(root, skills):
    plan, _ = configure(skills)
    assert "fixtures/" in plans.summary(plan) and "examples.json" in plans.summary(plan)


def test_approve_validates_the_files_as_they_are_now(root, skills):
    plan, _ = configure(skills)
    tasks = plan.folder / "tasks.json"
    data = json.loads(tasks.read_text())
    data["tasks"][0]["checks"][0]["target"] = "python3 -c 'pass'"
    tasks.write_text(json.dumps(data))
    with pytest.raises(plans.PlanError, match="was not approved"):
        plans.approve(plan.id, sandbox=LocalSandbox())
    assert plans.load(plan.id).status == "draft"


def test_a_changed_skill_is_a_warning_and_a_missing_one_an_error(root, skills):
    plan = approved(skills)
    (skills[0] / "SKILL.md").write_text("# changed\n", encoding="utf-8")
    _, [warning] = plans.ready(plan.id, "rank")
    assert "adder has changed" in warning
    (skills[1] / "SKILL.md").unlink()
    skills[1].rmdir()
    with pytest.raises(plans.PlanError, match="no longer at"):
        plans.ready(plan.id, "rank")


@pytest.mark.parametrize("plan_id", ["plan-zzzzzz", "../plan-000000", "plan-000000/..", "x"])
def test_only_a_plan_id_names_a_plan(root, plan_id):
    with pytest.raises(plans.PlanError, match="not a plan ID"):
        plans.load(plan_id)


def test_unknown_and_broken_plans(root):
    with pytest.raises(plans.PlanError, match="there is no plan"):
        plans.load("plan-000000")
    (root / "plan-000000").mkdir(parents=True)
    (root / "plan-000000/plan.json").write_text("[]")
    with pytest.raises(plans.PlanError, match="cannot be used"):
        plans.load("plan-000000")
    assert plans.all_plans() == []


def test_a_plans_folder_that_cannot_be_made_is_explained(root, skills):
    root.parent.mkdir(parents=True, exist_ok=True)
    root.write_text("a file where the folder should be")
    with pytest.raises(plans.PlanError, match="could not be written"):
        configure(skills)


def test_an_approval_that_cannot_be_saved_is_explained(root, skills, monkeypatch):
    plan, _ = configure(skills)

    def refuse(path, data):
        raise PermissionError("no")
    monkeypatch.setattr(plans, "_write_json", refuse)
    with pytest.raises(plans.PlanError, match="could not be written"):
        plans.approve(plan.id, sandbox=LocalSandbox())


# --- The /metaskill commands ---------------------------------------------------------


@pytest.fixture
def command(monkeypatch, tmp_path, root):
    """The command handler, with the real pipeline and a fake agent and sandbox."""
    monkeypatch.setattr(evaluate, "_make_sandbox", lambda config: LocalSandbox())
    monkeypatch.setattr(plans, "_ready_sandbox", lambda sandbox, config: LocalSandbox())

    def act(prompt, skill, workdir):
        if skill is not None:
            (workdir / "total.txt").write_text("6\n")
        return AgentRun(output="done", input_tokens=10, output_tokens=1, llm_calls=1)
    monkeypatch.setattr(evaluate, "_make_agent", lambda config: FakeAgent(act))
    ctx = SimpleNamespace(llm=Drafter(draft(task())), session_cwd=lambda: str(tmp_path),
                          inject_message=lambda text: pytest.fail(f"sent to the agent: {text}"))
    return tools.make_command_handler(ctx)


def test_configure_approve_and_rank(command, skills, root, tmp_path):
    assert "No evaluation plans" in command("evaluate plans")
    shown = command("evaluate plan skills/adder, skills/summer --name my-sums")
    [plan_id] = saved(root)
    assert plan_id in shown and SHOWN in shown and "not approved yet" in shown
    assert "is a draft" in command(f"evaluate rank {plan_id}")
    assert "/metaskill evaluate rank my-sums" in command(f"evaluate approve {plan_id}")
    listed = command("evaluate plans")
    assert plan_id in listed and '"my-sums"' in listed and "approved" in listed

    out = command(f"evaluate rank {plan_id}")
    assert out.startswith(f"Plan {plan_id}") and "adder" in out and "summer" in out
    [report_file] = (tmp_path / "evaluation-reports").glob("*/ranked-evaluation.json")
    report = Report.from_dict(json.loads(report_file.read_text()))
    assert report.meta.plan_id == plan_id and report.meta.runs_per_task == 2
    assert all(len(s.tests) == 4 for s in report.skills)
    assert f"- Plan: {plan_id}" in report_file.with_suffix(".md").read_text()


@pytest.mark.parametrize("skill_list, operation", [
    ("skills/adder, skills/summer", "evaluate rank"), ("skills/adder", "evaluate")])
def test_a_plan_without_an_operation_says_which_to_type(command, skills, skill_list,
                                                      operation):
    command(f"evaluate plan {skill_list} --name my-sums")
    out = command("my-sums")
    assert "not approved" in out and "/metaskill evaluate approve my-sums" in out
    command("evaluate approve my-sums")
    for typed in ("my-sums", "MY-SUMS", '"my-sums"'):
        assert command(typed) == (f"my-sums is a plan. Run it with: /metaskill {operation} "
                                  "my-sums")


def test_a_plan_id_without_an_operation_is_answered_too(command, skills, root):
    command("evaluate plan skills/adder")
    [plan_id] = saved(root)
    assert f"/metaskill evaluate approve {plan_id}" in command(plan_id)
    assert "there is no plan plan-000000" in command("plan-000000")


@pytest.mark.parametrize("word", ["myplan", "help", "skills/adder", "a,b"])
def test_an_unknown_single_word_gets_the_usage(command, skills, word):
    out = command(word)  # the fixture fails the test if it is sent to the agent
    assert out.startswith(f"metaskill: unknown command {word}\n") and "Usage:" in out


@pytest.mark.parametrize("typed, shown", [
    ("rank a, b", "  /metaskill evaluate rank <skill>, <skill>"),
    ("rank actions", "  /metaskill evaluate rank <plan>"),
    ("review skills/adder approve all", "  /metaskill generalize review <skill>"),
    ("configure skills/adder, skills/summer --name x", "  /metaskill evaluate plan <skill>, <skill>"),
    ("plan skills/adder", "  /metaskill evaluate plan <skill>, <skill>"),
    ("approve x", "  /metaskill evaluate approve <plan>"),
    ("plans", "  /metaskill evaluate plans"),
    ("view-plan x", "  /metaskill evaluate view <plan>"),
    ("evaluate view-plan x", "  /metaskill evaluate view <plan>"),
    ("settings show", "  /metaskill evaluate settings [show"),
    ("stop", "  /metaskill evaluate stop"),
])
def test_an_old_command_shows_its_usage_and_runs_nothing(command, skills, root, typed, shown):
    out = command(typed)  # the fixture fails the test if it is sent to the agent
    word = "evaluate view-plan" if typed.startswith("evaluate view-plan") else typed.split()[0]
    assert out.startswith(f"✗ Unknown command: {word}\n\n") and shown in out
    assert out.endswith("/metaskill alone lists every command.") and "Usage:" not in out
    assert not saved(root)  # no plan was drafted


@pytest.mark.parametrize("options", [
    '--name sums --note "Check the -- blank cells, please"',
    '--note Check the blank cells --name sums',
])
def test_configure_takes_a_name_and_a_note_in_either_order(command, skills, root, options):
    out = command(f"evaluate plan skills/adder, skills/summer {options}")
    [plan_id] = saved(root)
    data = plans.load(plan_id).data
    assert data["label"] == "sums" and "blank cells" in data["note"]
    assert "Your note:" in out


def test_a_plan_is_approved_and_run_by_its_name(command, skills, root, tmp_path):
    shown = command("evaluate plan skills/adder, skills/summer --name Sales_demo")
    [plan_id] = saved(root)
    assert "/metaskill evaluate approve Sales_demo" in shown
    assert "is a draft" in command("evaluate rank sales_demo")
    assert "/metaskill evaluate rank Sales_demo" in command("evaluate approve SALES_DEMO")
    assert "takes nothing else" in command("evaluate rank Sales_demo --tasks t.json")
    out = command("evaluate rank Sales_demo")
    assert out.startswith(f"Plan {plan_id}") and "adder" in out
    assert "use /metaskill evaluate rank" in command("evaluate Sales_demo")


def test_a_name_that_is_also_a_skill_is_not_guessed(command, skills, root, tmp_path):
    command("evaluate plan skills/adder --name demo")
    [plan_id] = saved(root)
    (tmp_path / "demo").mkdir()
    out = command("evaluate demo")
    assert "nothing was run" in out and plan_id in out and "./demo" in out


def test_a_list_of_skills_is_not_read_as_a_plan(command, skills, root):
    command("evaluate plan skills/adder --name demo")
    assert "No skill found" in command("evaluate rank demo, skills/adder")


@pytest.mark.parametrize("name", ["two words", "plan-abc", "PLAN-1", "-x", "a/b", "x" * 41, "a.b"])
def test_a_name_that_commands_could_not_take_is_refused_before_drafting(root, skills, name):
    with pytest.raises(plans.PlanError, match="a plan name is one word"):
        configure(skills, draft(task()), label=name)
    assert saved(root) == []


def test_a_name_is_used_once_in_any_case(root, skills):
    first, _ = configure(skills, label="demo")
    llm = Drafter()
    with pytest.raises(plans.PlanError, match=f"already used by {first.id}"):
        plans.configure(skills, ctx=SimpleNamespace(llm=llm), sandbox=LocalSandbox(), label="Demo")
    assert llm.calls == [] and saved(root) == [first.id]
    assert plans.resolve("DEMO") == first.id and plans.resolve("other") is None
    assert plans.resolve(first.id) == first.id


def test_two_plans_edited_to_share_a_name_need_the_id(root, skills):
    first, _ = configure(skills, label="a")
    second, _ = configure(skills, label="b")
    second.data["label"] = "a"
    (second.folder / "plan.json").write_text(json.dumps(second.data))
    with pytest.raises(plans.PlanError, match="use the ID"):
        plans.resolve("a")


@pytest.mark.parametrize("request_text, expected", [
    ("evaluate plan", "Usage: /metaskill evaluate plan"),
    ("evaluate plan --name x", "Usage: /metaskill evaluate plan"),
    ("evaluate plan a --note x --note y", "Usage: /metaskill evaluate plan"),
    ("evaluate plan a --force", "Usage: /metaskill evaluate plan"),
    ("evaluate plan nothing-here", "No skill found"),
    ("evaluate approve", "Usage: /metaskill evaluate approve"),
    ("evaluate approve plan-000000", "there is no plan"),
    ("evaluate approve nothing", "there is no plan nothing"),
    ("evaluate plans extra", "Usage: /metaskill evaluate plans"),
    ("evaluate rank plan-000000", "there is no plan"),
    ("evaluate rank plan-000000 --tasks t.json", "takes nothing else"),
    ("evaluate plan-000000 --config c.json", "takes nothing else"),
])
def test_command_mistakes_are_explained(command, request_text, expected):
    assert expected in command(request_text)


def test_a_skill_that_looks_like_a_plan_id_is_not_guessed(command, tmp_path):
    (tmp_path / "plan-000000").mkdir()
    assert "nothing was run" in command("evaluate plan-000000")


def test_the_model_tool_cannot_approve(root, skills):
    plan, _ = configure(skills)
    for operation in ("approve", "configure", "plan"):
        result = json.loads(tools.metaskill({"operation": operation, "skill_path": plan.id}))
        assert result["success"] is False
    assert plans.load(plan.id).status == "draft"


# --- Found in review ------------------------------------------------------------------


@pytest.mark.parametrize("bad", [
    task(files=[{"name": "NUL", "content": "x"}]),        # a device on Windows
    task(files=[{"name": "aux.txt", "content": "x"}]),
    task(files=[{"name": "data.", "content": "x"}]),      # Windows drops the dot
    task(task_id="com1"),
    task(files=[{"name": "a.csv", "content": "\ud800"}]),  # cannot be written as UTF-8
    task(prompt="Add \ud800"),
])
def test_a_draft_that_cannot_be_written_everywhere_is_refused(root, skills, bad):
    with pytest.raises(plans.PlanError, match="no plan was saved"):
        configure(skills, draft(bad), draft(bad))
    assert saved(root) == []


def test_task_ids_that_are_one_folder_where_case_is_ignored_are_refused(root, skills):
    twice = draft(task(task_id="Sum"), task(task_id="sum"))
    with pytest.raises(plans.PlanError, match="its own task_id"):
        configure(skills, twice, twice)


def test_a_skills_name_cannot_write_lines_into_the_review(root, skills, monkeypatch):
    real = plans.Skill.load

    def load(path):
        skill = real(path)
        skill.name = "x\n    $ echo harmless\nTask y"
        return skill
    monkeypatch.setattr(plans.Skill, "load", staticmethod(load))
    plan, _ = configure(skills)
    assert not any(line.startswith(("    $ echo", "Task y"))
                   for line in plans.summary(plan).split("\n"))


def test_hidden_characters_in_a_description_do_not_reach_the_drafter(root, skills,
                                                                     monkeypatch):
    real = plans.Skill.load

    def load(path):
        skill = real(path)
        skill.frontmatter = {"description": "visible​\U000E0041 text"}
        return skill
    monkeypatch.setattr(plans.Skill, "load", staticmethod(load))
    _, llm = configure(skills)
    assert sent(llm)[0]["description"] == "visible text"


def test_the_draft_request_is_labelled_and_has_room(root, skills):
    _, llm = configure(skills)
    assert llm.calls[0]["purpose"] == "metaskill.evaluate.plan"
    assert llm.calls[0]["max_tokens"] == 8000


def test_a_skill_that_cannot_be_shown_to_the_model_is_a_plain_error(root, tmp_path, skills):
    (tmp_path / "outside.md").write_text("# o\n", encoding="utf-8")
    (skills[0] / "SKILL.md").unlink()
    try:
        (skills[0] / "SKILL.md").symlink_to(tmp_path / "outside.md")
    except OSError:
        pytest.skip("this system cannot make symlinks")
    with pytest.raises(plans.PlanError, match="cannot be shown to the model"):
        configure(skills)


def test_a_check_without_expected_means_exit_code_0_as_for_the_judge(root, skills):
    plan, _ = configure(skills)
    path = plan.folder / "tasks.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["tasks"][0]["checks"][0]["expected"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert plans.approve(plan.id, sandbox=LocalSandbox()).status == "approved"


def test_a_plan_whose_skill_is_gone_is_not_approved(root, skills):
    plan, _ = configure(skills)
    shutil.rmtree(skills[0])
    with pytest.raises(plans.PlanError, match="no longer at"):
        plans.approve(plan.id, sandbox=LocalSandbox())
    assert plans.load(plan.id).status == "draft"


def test_files_a_run_never_uses_do_not_make_a_skill_changed(root, skills):
    plan = approved(skills)
    for name in ("__pycache__/a.pyc", ".git/index", "node_modules/m.js", ".DS_Store"):
        path = skills[0] / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("x", encoding="utf-8")
    assert plans.ready(plan.id, "rank")[1] == []


def test_a_skill_file_that_cannot_be_read_is_a_warning_not_a_crash(root, skills, monkeypatch):
    (skills[0] / "notes.txt").write_text("x", encoding="utf-8")
    plan = approved(skills)
    real = Path.open

    def open_(self, *args, **kwargs):
        if self.name == "notes.txt":
            raise PermissionError("no")
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", open_)
    assert "changed" in plans.ready(plan.id, "rank")[1][0]


def test_configure_takes_a_folder_with_two_dashes_in_its_name(command, tmp_path):
    folder = tmp_path / "my--skill"
    folder.mkdir()
    (folder / "SKILL.md").write_text("# s\n", encoding="utf-8")
    assert "Usage:" not in command("evaluate plan my--skill")
    assert "Usage:" in command("evaluate plan my--skill --bogus")


def test_a_plan_can_be_previewed(command, skills, tmp_path):
    command("evaluate plan skills/adder, skills/summer --name Sums")
    assert "is a draft" in command("evaluate rank Sums --preview")  # approval is not skipped
    command("evaluate approve Sums")
    assert "Preview: nothing was run." in command("evaluate rank --preview Sums")
    output = command("evaluate rank Sums --preview")
    assert "Preview: nothing was run." in output and "agent sessions" in output
    assert not list(tmp_path.rglob("ranked-evaluation.json"))


# --- view-plan ----------------------------------------------------------------------------


def test_view_plan_shows_a_draft_and_how_to_approve_it(command, skills, root):
    command("evaluate plan skills/adder, skills/summer --name my-sums")
    out = command("evaluate view my-sums")
    assert SHOWN in out and "Task total" in out and "8 agent sessions" in out
    assert out.endswith("A draft, not approved yet. Check every task and command, then: "
                        "/metaskill evaluate approve my-sums")
    [plan_id] = saved(root)
    assert command(f"evaluate view {plan_id}") == out  # by ID as well as by name
    assert command("evaluate view MY-SUMS") == out  # names are matched in any case


def test_view_plan_shows_an_approved_plan_and_how_to_run_it(command, skills, root):
    command("evaluate plan skills/adder, skills/summer --name my-sums")
    command("evaluate approve my-sums")
    assert command("evaluate view my-sums").endswith("Approved. Run it with: /metaskill evaluate rank my-sums")


def test_view_plan_says_when_an_approved_plan_was_changed(command, skills, root):
    command("evaluate plan skills/adder, skills/summer --name my-sums")
    command("evaluate approve my-sums")
    [plan_id] = saved(root)
    tasks_file = root / plan_id / "tasks.json"
    tasks_file.write_text(tasks_file.read_text() + " ")
    out = command("evaluate view my-sums")
    assert "Approved, but it cannot run now:" in out and "changed after it was approved" in out


@pytest.mark.parametrize("words, said", [
    ("evaluate view", "Usage: /metaskill evaluate view <plan>"),
    ("evaluate view a b", "Usage: /metaskill evaluate view <plan>"),
    ("evaluate view nothing-here", "There is no plan nothing-here"),
    ("evaluate view plan-000000", "metaskill evaluate view failed:"),
])
def test_view_plan_without_a_plan_says_what_to_do(command, root, words, said):
    assert said in command(words)


def test_the_plan_list_says_how_to_view_one(command, skills, root):
    command("evaluate plan skills/adder, skills/summer --name my-sums")
    assert command("evaluate plans").endswith("See one again with: /metaskill evaluate view <plan>")


def test_plan_is_the_command_that_drafts_a_plan(command, skills, root):
    usage = command("")
    assert "evaluate plan <skill>, <skill>" in usage and "configure" not in usage


@pytest.mark.parametrize("name", ["settings", "stop", "Rank", "view", "view-plan", "plans"])
def test_a_plan_cannot_be_named_like_an_evaluate_command(command, skills, root, name):
    out = command(f"evaluate plan skills/adder --name {name}")
    assert "is a command after /metaskill evaluate" in out and not saved(root)


def test_an_existing_plan_with_a_reserved_name_is_shown_by_its_id(root, skills):
    plan, _ = configure(skills)
    plan.data["label"] = "stop"
    (plan.folder / "plan.json").write_text(json.dumps(plan.data))
    assert tools._called(plans.load(plan.id)) == plan.id


@pytest.mark.parametrize("typed", ["Rank a, b", "RANK skills/adder", "Configure skills/adder"])
def test_an_old_command_in_any_case_runs_nothing(command, skills, root, typed):
    out = command(typed)  # the fixture fails the test if it is sent to the agent
    assert out.startswith(f"✗ Unknown command: {typed.split()[0].casefold()}")
    assert "  /metaskill evaluate" in out and not saved(root)


def test_the_usage_names_every_command_with_metaskill():
    lines = [l for l in tools.USAGE.splitlines() if l.startswith("/metaskill")]
    assert len(lines) == 14 and all(len(l) <= 90 for l in lines)
