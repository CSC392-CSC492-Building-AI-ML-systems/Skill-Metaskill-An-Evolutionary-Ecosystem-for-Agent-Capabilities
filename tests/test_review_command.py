"""/metaskill review: decide what generalize left for review, then generalize again."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import tools

SKILL = """---
name: demo
description: Posts the build status.
---

# Build status

Send the summary to dana.whitfield@northwind-robotics.io.
Check the dashboard on grafana.northwind.internal first.
Then post the status in #nwr-releases.
"""


@pytest.fixture
def session(tmp_path, monkeypatch):
    folder = tmp_path / "skills" / "demo"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(SKILL, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def handler(session, ask=None):
    ctx = SimpleNamespace(session_cwd=lambda: str(session))
    if ask is not None:
        ctx.ask_choice = ask
    return tools.make_command_handler(ctx)


def generalized(session):
    out = handler(session)("generalize skills/demo")
    assert "Unresolved: 2" in out  # the internal host and the channel
    return session / "metaskill-output" / "demo-template"


def reviewed(session, name="demo-reviewed"):
    folder = session / "metaskill-output" / name
    report = json.loads((folder / "findings.json").read_text(encoding="utf-8"))
    return folder, [f for f in report["findings"] if f["status"] == "review"]


def test_without_decisions_it_lists_the_items_without_their_values(session):
    generalized(session)
    out = handler(session)("review skills/demo")
    assert "  1. SKILL.md:" in out and "  2. SKILL.md:" in out
    assert "/metaskill review skills/demo approve all" in out
    assert "grafana.northwind.internal" not in out and "nwr-releases" not in out
    assert not (session / "metaskill-output" / "demo-reviewed").exists()  # nothing ran


def test_approve_all_generalizes_again_with_every_item_replaced(session):
    generalized(session)
    out = handler(session)("review skills/demo approve all")
    assert out.startswith("Approved 2, skipped 0; 0 left undecided.")
    assert "Next: /metaskill personalize" in out and "demo-reviewed" in out
    folder, left = reviewed(session)
    assert left == []
    text = (folder / "generalized-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "grafana.northwind.internal" not in text and "nwr-releases" not in text
    decisions = json.loads((session / "metaskill-output/demo-template/decisions.json").read_text())
    assert set(decisions.values()) == {"approve"}


def test_items_can_be_decided_one_by_one(session):
    generalized(session)
    out = handler(session)("review skills/demo approve 1 skip 2")
    assert out.startswith("Approved 1, skipped 1;")
    folder, _ = reviewed(session)
    text = (folder / "generalized-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "grafana.northwind.internal" not in text and "#nwr-releases" in text


def test_a_later_decision_overrides_all(session):
    generalized(session)
    assert handler(session)("review skills/demo approve all skip 2").startswith("Approved 1, skipped 1;")


def test_a_second_review_does_not_overwrite_the_first(session):
    generalized(session)
    handler(session)("review skills/demo approve all")
    out = handler(session)("review skills/demo skip all")
    assert "demo-reviewed-2" in out and (session / "metaskill-output" / "demo-reviewed").is_dir()


def test_hermes_asks_about_each_item_when_it_can(session):
    generalized(session)
    asked = []

    def ask(question, choices):
        asked.append(question)
        return ["skip", "approve"][len(asked) - 1]
    out = handler(session, ask)("review skills/demo")
    assert len(asked) == 2 and "Item 1 of 2" in asked[0] and "grafana" not in asked[0]
    assert out.startswith("Approved 1, skipped 1;")


@pytest.mark.parametrize("answers, start", [
    (["rest"], "Approved 2, skipped 0;"),
    (["approve", "stop"], "Approved 1, skipped 0; 1 left undecided."),
])
def test_asking_can_approve_the_rest_or_stop(session, answers, start):
    generalized(session)
    replies = iter(answers)
    assert handler(session, lambda q, c: next(replies))("review skills/demo").startswith(start)


def test_when_the_first_question_gets_no_answer_it_lists_instead(session):
    generalized(session)
    out = handler(session, lambda q, c: None)("review skills/demo")
    assert "Left for review in" in out and "approve 1,3 skip 2" in out


@pytest.mark.parametrize("words, why", [
    ("approve 3", "'3' is not an item number (1 to 2)"),
    ("approve x", "'x' is not an item number"),
    ("approve", "Name the items"),
])
def test_unreadable_decisions_are_explained_and_nothing_runs(session, words, why):
    generalized(session)
    out = handler(session)(f"review skills/demo {words}")
    assert why in out and "Usage: /metaskill review" in out
    assert not (session / "metaskill-output" / "demo-reviewed").exists()


def test_review_before_generalize_says_what_to_run(session):
    out = handler(session)("review skills/demo")
    assert "Run /metaskill generalize skills/demo first" in out


def test_from_names_another_generalize_output(session):
    handler(session)("generalize skills/demo --output elsewhere/template")
    out = handler(session)("review skills/demo --from elsewhere/template approve all")
    assert out.startswith("Approved 2,") and (session / "elsewhere" / "demo-reviewed").is_dir()


def test_a_skill_with_nothing_to_review(session):
    (session / "skills" / "demo" / "SKILL.md").write_text(
        "---\nname: demo\ndescription: d\n---\n\nCount the words.\n", encoding="utf-8")
    handler(session)("generalize skills/demo")
    assert "Nothing in" in handler(session)("review skills/demo")


def test_review_alone_shows_how_to_use_it(session):
    assert handler(session)("review").startswith("Usage: /metaskill review")
