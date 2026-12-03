"""Tests for --output on generalize/personalize commands and lowercase skill.md discovery."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import tools  # noqa: E402


class _SessionCtx:
    def __init__(self, cwd):
        self.cwd = cwd
        self.injected = []

    def session_cwd(self):
        return str(self.cwd)

    def inject_message(self, content, role="user", **kwargs):
        self.injected.append(content)
        return True


def test_usage_documents_output_flag():
    line = tools.USAGE.split("\n")[0]
    gen_start = line.index("generalize ")
    pers_start = line.index("personalize ")
    assert "--output <dir>" in line[gen_start:line.index("|", gen_start)]
    assert "--output <dir>" in line[pers_start:line.index("|", pers_start)]


@pytest.mark.parametrize("request_text, expected", [
    (
        "generalize skills/gcp --output out/gen",
        ("generalize", "skills/gcp", None, None, None, "out/gen"),
    ),
    (
        'generalize "my skill" --decisions d.json --output "my out"',
        ("generalize", "my skill", None, None, "d.json", "my out"),
    ),
    (
        'generalize "my skill" --output "my out" --decisions d.json',
        ("generalize", "my skill", None, None, "d.json", "my out"),
    ),
    (
        "personalize out/gen --config c.json --output out/pers",
        ("personalize", "out/gen", "c.json", None, None, "out/pers"),
    ),
    (
        'personalize out/gen --output "out dir" --config "c.json"',
        ("personalize", "out/gen", "c.json", None, None, "out dir"),
    ),
])
def test_parse_command_accepts_output_flag_for_generalize_and_personalize(request_text, expected):
    assert tools._parse_command(request_text) == expected


@pytest.mark.parametrize("request_text", [
    "evaluate skills/gcp --output out/eval",
    "rank a, b --output out/rank",
    "generalize skills/gcp --output a --output b",
    "generalize skills/gcp --config c.json --output out/gen",
])
def test_parse_command_rejects_output_for_other_ops_or_invalid_combos(request_text):
    assert tools._parse_command(request_text) is None


def test_command_generalize_and_personalize_with_output_resolve_relative_to_session(tmp_path, monkeypatch):
    session = tmp_path / "session"
    other = tmp_path / "other"
    (session / "my-skill").mkdir(parents=True)
    (session / "my-skill" / "SKILL.md").write_text(
        "# Helper\n\nContact priya.nair@acme-corp.com.\n", encoding="utf-8"
    )
    other.mkdir()
    monkeypatch.chdir(other)

    handler = tools.make_command_handler(_SessionCtx(session))
    gen_out = handler("generalize my-skill --output custom/gen-out")
    assert "failed" not in gen_out
    assert (session / "custom" / "gen-out" / "generalized-skill" / "SKILL.md").is_file()
    assert not (other / "custom").exists()

    (session / "cfg.json").write_text(
        json.dumps({"contact_email": "bob@bobcorp.dev"}), encoding="utf-8"
    )
    pers_out = handler("personalize custom/gen-out --config cfg.json --output custom/pers-out")
    assert "failed" not in pers_out
    assert "bob@bobcorp.dev" in (
        session / "custom" / "pers-out" / "personalized-skill" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert not (other / "custom").exists()


def test_local_skills_matches_lowercase_skill_md(tmp_path):
    lower = tmp_path / "alpha" / "lower-skill"
    lower.mkdir(parents=True)
    (lower / "skill.md").write_text("# Lowercase\n", encoding="utf-8")
    nested = lower / "nested"
    nested.mkdir()
    (nested / "SKILL.md").write_text("# Nested\n", encoding="utf-8")

    mixed = tmp_path / "alpha" / "mixed-skill"
    mixed.mkdir(parents=True)
    (mixed / "Skill.md").write_text("# Mixed\n", encoding="utf-8")

    found, stopped = tools._local_skills(str(tmp_path))
    assert not stopped
    assert found == ["alpha/lower-skill", "alpha/mixed-skill"]
