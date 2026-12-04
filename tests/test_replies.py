"""The reply layout's edge cases: the review of #130's nits (3 Dec 2026)."""

import inspect
import os

import tools


def row(name, rank=None, overall=None, notes=(), **scores):
    found = {"Quality": None, "Robustness": None, "Clarity": None, "Config Cleanliness": None,
             "Efficiency": None, "Safety": None, **scores}
    return {"rank": rank, "name": name, "overall": overall, "scores": found, "passed": 0,
            "runs": 0, "baseline_passed": 0, "baseline_runs": 0, "lift": None,
            "notes": list(notes)}


def reply(rows, tasks_ran=False, recommendation="", skill=None, **result):
    data = {"rows": rows, "notes": [], "recommendation": recommendation,
            "tasks_ran": tasks_ran, "every_run_failed": False}
    return tools._summary({"status": "ok", "operation": "rank", "ranking": data,
                           "artifacts": [], **result}, cwd=os.getcwd(), skill=skill)


def test_a_table_with_no_scores_says_so():
    out = reply([row("maps", notes=["Not ranked: no score for safety (error: scanner failed)."])])
    assert "No dimension has a score: the notes say why." in out
    assert "\n\n\n" not in out  # no blank table


def test_draft_some_uses_the_skill_as_typed():
    out = reply([row("skill", Safety=1.0)], skill="my demo/skill")
    assert '/metaskill evaluate plan "my demo/skill"' in out


def test_the_recommendation_command_uses_the_skills_as_typed():
    text = "None yet: an overall score needs tasks. Draft some with /metaskill evaluate plan a, b"
    out = reply([row("a", Safety=1.0), row("b", Safety=1.0)], recommendation=text,
                skill="skills/a, skills/b")
    assert "/metaskill evaluate plan skills/a, skills/b" in " ".join(out.split())


def test_could_not_evaluate_keeps_what_is_missing_and_the_time():
    out = tools._summary({
        "status": "error", "operation": "evaluate", "error": "no skill could be evaluated",
        "warnings": ["x could not be evaluated: ImportError"], "elapsed_seconds": 1.5,
        "dependencies": [{"package": "Docker", "install_command": "", "install_url": "",
                          "reason": "start it", "installed": True}]}, cwd=os.getcwd())
    assert out.startswith("✗ Could not evaluate x (ImportError)\n")
    assert "Not running or not reachable: Docker (start it)" in out and "Took 1.5s" in out


def test_the_marks_are_described_together():
    assert "⚠ done but with problems" in inspect.getsource(tools)
