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


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    assert demo.main(["install"]) == 0
    return tmp_path / "home" / "skills" / demo.FOLDER


def test_no_whole_secret_is_in_the_repository():
    # They are assembled at runtime, so no secret scanner flags the repository.
    source = (ROOT / "scripts/demo_skills.py").read_text(encoding="utf-8")
    for secret in (demo.OPENAI_KEY, demo.SLACK_WEBHOOK, demo.GITHUB_TOKEN, demo.DB_PASSWORD):
        assert secret not in source


def test_install_writes_every_planted_value(home):
    for name, planted in demo.PLANTED.items():
        text = "\n".join(p.read_text(encoding="utf-8") for p in (home / name).rglob("*") if p.is_file())
        assert all(value in text for value in planted)
        assert demo.DESCRIPTION in (home / name / "SKILL.md").read_text(encoding="utf-8")
    assert (home / demo.MARKER).is_file()


def test_generalize_check_fill_and_personalize(home, capsys):
    out = Path("metaskill-output/demo-deploy-helper-template")
    generalize_skill(home / "demo-deploy-helper", out)
    assert demo.main(["check", str(out)]) == 0
    rows = capsys.readouterr().out.splitlines()[1:-1]  # one per planted value
    assert "  replaced         GitHub token" in rows
    assert not any(row.strip().startswith("missed") for row in rows)
    assert demo.main(["fill", str(out)]) == 0
    config = json.loads(Path("my-config.json").read_text(encoding="utf-8"))
    assert config and all(config.values())
    result = personalize_skill(out, "my-config.json", output_path="metaskill-output/personalized")
    assert result["status"] == "ok"


def test_the_clean_skill_is_left_alone(home, capsys):
    out = Path("metaskill-output/demo-clean-template")
    generalize_skill(home / "demo-clean", out)
    demo.main(["check", str(out)])
    assert "Nothing was replaced, as expected" in capsys.readouterr().out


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
