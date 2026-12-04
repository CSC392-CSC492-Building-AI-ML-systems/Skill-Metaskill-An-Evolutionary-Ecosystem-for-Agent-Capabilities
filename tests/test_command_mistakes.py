"""Commands typed slightly wrong, and running a command twice (review of main, 3 Dec 2026)."""

import json
import os
from types import SimpleNamespace

import pytest

import tools

SKILL = """---
name: demo
description: Posts the build status.
---

# Build status

Send the summary to dana.whitfield@northwind-robotics.io.
Use the key sk-proj-4f8a9b2c7d1e6f3a5b8c9d0e1f2a3b4c to call the API.
"""


@pytest.fixture
def session(tmp_path, monkeypatch):
    folder = tmp_path / "skills" / "demo"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(SKILL, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def handler(session, injected=None):
    def inject(text, **kwargs):
        if injected is None:
            pytest.fail(f"sent to the agent: {text}")
        injected.append(text)
        return True
    ctx = SimpleNamespace(session_cwd=lambda: str(session), inject_message=inject)
    return tools.make_command_handler(ctx)


# --- a command with an option it does not take never reaches the agent ----------------------


@pytest.mark.parametrize("typed, usage", [
    ("evaluate rank a, b --decisions d.json", "/metaskill evaluate rank <skill>, <skill>"),
    ("generalize skills/demo --tasks t.json", "/metaskill generalize <skill>"),
    ("personalize x --decisions d.json", "/metaskill personalize <template>"),
    ("generalize skills/demo --output a --output b", "/metaskill generalize <skill>"),
])
def test_a_malformed_command_prints_its_usage(session, typed, usage):
    out = handler(session)(typed)  # fails the test if it reaches the agent
    assert out.startswith("✗ /metaskill ") and "Nothing was run." in out and usage in out


def test_other_requests_still_go_to_the_agent(session):
    sent = []
    handler(session, sent)("compare my two deploy skills")
    assert sent == ["Use the metaskill tool to: compare my two deploy skills"]


# --- any case ------------------------------------------------------------------------------


@pytest.mark.parametrize("typed", ["Generalize skills/demo", "GENERALIZE skills/demo"])
def test_a_command_is_read_in_any_case(session, typed):
    assert handler(session)(typed).startswith("✓ Generalized demo:")


def test_a_subcommand_is_read_in_any_case(session):
    out = handler(session)("Evaluate Plans")
    assert "evaluation plan" in out or out.startswith("No evaluation plans")


# --- --preview before rank -----------------------------------------------------------------


def test_preview_may_come_before_rank(session, monkeypatch):
    seen = {}

    def run(operation, target, **kwargs):
        seen.update(operation=operation, target=target, preview=kwargs.get("preview"))
        return {"status": "ok", "operation": operation, "preview": ["Skills        a, b"]}
    monkeypatch.setattr(tools, "run", run)
    for name in ("a", "b"):
        (session / name).mkdir()
        (session / name / "SKILL.md").write_text(SKILL, encoding="utf-8")
    out = handler(session)("evaluate --preview rank a, b")
    assert seen["operation"] == "rank" and seen["preview"] is True and len(seen["target"]) == 2
    assert out.startswith("Preview of evaluate rank a, b: nothing was run")


# --- running generalize and personalize again -----------------------------------------------


def test_generalizing_again_writes_the_next_free_folder(session):
    command = handler(session)
    command("generalize skills/demo")
    out = command("generalize skills/demo")
    assert out.startswith("✓ Generalized demo") and "metaskill-output/demo-template-2/" in out
    assert (session / "metaskill-output" / "demo-template" / "findings.json").is_file()


def test_personalizing_again_writes_the_next_free_folder(session):
    command = handler(session)
    command("generalize skills/demo")
    command("personalize metaskill-output/demo-template")
    config = session / "demo-config.json"
    fields = json.loads(config.read_text(encoding="utf-8"))
    config.write_text(json.dumps({k: ("a@b.io" if "email" in k else "tok-1") for k in fields}),
                      encoding="utf-8")
    command("personalize metaskill-output/demo-template --config demo-config.json")
    out = command("personalize metaskill-output/demo-template --config demo-config.json")
    assert out.startswith("✓ Personalized demo") and "demo-personalized-2/" in out


def test_a_named_output_that_exists_says_what_to_do(session):
    (session / "mine").mkdir()
    (session / "mine" / "file.txt").write_text("x", encoding="utf-8")
    out = handler(session)("generalize skills/demo --output mine")
    assert "mine already exists and is not empty" in out and "--output" in out


def test_a_reviewed_template_is_personalized_under_the_skills_name():
    assert tools.default_output_path("personalize", "metaskill-output/demo-reviewed-2") == \
        os.path.join("metaskill-output", "demo-personalized")
    assert tools.default_output_path("personalize", "out/demo-reviewed/generalized-skill") == \
        os.path.join("metaskill-output", "demo-personalized")


# --- the config to fill in, left empty ------------------------------------------------------


def test_an_empty_field_is_called_empty_not_missing(session):
    command = handler(session)
    command("generalize skills/demo")
    command("personalize metaskill-output/demo-template")  # every value ""
    out = command("personalize metaskill-output/demo-template --config demo-config.json")
    assert "is empty: put your value between its quotes" in out and "missing" not in out


# --- the usage ------------------------------------------------------------------------------


def test_the_usage_lists_quality_pilot_and_says_how_to_name_a_skill_like_a_command():
    assert "/metaskill quality-pilot " in tools.USAGE
    assert "needs a path: ./plans" in " ".join(tools.USAGE.split())
