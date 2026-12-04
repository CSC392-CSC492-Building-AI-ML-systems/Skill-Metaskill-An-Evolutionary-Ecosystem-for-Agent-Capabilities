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


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test reaches the developer's repository, model record or Hermes: remove would
    otherwise delete files in the real checkout and run the real `hermes config set`."""
    monkeypatch.setattr(demo, "REPO", tmp_path)
    monkeypatch.setattr(demo, "PREVIOUS_MODEL", tmp_path / ".previous-model")
    monkeypatch.setattr(demo, "_hermes", lambda *args: None)


@pytest.fixture
def home(tmp_path, monkeypatch):
    hermes = tmp_path / "home"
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
    for secret in (demo.SLACK_WEBHOOK, demo.GITHUB_TOKEN, demo.DB_PASSWORD, demo.JIRA_TOKEN,
                   demo.REPORT_DB_PASSWORD):
        assert secret not in source


def test_install_makes_every_skill_with_its_values_and_a_demo_description(home):
    for name, planted in demo.PLANTED.items():
        text = "\n".join(p.read_text(encoding="utf-8") for p in (home / name).rglob("*") if p.is_file())
        assert all(value in text for value in planted)
        assert all(value in text for value in demo.KEEP.get(name, {}))
        head = (home / name / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
        assert f"name: {name}\n" in head and demo.DESCRIPTION in head
    assert (home / demo.MARKER).is_file()


@pytest.mark.parametrize("name", ["demo-meeting-notes", "demo-weekly-report"])
def test_each_planted_value_and_look_alike_is_handled_as_expected(home, capsys, name):
    _, report = generalized(home, name, capsys)
    assert "Every planted value was handled as expected." in report
    keep = demo.KEEP[name]
    assert f"{len(keep)} of {len(keep)} kept." in report


def test_the_runbook_keeps_its_look_alikes_and_replaces_its_secrets(home, capsys):
    _, report = generalized(home, "demo-incident-runbook", capsys)
    assert "6 of 6 kept." in report
    assert "Every planted value was handled as expected." in report  # settings.env too (#122)
    for kind in ("Slack webhook", "GitHub token", "personal email", "home folder path"):
        assert f"  replaced         {kind}\n" in report


def test_fill_and_personalize(home, capsys):
    out, _ = generalized(home, "demo-incident-runbook", capsys)
    assert demo.main(["fill", str(out)]) == 0
    config = json.loads(Path("demo-incident-runbook-config.json").read_text(encoding="utf-8"))
    assert config and all(config.values())
    result = personalize_skill(out, "demo-incident-runbook-config.json",
                               output_path="metaskill-output/personalized")
    assert result["status"] == "ok"



@pytest.mark.parametrize("folder, name", [
    ("demo-clean-template", "demo-clean"),
    ("demo-clean-reviewed", "demo-clean"),
    ("demo-clean-reviewed-2", "demo-clean"),
    ("demo-clean", "demo-clean"),
])
def test_fill_names_the_config_as_personalize_does(tmp_path, folder, name):
    (tmp_path / folder / "generalized-skill").mkdir(parents=True)
    assert demo._template(tmp_path / folder)[1] == name


def test_the_clean_skill_is_left_alone(home, capsys):
    _, report = generalized(home, "demo-clean", capsys)
    assert "Nothing was replaced, as expected" in report


def test_remove_deletes_only_what_the_demo_made(home, tmp_path):
    other = tmp_path / "home" / "skills" / "mine"
    other.mkdir()
    (tmp_path / "metaskill-output" / "demo-clean-template").mkdir(parents=True)
    (tmp_path / "metaskill-output" / "their-skill-template").mkdir()
    (tmp_path / "evaluation-reports" / "2026-12-01-T10-00-00").mkdir(parents=True)
    (tmp_path / "demo-clean-config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "their-config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "my-config.json").write_text("{}", encoding="utf-8")  # a generic name: theirs
    assert demo.main(["remove", "--yes"]) == 0
    assert not home.exists() and other.is_dir()
    assert not (tmp_path / "metaskill-output" / "demo-clean-template").exists()
    assert (tmp_path / "metaskill-output" / "their-skill-template").is_dir()
    assert (tmp_path / "evaluation-reports" / "2026-12-01-T10-00-00").is_dir()  # never deleted
    assert not (tmp_path / "demo-clean-config.json").exists()
    assert (tmp_path / "their-config.json").exists()
    assert (tmp_path / "my-config.json").exists()


def test_remove_works_from_any_folder(home, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "metaskill-output" / "demo-clean-template").mkdir(parents=True)
    monkeypatch.chdir(elsewhere)
    demo.main(["remove", "--yes"])
    assert (elsewhere / "metaskill-output" / "demo-clean-template").is_dir()  # not the repo's


def test_remove_without_a_terminal_deletes_nothing_it_would_ask_about(home, tmp_path, monkeypatch):
    (tmp_path / "demo-clean-config.json").write_text("{}", encoding="utf-8")

    def no_terminal(prompt):
        raise EOFError
    monkeypatch.setattr("builtins.input", no_terminal)
    assert demo.main(["remove"]) == 0
    assert (tmp_path / "demo-clean-config.json").exists()


def test_a_folder_it_did_not_make_is_never_touched(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    theirs = tmp_path / "home" / "skills" / demo.FOLDER
    theirs.mkdir(parents=True)
    (theirs / "keep.txt").write_text("x", encoding="utf-8")
    assert demo.main(["install"]) == 1
    assert demo.main(["remove", "--yes"]) == 1
    assert (theirs / "keep.txt").is_file()


class FakeHermes:
    """Stands in for the hermes command: its model, and every config set it was asked for."""

    def __init__(self, model, fail_set=False):
        self.model, self.fail_set, self.sets = model, fail_set, []

    def __call__(self, *args):
        if args[:2] == ("config", "get"):
            return self.model
        if args[:2] == ("config", "set"):
            if self.fail_set:
                return None
            self.sets.append(args[3])
            self.model = args[3]
            return ""
        return None


@pytest.fixture
def switched(tmp_path, monkeypatch):
    """setup.sh switched the model from gpt-5.4-nano; nothing else is installed."""
    record = tmp_path / ".previous-model"
    record.write_text("gpt-5.4-nano\n", encoding="utf-8")
    monkeypatch.setattr(demo, "PREVIOUS_MODEL", record)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    return record


def test_remove_switches_the_model_back(switched, monkeypatch, capsys):
    hermes = FakeHermes("gpt-6-luna")
    monkeypatch.setattr(demo, "_hermes", hermes)
    assert demo.main(["remove", "--yes"]) == 0
    assert hermes.sets == ["gpt-5.4-nano"] and not switched.exists()
    assert "Switched Hermes' model back to gpt-5.4-nano." in capsys.readouterr().out


def test_remove_asks_before_switching_back(switched, monkeypatch, capsys):
    hermes = FakeHermes("gpt-6-luna")
    monkeypatch.setattr(demo, "_hermes", hermes)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    demo.main(["remove"])
    assert hermes.sets == [] and not switched.exists()
    assert "hermes config set model.default gpt-5.4-nano" in capsys.readouterr().out


def test_a_model_chosen_since_is_left_alone(switched, monkeypatch):
    hermes = FakeHermes("gpt-5.4-mini")  # the reader changed it after setup
    monkeypatch.setattr(demo, "_hermes", hermes)
    demo.main(["remove", "--yes"])
    assert hermes.sets == [] and not switched.exists()


def test_a_failed_switch_back_keeps_the_record_and_says_how(switched, monkeypatch, capsys):
    monkeypatch.setattr(demo, "_hermes", FakeHermes("gpt-6-luna", fail_set=True))
    demo.main(["remove", "--yes"])
    assert switched.exists()
    assert "Run: hermes config set model.default gpt-5.4-nano" in capsys.readouterr().out


def test_without_a_record_the_model_is_not_touched(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "PREVIOUS_MODEL", tmp_path / ".previous-model")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    hermes = FakeHermes("gpt-6-luna")
    monkeypatch.setattr(demo, "_hermes", hermes)
    demo.main(["remove", "--yes"])
    assert hermes.sets == []
