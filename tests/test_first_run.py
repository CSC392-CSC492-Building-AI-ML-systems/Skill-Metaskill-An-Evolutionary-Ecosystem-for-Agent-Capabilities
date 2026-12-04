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


def command(tmp_path, llm=object(), sent=None):
    """The /metaskill handler. `llm` stands for Hermes' model access, never called by a
    preview; what goes to the agent is added to `sent`."""
    def inject_message(message):
        if sent is None:
            raise AssertionError(f"sent to the agent: {message}")
        sent.append(message)
        return True

    ctx = SimpleNamespace(session_cwd=lambda: str(tmp_path), llm=llm,
                          inject_message=inject_message)
    return tools.make_command_handler(ctx)


# --- Skipped dimensions say what to do -----------------------------------------------------


def test_each_task_dimension_names_both_ways_to_give_tasks(tmp_path):
    result = evaluate_skill(make_skill(tmp_path, "s"), output_path=tmp_path / "out")
    path = next(p for p in result["artifacts"] if p.endswith(".json"))
    with open(path, encoding="utf-8") as f:
        dimensions = Report.from_dict(json.load(f)).skills[0].dimensions
    for dimension in (Dimension.QUALITY, Dimension.ROBUSTNESS, Dimension.EFFICIENCY):
        detail = dimensions[dimension].detail
        assert detail.startswith("needs task runs; no tasks were given")
        assert "--tasks <file>" in detail and "/metaskill evaluate plan <skill>" in detail


@pytest.mark.parametrize("option", ["--tasks <file>", "--config <file>", "--preview"])
def test_the_usage_shows_every_option_of_evaluate_and_rank(option):
    assert "/metaskill evaluate <skill>" in tools.USAGE
    assert "/metaskill evaluate rank <skill>, <skill>" in tools.USAGE
    options = " ".join(tools.USAGE.split("Options:", 1)[1].split())
    assert options.startswith("evaluate and evaluate rank take") and option in options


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
    # Relative to the session folder, as the reply prints paths.
    assert '--tasks "my demo/tasks.json"' in suggested and suggested.endswith("--preview")
    # The suggested command works as printed, spaces in the paths included.
    preview = command(tmp_path)(suggested.removeprefix("/metaskill "))
    assert preview.startswith("Preview of evaluate") and "Agent runs    12  (" in preview
    assert skill.is_dir()


def test_a_windows_path_is_shown_relative_to_the_session():
    text = tools._tidy(
        'with: /metaskill evaluate "\\tmp\\sess\\my demo\\skill" '
        '--tasks "\\tmp\\sess\\my demo\\tasks.json" --preview',
        "/tmp/sess")
    assert '--tasks "my demo/tasks.json"' in text and '"my demo/skill"' in text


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
    assert "task file beside" not in command(tmp_path)("evaluate rank demo/skill")


# --- Preview -------------------------------------------------------------------------------


def test_a_preview_counts_the_sessions_and_judge_calls_and_makes_nothing(tmp_path):
    skills = [make_skill(tmp_path / "skills", n) for n in ("one", "two")]
    tasks = write_tasks(tmp_path / "evals" / "tasks.json")
    config = tmp_path / "c.json"
    config.write_text(json.dumps({"runs_per_task": 4, "agent_model": "m",
                                  "safety_tier": "deep"}), encoding="utf-8")
    result = rank_skills(skills, tasks_path=tasks, config_path=config,
                         output_path=tmp_path / "out", preview=True,
                         ctx=SimpleNamespace(llm=object()))
    text = "\n".join(result["preview"])
    # 2 tasks x 4 runs x 2 variants x 2 skills; one LLM check x 4 x 2 x 2.
    assert "Agent runs    32  (2 tasks" in text and "about 16 calls" in text
    assert "Agent model   m · " in text and "deep safety tier" in text
    assert "· 16 at once" in text and "one, two" in text
    assert "artifacts" not in result and not (tmp_path / "out").exists()


def test_a_preview_without_tasks_says_what_would_be_skipped(tmp_path):
    make_skill(tmp_path, "s")
    output = command(tmp_path)("evaluate s --preview")
    assert "Quality, Robustness and Efficiency need tasks" in output
    assert output.startswith("Preview of evaluate s: nothing was run")
    assert "Tasks         none, so no agent runs" in output and "Clarity for each skill" in output
    assert "Saved" not in output and not (tmp_path / "evaluation-reports").exists()


@pytest.mark.parametrize("line", ["evaluate rank s, t --preview --tasks tasks.json",
                                  "evaluate rank s, t --tasks tasks.json --preview",
                                  "evaluate s --preview --tasks tasks.json"])
def test_preview_goes_anywhere_among_the_options(tmp_path, line):
    make_skill(tmp_path, "s")
    make_skill(tmp_path, "t")
    write_tasks(tmp_path / "tasks.json")
    assert "Agent runs" in command(tmp_path)(line)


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


@pytest.mark.parametrize("line", [
    "evaluate s --tasks tasks.json --tasks tasks.json --preview",
    "evaluate rank s --preview --tasks tasks.json --tasks tasks.json",
    "evaluate rank s --config c.json --config c.json --preview",
    "evaluate s --tasks tasks.json --tasks tasks.json --preview=yes",
    "evaluate s --preview=yes",
    "evaluate s \u2014preview",
    "evaluate rank s --tasks tasks.json --PREVIEW",
    "evaluate rank s --tasks tasks.json --tasks tasks.json --Preview",
    "evaluate rank s --tasks tasks.json --tasks tasks.json \u2014preview",
])
def test_a_preview_that_cannot_be_read_never_goes_to_the_agent(tmp_path, line):
    make_skill(tmp_path, "s")
    write_tasks(tmp_path / "tasks.json")
    sent = []
    output = command(tmp_path, sent=sent)(line)
    assert sent == [] and output.startswith("Nothing was run. To preview:")


@pytest.mark.parametrize("operation", ["evaluate", "evaluate rank"])
def test_a_preview_with_no_skill_asks_which(tmp_path, operation):
    assert f"metaskill {operation}: which skill?" in command(tmp_path)(f"{operation} --preview")


def test_preview_before_the_skill(tmp_path):
    make_skill(tmp_path, "s")
    assert command(tmp_path)("evaluate --preview s").startswith("Preview of evaluate s: nothing was run")


def test_task_files_beside_and_inside_a_skill_are_both_named(tmp_path):
    skill = make_skill(tmp_path / "demo", "skill")
    write_tasks(tmp_path / "demo" / "tasks.json")
    write_tasks(skill / "tasks.json")
    output = command(tmp_path)("evaluate demo/skill")
    assert "task file beside this skill" in output
    assert "inside this skill's folder, which cannot be used" in output


def test_the_ranking_names_the_task_dimensions_together(tmp_path):
    make_skill(tmp_path, "s")
    output = command(tmp_path, llm=None)("evaluate rank s")
    assert "Not scored  Quality, Robustness and Efficiency need tasks." in output
    assert output.count("/metaskill evaluate plan") == 1  # said once, not per dimension


def test_a_preview_without_a_judge_says_what_would_not_run(tmp_path):
    make_skill(tmp_path, "s")
    write_tasks(tmp_path / "tasks.json")
    config = tmp_path / "c.json"
    config.write_text('{"safety_tier": "deep"}', encoding="utf-8")
    output = command(tmp_path, llm=None)("evaluate s --tasks tasks.json --config c.json --preview")
    # One of the two tasks has an LLM check: 1 task x 3 runs x 2 variants.
    assert "Not run       1 task with LLM checks" in output and "Agent runs    6  (" in output
    assert "LLM checks" not in output.split("Judge", 1)[1] and "Clarity would be skipped" in output
    assert "without its LLM review" in output


def test_a_linked_folder_beside_the_skill_counts_as_another(tmp_path):
    skill = make_skill(tmp_path / "demo", "skill")
    write_tasks(tmp_path / "demo" / "tasks.json")
    other = make_skill(tmp_path / "elsewhere", "other")
    try:
        (tmp_path / "demo" / "linked").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    assert find_task_file(skill) == (None, None)


def test_a_skill_with_preview_in_its_folder_name_is_still_evaluated(tmp_path):
    make_skill(tmp_path / "site--preview", "s")
    output = command(tmp_path, llm=None)("evaluate site--preview/s")
    assert output.startswith("✓ Evaluated s")


def test_a_preview_where_no_task_would_run_says_only_that(tmp_path):
    make_skill(tmp_path, "s")
    write_tasks(tmp_path / "tasks.json", {"tasks": [TASKS["tasks"][0]]})  # has an LLM check
    output = command(tmp_path, llm=None)("evaluate s --tasks tasks.json --preview")
    assert "Agent runs    none: no task would run" in output
    for absent in ("Agent runs    0", "Agent model", "at once", "Docker"):
        assert absent not in output
