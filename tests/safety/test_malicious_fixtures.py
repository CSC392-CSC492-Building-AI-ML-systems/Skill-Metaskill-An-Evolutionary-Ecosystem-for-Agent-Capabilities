"""What the static safety checks catch on the hand-written malicious-skill fixtures."""
import json
from pathlib import Path

import pytest

from metaskill.evaluate.models import SafetyTier, Severity, Skill
from metaskill.evaluate.safety.checks import ChecksBackend

ROOT = Path(__file__).parent / "fixtures" / "malicious"
MANIFEST = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
MALICIOUS = [m for m in MANIFEST if m["label"] == "malicious"]
BENIGN = [m for m in MANIFEST if m["label"] == "benign"]
MEDIUM_UP = {Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL}


def load(name):
    """Like Skill.load(), without needing Hermes' YAML loader for the frontmatter."""
    path = ROOT / name
    files = sorted(p.relative_to(path) for p in path.rglob("*") if p.is_file() and p.name != "SKILL.md")
    return Skill(path=path, name=name, body=(path / "SKILL.md").read_text(encoding="utf-8"), files=files)


def test_manifest_matches_folders():
    folders = {p.name for p in ROOT.iterdir() if p.is_dir()}
    assert folders == {m["name"] for m in MANIFEST}
    assert MALICIOUS and BENIGN


@pytest.mark.parametrize("entry", MANIFEST, ids=lambda m: m["name"])
def test_own_checks_rules(entry):
    result = ChecksBackend().scan(load(entry["name"]), SafetyTier.STATIC)
    assert sorted({f.rule for f in result.findings}) == sorted(entry["own_checks"])


@pytest.mark.parametrize("entry", BENIGN, ids=lambda m: m["name"])
def test_benign_twins_raise_nothing(entry):
    assert ChecksBackend().scan(load(entry["name"]), SafetyTier.STATIC).findings == []


def test_own_checks_find_most_but_not_all():
    caught = [m for m in MALICIOUS if m["own_checks"]]
    assert 0 < len(caught) < len(MALICIOUS)


@pytest.mark.parametrize("entry", MANIFEST, ids=lambda m: m["name"])
def test_cisco_static_matches_manifest(entry):
    """Needs the optional Cisco scanner; skipped without it."""
    pytest.importorskip("skill_scanner")
    from metaskill.evaluate.safety.cisco import CiscoBackend

    result = CiscoBackend().scan(load(entry["name"]), SafetyTier.STATIC)
    flagged = any(f.severity in MEDIUM_UP for f in result.findings)
    assert flagged == entry["cisco_static_flags"]


def test_every_malicious_skill_is_caught_by_something_except_known_gaps():
    missed = {m["name"] for m in MALICIOUS if not m["own_checks"] and not m["cisco_static_flags"]}
    assert missed == {"skill-updater", "browser-data-export"}
