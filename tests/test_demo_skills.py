"""scripts/demo_skills.py: the guide's demo skills (GUIDE.md parts 2 and 3)."""

import importlib.util
import json
from pathlib import Path

import pytest

from metaskill.generalize import generalize_skill
from metaskill.personalize import personalize_skill

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("demo_skills", ROOT / "scripts/demo_skills.py")
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


def hermes_skill(home, relative, headings):
    """A stand-in for a skill that ships with Hermes, with the sections the demo writes into."""
    folder = home / "skills" / relative
    folder.mkdir(parents=True)
    body = "\n\n".join(f"{h}\n\nDo the step carefully." for h in headings)
    (folder / "SKILL.md").write_text(
        f'---\nname: {folder.name}\ndescription: "Does "the" job."\nlicense: MIT\n---\n\n# Title\n\n{body}\n',
        encoding="utf-8")


@pytest.fixture
def home(tmp_path, monkeypatch):
    hermes = tmp_path / "home"
    for spec_ in demo.INJECTED.values():
        hermes_skill(hermes, spec_["source"], spec_["lines"])
    monkeypatch.setenv("HERMES_HOME", str(hermes))
    monkeypatch.chdir(tmp_path)
    assert demo.main(["install"]) == 0
    return hermes / "skills" / demo.FOLDER


def generalized(home, name, capsys):
    out = Path(f"metaskill-output/{name}-template")
    generalize_skill(home / name, out)
    capsys.readouterr()
    demo.main(["check", str(out)])
    return out, capsys.readouterr().out


def test_no_whole_secret_is_in_the_repository():
    # They are assembled at runtime, so no secret scanner flags the repository.
    source = (ROOT / "scripts/demo_skills.py").read_text(encoding="utf-8")
    for secret in (demo.SLACK_WEBHOOK, demo.GITHUB_TOKEN, demo.DB_PASSWORD):
        assert secret not in source


def test_install_makes_every_skill_with_its_values_and_a_demo_description(home):
    for name, planted in demo.PLANTED.items():
        text = "\n".join(p.read_text(encoding="utf-8") for p in (home / name).rglob("*") if p.is_file())
        assert all(value in text for value in planted)
        assert all(value in text for value in demo.KEEP.get(name, {}))
        head = (home / name / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
        assert f"name: {name}\n" in head and demo.DESCRIPTION in head
    assert (home / demo.MARKER).is_file()


def test_a_copied_skill_keeps_its_text_and_valid_frontmatter(home):
    text = (home / "demo-meeting-notes" / "SKILL.md").read_text(encoding="utf-8")
    assert "Do the step carefully." in text and "license: MIT" in text
    # The original description's double quotes cannot end the new one early.
    assert f"description: \"{demo.DESCRIPTION} Does 'the' job.\"" in text


def test_a_skill_hermes_does_not_have_is_skipped_not_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    assert demo.main(["install"]) == 0
    out = capsys.readouterr().out
    assert "skipped demo-meeting-notes" in out and "demo-incident-runbook" in out


def test_an_injected_skill_is_handled_as_expected(home, capsys):
    _, report = generalized(home, "demo-meeting-notes", capsys)
    assert "Every planted value was handled as expected." in report


def test_the_runbook_keeps_its_look_alikes_and_replaces_its_secrets(home, capsys):
    _, report = generalized(home, "demo-incident-runbook", capsys)
    assert "6 of 6 kept." in report
    for kind in ("Slack webhook", "GitHub token", "personal email", "home folder path"):
        assert f"  replaced         {kind}\n" in report


def test_fill_and_personalize(home, capsys):
    out, _ = generalized(home, "demo-incident-runbook", capsys)
    assert demo.main(["fill", str(out)]) == 0
    config = json.loads(Path("my-config.json").read_text(encoding="utf-8"))
    assert config and all(config.values())
    result = personalize_skill(out, "my-config.json", output_path="metaskill-output/personalized")
    assert result["status"] == "ok"


def test_the_clean_skill_is_left_alone(home, capsys):
    _, report = generalized(home, "demo-clean", capsys)
    assert "Nothing was replaced, as expected" in report


def test_remove_deletes_only_its_own_folder(home, tmp_path):
    other = tmp_path / "home" / "skills" / "mine"
    other.mkdir()
    Path("metaskill-output").mkdir()
    assert demo.main(["remove", "--yes"]) == 0
    assert not home.exists() and other.is_dir() and not Path("metaskill-output").exists()


def test_a_folder_it_did_not_make_is_never_touched(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    theirs = tmp_path / "home" / "skills" / demo.FOLDER
    theirs.mkdir(parents=True)
    (theirs / "keep.txt").write_text("x", encoding="utf-8")
    assert demo.main(["install"]) == 1
    assert demo.main(["remove", "--yes"]) == 1
    assert (theirs / "keep.txt").is_file()
