"""What a first-time user is told (MET-71, issue 55): the ways out of a skipped dimension,
the task file a skill has beside it, and what a call would run before it runs. No Docker,
no model."""

import json
from types import SimpleNamespace

import pytest

import metaskill.evaluate as evaluate
import tools
from metaskill.evaluate import evaluate_skill, rank_skills
from metaskill.evaluate.first_run import find_task_file
from metaskill.evaluate.models import Dimension, Report

TASKS = {"tasks": [
    {"task_id": "a", "description": "d", "prompt": "p",
     "checks": [{"judge": "deterministic", "kind": "exit_code", "target": "true",
                 "expected": "0"},
                {"judge": "llm", "checklist": ["is polite"]}]},
    {"task_id": "b", "description": "d", "prompt": "p",
     "checks": [{"judge": "deterministic", "kind": "file_exists", "target": "out.txt"}]},
]}


@pytest.fixture(autouse=True)
def nothing_runs(monkeypatch):
    """A preview or a hint must make no agent or sandbox."""
    def fail(*args, **kwargs):
        raise AssertionError("nothing may run")

    monkeypatch.setattr(evaluate, "_make_agent", fail)
    monkeypatch.setattr(evaluate, "_make_sandbox", fail)


def make_skill(folder, name):
    skill = folder / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")
    return skill


def write_tasks(path, data=TASKS):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def command(tmp_path):
    ctx = SimpleNamespace(session_cwd=lambda: str(tmp_path), llm=None)
    return tools.make_command_handler(ctx)


# --- Skipped dimensions say what to do -----------------------------------------------------


def test_each_task_dimension_names_both_ways_to_give_tasks(tmp_path):
    result = evaluate_skill(make_skill(tmp_path, "s"), output_path=tmp_path / "out")
    path = next(p for p in result["artifacts"] if p.endswith(".json"))
    with open(path, encoding="utf-8") as f:
        dimensions = Report.from_dict(json.load(f)).skills[0].dimensions
    for dimension in (Dimension.QUALITY, Dimension.ROBUSTNESS, Dimension.EFFICIENCY):
        detail = dimensions[dimension].detail
        assert detail.startswith(f"{dimension.value} needs task runs; no tasks were given")
        assert "--tasks <file>" in detail and "/metaskill configure <skill>" in detail


@pytest.mark.parametrize("option", ["--tasks <file>", "--config <file>", "--preview"])
@pytest.mark.parametrize("operation", ["evaluate <skill>", "rank <skill>, <skill>"])
def test_the_usage_shows_every_option_of_evaluate_and_rank(operation, option):
    usage = tools.USAGE.split("\n")[0]
    start = usage.index(operation)
    assert option in usage[start:usage.index("|", start)]


# --- The task file beside a skill ----------------------------------------------------------


@pytest.mark.parametrize("name", ["tasks.json", "evals/tasks.json"])
def test_a_task_file_beside_the_only_skill_is_found(tmp_path, name):
    skill = make_skill(tmp_path / "demo", "skill")
    file = write_tasks(tmp_path / "demo" / name)
    assert find_task_file(skill) == (file.resolve(), None)


def test_none_is_picked_beside_several_skills(tmp_path):
    skill = make_skill(tmp_path / "skills", "one")
    make_skill(tmp_path / "skills", "two")
    write_tasks(tmp_path / "skills" / "tasks.json")
    assert find_task_file(skill) == (None, None)


def test_none_is_picked_from_a_folder_that_is_itself_a_skill(tmp_path):
    outer = make_skill(tmp_path, "outer")
    inner = make_skill(outer, "inner")
    write_tasks(outer / "tasks.json")
    assert find_task_file(inner)[0] is None


@pytest.mark.parametrize("content", ["not json", '{"version": "2.0.0", "tasks": [{"label": "x"}]}',
                                     '{"tasks": []}'])
def test_a_file_that_is_not_a_task_file_is_not_offered(tmp_path, content):
    skill = make_skill(tmp_path / "demo", "skill")
    (tmp_path / "demo" / "tasks.json").write_text(content, encoding="utf-8")
    assert find_task_file(skill) == (None, None)


def test_a_task_file_whose_fixtures_are_in_the_skill_is_not_offered(tmp_path):
    skill = make_skill(tmp_path / "demo", "skill")
    data = json.loads(json.dumps(TASKS))
    data["tasks"][0]["fixtures"] = ["skill/SKILL.md"]
    write_tasks(tmp_path / "demo" / "tasks.json", data)
    assert find_task_file(skill) == (None, None)


def test_a_plans_task_file_is_not_offered(tmp_path, monkeypatch):
    from metaskill.evaluate import plans

    skill = make_skill(tmp_path / "demo", "skill")
    write_tasks(tmp_path / "demo" / "tasks.json")
    monkeypatch.setattr(plans, "holds", lambda path: True)
    assert find_task_file(skill) == (None, None)


def test_evaluate_names_the_file_with_a_preview_command_and_runs_nothing(tmp_path):
    skill = make_skill(tmp_path / "my demo", "skill")
    file = write_tasks(tmp_path / "my demo" / "tasks.json")
    output = command(tmp_path)('evaluate "my demo/skill"')
    assert "There is a task file beside this skill, which was not run" in output
    suggested = output.split("with: ", 1)[1].split("\n")[0]
    assert str(file.resolve()) in suggested and suggested.endswith("--preview")
    # The suggested command works as printed, spaces in the paths included.
    preview = command(tmp_path)(suggested.removeprefix("/metaskill "))
    assert preview.startswith("Preview: nothing was run.") and "12 agent sessions" in preview
    assert skill.is_dir()


def test_the_tool_gets_the_hint_too_for_a_skill_md(tmp_path):
    skill = make_skill(tmp_path / "demo", "skill")
    write_tasks(tmp_path / "demo" / "tasks.json")
    result = tools.run("evaluate", str(skill / "SKILL.md"),
                       output_path=str(tmp_path / "out"))
    assert len(result["hints"]) == 1 and "tasks.json" in result["hints"][0]


def test_a_task_file_inside_the_skill_is_named_as_one_to_move(tmp_path):
    skill = make_skill(tmp_path, "s")
    write_tasks(skill / "tasks.json")
    output = command(tmp_path)("evaluate s")
    assert "inside this skill's folder, which cannot be used" in output
    assert "Move it outside" in output


def test_no_hint_without_a_task_file_or_for_rank(tmp_path):
    make_skill(tmp_path / "demo", "skill")
    assert "task file beside" not in command(tmp_path)("evaluate demo/skill")
    write_tasks(tmp_path / "demo" / "tasks.json")
    assert "task file beside" not in command(tmp_path)("rank demo/skill")


# --- Preview -------------------------------------------------------------------------------


def test_a_preview_counts_the_sessions_and_judge_calls_and_makes_nothing(tmp_path):
    skills = [make_skill(tmp_path / "skills", n) for n in ("one", "two")]
    tasks = write_tasks(tmp_path / "evals" / "tasks.json")
    config = tmp_path / "c.json"
    config.write_text(json.dumps({"runs_per_task": 4, "agent_model": "m",
                                  "safety_tier": "deep"}), encoding="utf-8")
    result = rank_skills(skills, tasks_path=tasks, config_path=config,
                         output_path=tmp_path / "out", preview=True)
    text = "\n".join(result["preview"])
    # 2 tasks x 4 runs x 2 variants x 2 skills; one LLM check x 4 x 2 x 2.
    assert "32 agent sessions" in text and "16 judge calls" in text
    assert "Agent model: m." in text and "deep safety tier" in text
    assert "Up to 16 session(s) at once" in text and "one, two" in text
    assert "artifacts" not in result and not (tmp_path / "out").exists()


def test_a_preview_without_tasks_says_what_would_be_skipped(tmp_path):
    make_skill(tmp_path, "s")
    output = command(tmp_path)("evaluate s --preview")
    assert output.startswith("Preview: nothing was run.")
    assert "No task file: no agent sessions" in output and "Clarity asks the judge" in output
    assert "Saved" not in output and not (tmp_path / "evaluation-reports").exists()


@pytest.mark.parametrize("line", ["rank s, t --preview --tasks tasks.json",
                                  "rank s, t --tasks tasks.json --preview",
                                  "evaluate s --preview --tasks tasks.json"])
def test_preview_goes_anywhere_among_the_options(tmp_path, line):
    make_skill(tmp_path, "s")
    make_skill(tmp_path, "t")
    write_tasks(tmp_path / "tasks.json")
    assert "agent sessions" in command(tmp_path)(line)


def test_a_preview_refuses_what_a_run_would_refuse(tmp_path):
    skill = make_skill(tmp_path, "s")
    inside = write_tasks(skill / "tasks.json")
    result = evaluate_skill(skill, tasks_path=inside, preview=True)
    assert result["status"] == "error" and "outside every evaluated skill" in result["error"]
    config = tmp_path / "c.json"
    config.write_text('{"runs_per_task": 0}', encoding="utf-8")
    result = evaluate_skill(skill, config_path=config, preview=True)
    assert result["status"] == "error" and "runs_per_task" in result["error"]
    result = evaluate_skill(tmp_path / "nothing", preview=True)
    assert result["status"] == "error"


def test_the_quality_pilot_has_no_preview(tmp_path):
    make_skill(tmp_path, "s")
    output = command(tmp_path)("evaluate s --quality-pilot --preview")
    assert output == "The Quality pilot has no preview; omit --preview."
