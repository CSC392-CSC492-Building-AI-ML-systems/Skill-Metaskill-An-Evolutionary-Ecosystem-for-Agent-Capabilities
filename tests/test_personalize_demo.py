"""examples/personalize_demo.py keeps working as personalization changes."""

import importlib.util
import json
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
spec = importlib.util.spec_from_file_location("personalize_demo", EXAMPLES / "personalize_demo.py")
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


def test_demo_runs_every_step(tmp_path, capsys):
    assert demo.main(EXAMPLES / "personalize" / "bob-config.json", tmp_path) is True
    output = capsys.readouterr().out
    for step in range(1, 9):
        assert f"=== {step}. " in output
    assert "identical to the original skill" in output
    assert "already exists and is not an empty directory" in output
    script = (tmp_path / "personalized" / "personalized-skill" / "scripts" / "deploy.sh").read_text()
    assert 'WORKDIR="/Users/bob/projects/payments"' in script


def test_bad_config_shows_one_error_per_mistake(tmp_path, capsys):
    demo.main(EXAMPLES / "personalize" / "bob-config.json", tmp_path)
    errors = [line for line in capsys.readouterr().out.splitlines() if line.startswith("  - config:")]
    assert errors == [
        "  - config: 'build_host' is required but missing",
        "  - config: 'contact_email' is not a valid email",
        "  - config: 'workdir' contains a line break or control character",
        "  - config: 'region' is not declared in the schema",
    ]
    assert not (tmp_path / "rejected").exists()


def test_a_rejected_config_is_reported(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"workdir": "/tmp/x"}))
    assert demo.main(config, tmp_path / "out") is False
    assert "The config was rejected" in capsys.readouterr().out
