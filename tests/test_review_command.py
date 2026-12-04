"""/metaskill generalize review: decide what generalize left for review, then generalize again."""

import json
import os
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
    assert "2 left for review" in out  # the internal host and the channel
    return session / "metaskill-output" / "demo-template"


def reviewed(session, name="demo-reviewed"):
    folder = session / "metaskill-output" / name
    report = json.loads((folder / "findings.json").read_text(encoding="utf-8"))
    return folder, [f for f in report["findings"] if f["status"] == "review"]


def test_without_decisions_it_lists_the_items_without_their_values(session):
    generalized(session)
    out = handler(session)("generalize review skills/demo")
    assert "  1. SKILL.md:" in out and "  2. SKILL.md:" in out
    assert "/metaskill generalize review skills/demo approve all" in out
    assert "grafana.northwind.internal" not in out and "nwr-releases" not in out
    assert not (session / "metaskill-output" / "demo-reviewed").exists()  # nothing ran


def test_approve_all_generalizes_again_with_every_item_replaced(session):
    generalized(session)
    out = handler(session)("generalize review skills/demo approve all")
    assert out.startswith("✓ Reviewed demo: 2 approved, 0 skipped, nothing left to decide")
    assert "Next\n  /metaskill personalize metaskill-output/demo-reviewed" in out
    folder, left = reviewed(session)
    assert left == []
    text = (folder / "generalized-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "grafana.northwind.internal" not in text and "nwr-releases" not in text
    # The decisions are kept with the output they made, not in the one reviewed.
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    assert set(decisions.values()) == {"approve"} and len(decisions) == 2
    assert not (session / "metaskill-output/demo-template/decisions.json").exists()


def test_items_can_be_decided_one_by_one(session):
    generalized(session)
    out = handler(session)("generalize review skills/demo approve 1 skip 2")
    assert out.startswith("✓ Reviewed demo: 1 approved, 1 skipped,")
    folder, _ = reviewed(session)
    text = (folder / "generalized-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "grafana.northwind.internal" not in text and "#nwr-releases" in text


def test_a_later_decision_overrides_all(session):
    generalized(session)
    assert handler(session)("generalize review skills/demo approve all skip 2").startswith(
        "✓ Reviewed demo: 1 approved, 1 skipped,")


def test_a_second_review_does_not_overwrite_the_first(session):
    generalized(session)
    handler(session)("generalize review skills/demo approve all")
    out = handler(session)("generalize review skills/demo skip all")
    assert "demo-reviewed-2" in out and (session / "metaskill-output" / "demo-reviewed").is_dir()


def test_reviewing_a_reviewed_output_keeps_its_decisions(session):
    generalized(session)
    handler(session)("generalize review skills/demo approve 1")
    out = handler(session)("generalize review skills/demo --from metaskill-output/demo-reviewed approve 1")
    assert out.startswith("✓ Reviewed demo: 1 approved, 0 skipped, nothing left to decide")
    assert "Kept 1 earlier decision from metaskill-output/demo-reviewed." in out
    folder, left = reviewed(session, "demo-reviewed-2")
    assert left == []  # the first approval was not undone
    text = (folder / "generalized-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "grafana.northwind.internal" not in text and "nwr-releases" not in text
    assert len(json.loads((folder / "decisions.json").read_text(encoding="utf-8"))) == 2


def test_a_skip_is_kept_too(session):
    generalized(session)
    handler(session)("generalize review skills/demo skip 1")
    handler(session)("generalize review skills/demo --from metaskill-output/demo-reviewed approve 1")
    folder, left = reviewed(session, "demo-reviewed-2")
    assert left == []
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    assert sorted(decisions.values()) == ["approve", "skip"]


def test_a_skill_changed_since_its_output_says_to_generalize_again(session):
    generalized(session)
    handler(session)("generalize review skills/demo approve 1")
    (session / "skills" / "demo" / "SKILL.md").write_text(
        SKILL.replace("Check the dashboard on grafana.northwind.internal first.\n", ""),
        encoding="utf-8")
    out = handler(session)("generalize review skills/demo --from metaskill-output/demo-reviewed approve all")
    assert "failed" in out and "run /metaskill generalize skills/demo again" in out


def test_hermes_asks_about_each_item_when_it_can(session):
    generalized(session)
    asked = []

    def ask(question, choices):
        asked.append(question)
        return ["skip", "approve"][len(asked) - 1]
    out = handler(session, ask)("generalize review skills/demo")
    assert len(asked) == 2 and "Item 1 of 2" in asked[0] and "grafana" not in asked[0]
    assert out.startswith("✓ Reviewed demo: 1 approved, 1 skipped,")


@pytest.mark.parametrize("answers, start", [
    (["rest"], "✓ Reviewed demo: 2 approved, 0 skipped, nothing left"),
    (["approve", "stop"], "✓ Reviewed demo: 1 approved, 0 skipped, 1 left to decide"),
])
def test_asking_can_approve_the_rest_or_stop(session, answers, start):
    generalized(session)
    replies = iter(answers)
    assert handler(session, lambda q, c: next(replies))("generalize review skills/demo").startswith(start)


def test_when_the_first_question_gets_no_answer_it_lists_instead(session):
    generalized(session)
    out = handler(session, lambda q, c: None)("generalize review skills/demo")
    assert out.startswith("2 items left for review in demo-template") and "approve 1 skip 2" in out


@pytest.mark.parametrize("words, why", [
    ("approve 3", "'3' is not an item number (1 to 2)"),
    ("approve x", "'x' is not an item number"),
    ("approve", "Name the items"),
])
def test_unreadable_decisions_are_explained_and_nothing_runs(session, words, why):
    generalized(session)
    out = handler(session)(f"generalize review skills/demo {words}")
    assert why in out and "Usage: /metaskill generalize review" in out
    assert not (session / "metaskill-output" / "demo-reviewed").exists()


def test_review_before_generalize_says_what_to_run(session):
    out = handler(session)("generalize review skills/demo")
    assert "Run /metaskill generalize skills/demo first" in out


def test_from_names_another_generalize_output(session):
    handler(session)("generalize skills/demo --output elsewhere/template")
    out = handler(session)("generalize review skills/demo --from elsewhere/template approve all")
    assert out.startswith("✓ Reviewed demo: 2 approved,") and (session / "elsewhere" / "demo-reviewed").is_dir()


def test_a_skill_with_nothing_to_review(session):
    (session / "skills" / "demo" / "SKILL.md").write_text(
        "---\nname: demo\ndescription: d\n---\n\nCount the words.\n", encoding="utf-8")
    handler(session)("generalize skills/demo")
    assert "Nothing in" in handler(session)("generalize review skills/demo")


def test_review_alone_shows_how_to_use_it(session):
    assert handler(session)("generalize review").startswith("Usage: /metaskill generalize review")


# --- personalize without --config: a config to fill in ----------------------------------------


def test_personalize_without_config_writes_one_to_fill_in(session):
    generalized(session)
    handler(session)("generalize review skills/demo approve all")
    out = handler(session)("personalize metaskill-output/demo-reviewed")
    written = session / "demo-config.json"
    fields = json.loads(written.read_text(encoding="utf-8"))
    assert fields and set(fields.values()) == {""}
    assert out.startswith(f"✓ Wrote demo-config.json: {len(fields)} fields to fill in")
    assert all(f"\n  {key} " in out for key in fields)
    assert out.endswith("/metaskill personalize metaskill-output/demo-reviewed --config demo-config.json")


def test_the_filled_config_personalizes_the_template(session):
    generalized(session)
    handler(session)("generalize review skills/demo approve all")
    handler(session)("personalize metaskill-output/demo-reviewed")
    written = session / "demo-config.json"
    mine = {"contact_email": "jordan.lee@nwr-labs.io", "organization_host": "build.nwr.internal",
            "chat_channel": "nwr-standup"}
    fields = json.loads(written.read_text(encoding="utf-8"))
    written.write_text(json.dumps({k: mine.get(k, "x") for k in fields}), encoding="utf-8")
    out = handler(session)("personalize metaskill-output/demo-reviewed --config demo-config.json")
    assert "failed" not in out and "jordan.lee" not in out  # the reply never shows a value
    personalized = next((session / "metaskill-output").glob("*personalized*/personalized-skill"))
    assert "jordan.lee@nwr-labs.io" in (personalized / "SKILL.md").read_text(encoding="utf-8")


def test_an_existing_config_lacking_fields_names_them(session):
    generalized(session)
    handler(session)("personalize metaskill-output/demo-template")  # before any review
    first = set(json.loads((session / "demo-config.json").read_text(encoding="utf-8")))
    handler(session)("generalize review skills/demo approve all")
    out = handler(session)("personalize metaskill-output/demo-reviewed")
    needed = set(json.loads(
        (session / "metaskill-output/demo-reviewed/config.example.json").read_text()))
    assert needed - first  # approving more items needs more fields
    assert "already exists, but this template also needs:" in out
    assert all(key in out for key in needed - first)
    assert set(json.loads((session / "demo-config.json").read_text())) == first  # untouched


@pytest.mark.skipif(os.name != "posix", reason="file modes")
def test_the_config_to_fill_in_is_readable_only_by_its_owner(session):
    generalized(session)
    handler(session)("personalize metaskill-output/demo-template")
    assert (session / "demo-config.json").stat().st_mode & 0o777 == 0o600


def test_printed_paths_use_slashes_and_are_quoted_with_spaces(tmp_path):
    inside = tmp_path / "my outputs" / "demo-reviewed"
    assert tools._shown_path(str(tmp_path), str(inside)) == "my outputs/demo-reviewed"
    assert tools._arg(str(tmp_path), str(inside)) == '"my outputs/demo-reviewed"'
    assert tools._arg(str(tmp_path), str(tmp_path / "a" / "b")) == "a/b"


def test_an_existing_config_is_never_overwritten(session):
    generalized(session)
    (session / "demo-config.json").write_text('{"contact_email": "mine"}', encoding="utf-8")
    out = handler(session)("personalize metaskill-output/demo-template")
    assert out.startswith("demo-config.json already exists")
    assert json.loads((session / "demo-config.json").read_text()) == {"contact_email": "mine"}


def test_the_generalized_skill_folder_works_too(session):
    generalized(session)
    out = handler(session)("personalize metaskill-output/demo-template/generalized-skill")
    assert out.startswith("✓ Wrote demo-config.json") and "demo-template --config" in out


def test_personalize_of_something_not_generalized_says_so(session):
    out = handler(session)("personalize skills/demo")
    assert "is not a generalize output" in out and not (session / "demo-config.json").exists()


# --- a second review without --from keeps the first one's decisions (review of main) ---------


def test_a_second_review_adds_to_the_first(session):
    generalized(session)
    handler(session)("generalize review skills/demo approve 1")
    out = handler(session)("generalize review skills/demo approve 2")
    assert out.startswith("✓ Reviewed demo: 1 approved, 0 skipped, nothing left to decide")
    assert "Kept 1 earlier decision from metaskill-output/demo-reviewed." in out
    folder, left = reviewed(session, "demo-reviewed-2")
    assert left == []
    text = (folder / "generalized-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "grafana.northwind.internal" not in text and "nwr-releases" not in text


def test_the_list_shows_what_an_earlier_review_decided(session):
    generalized(session)
    handler(session)("generalize review skills/demo approve 1")
    out = handler(session)("generalize review skills/demo")
    assert "(approved earlier)" in out.splitlines()[2] and "earlier" not in out.splitlines()[3]
    assert "What demo-reviewed decided is kept unless you decide it again." in out


def test_a_decision_made_again_replaces_the_earlier_one(session):
    generalized(session)
    handler(session)("generalize review skills/demo approve all")
    handler(session)("generalize review skills/demo skip 1")
    folder, _ = reviewed(session, "demo-reviewed-2")
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    assert sorted(decisions.values()) == ["approve", "skip"]
