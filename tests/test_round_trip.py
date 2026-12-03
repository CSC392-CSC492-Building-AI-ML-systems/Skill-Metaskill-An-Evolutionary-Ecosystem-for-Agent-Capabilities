"""Round trip: generalize, personalize, and generalize again (design.md, section 5).

Each case is a skill plus two configs keyed by the fields generalize generates: the
owner's values, which must restore the original byte for byte, and another user's,
whose personalized copy must generalize back to the same template. "The same" is exact:
identical config.schema.json, config.example.json and generalized-skill/ files.

The values are ones the detector recognizes, or a missed value would fail the test for
the wrong reason: ledger-report's are all replaced automatically, and deploy-helper's
are left for review, so every review there is approved with a decisions file.

Only ledger-report's scripts/report.py is ever run. It is written for these tests and
only prints; no real skill code is run.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from metaskill.generalize import generalize_skill
from metaskill.personalize import personalize_skill

FIXTURES = Path(__file__).parent / "fixtures"
ROUND_TRIP = FIXTURES / "round-trip"
LEDGER = ROUND_TRIP / "ledger-report"
SOURCES = {
    "ledger-report": LEDGER / "original",
    "deploy-helper": FIXTURES / "personalize" / "deploy-helper" / "original",
}
APPROVE_REVIEWS = {"ledger-report": False, "deploy-helper": True}
TEMPLATE_FILES = ("config.schema.json", "config.example.json")
CASES = sorted(SOURCES)


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def config(case: str, user: str) -> Path:
    return ROUND_TRIP / case / f"{user}.json"


def findings(output: Path) -> list[tuple]:
    """Each finding by location, rule and placeholder: what must match between runs."""
    rows = json.loads((output / "findings.json").read_text(encoding="utf-8"))["findings"]
    return sorted((r["file"], r["line"], r["column"], r["rule"], r["original_action"],
                   r.get("placeholder")) for r in rows)


def generalize(case: str, source: Path, output: Path) -> dict:
    """Generalize, approving every finding left for review when the case needs it."""
    decisions = None
    if APPROVE_REVIEWS[case]:
        scan = output.with_name(output.name + "-scan")
        assert generalize_skill(source, scan)["status"] in ("ok", "partial")
        rows = json.loads((scan / "findings.json").read_text(encoding="utf-8"))["findings"]
        decisions = output.with_name(output.name + "-decisions.json")
        decisions.write_text(json.dumps(
            {r["id"]: "approve" for r in rows if r["action"] == "review"}), encoding="utf-8")
    result = generalize_skill(source, output, decisions_path=decisions)
    assert result["status"] == "ok", result
    return result


# personalize makes a file holding a sensitive value readable by its owner only, and says so
# (#89). The bytes are what the round trip compares; the mode is tested on its own below.
OWNER_ONLY = "files holding a sensitive value were made readable by you only: "


def personalize(template: Path, config_path: Path, output: Path) -> Path:
    result = personalize_skill(template, config_path, output)
    assert result["status"] == "ok", result
    assert result["unresolved"] == [] and result["unused_config"] == []
    assert [w for w in result["warnings"] if not w.startswith(OWNER_ONLY)] == []
    return output / "personalized-skill"


@pytest.fixture(params=CASES)
def case(request):
    return request.param


@pytest.fixture
def template(case, tmp_path):
    output = tmp_path / "template"
    generalize(case, SOURCES[case], output)
    return output


def test_ledger_report_is_generalized_without_any_decision(tmp_path):
    result = generalize_skill(LEDGER / "original", tmp_path / "template")
    assert result["status"] == "ok"
    assert result["counts"]["by_action"] == {"replace": 5}
    assert result["unresolved"] == []


def test_configs_have_exactly_the_generated_fields(case, template):
    schema = json.loads((template / "config.schema.json").read_text(encoding="utf-8"))
    for user in ("owner", "other"):
        values = json.loads(config(case, user).read_text(encoding="utf-8"))
        assert set(values) == set(schema["properties"]), user


def test_users_have_different_values(case):
    owner, other = (json.loads(config(case, u).read_text(encoding="utf-8"))
                    for u in ("owner", "other"))
    assert all(owner[key] != other[key] for key in owner)


def test_the_owners_config_restores_the_original(case, template, tmp_path):
    restored = personalize(template, config(case, "owner"), tmp_path / "restored")
    assert tree(restored) == tree(SOURCES[case])


def test_another_users_copy_generalizes_to_the_same_template(case, template, tmp_path):
    copy = personalize(template, config(case, "other"), tmp_path / "other")
    assert tree(copy) != tree(SOURCES[case])

    again = tmp_path / "again"
    generalize(case, copy, again)
    assert findings(again) == findings(template)
    for name in TEMPLATE_FILES:
        assert (again / name).read_bytes() == (template / name).read_bytes(), name
    assert tree(again / "generalized-skill") == tree(template / "generalized-skill")


def test_the_original_generalizes_the_same_way_twice(case, template, tmp_path):
    again = tmp_path / "again"
    generalize(case, SOURCES[case], again)
    assert findings(again) == findings(template)
    assert tree(again) == tree(template)


# Running the personalized skill ---------------------------------------------------

AMOUNTS = ("12.50", "7.25", "30")


def report(skill: Path, cwd: Path) -> str:
    """Run the fixture's own report script in isolated mode, with an empty environment."""
    script = skill / "scripts" / "report.py"
    env = {k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ}  # Windows needs it
    done = subprocess.run([sys.executable, "-I", str(script), *AMOUNTS], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=30, check=True)
    return done.stdout


@pytest.fixture
def ledger_template(tmp_path):
    output = tmp_path / "template"
    generalize("ledger-report", SOURCES["ledger-report"], output)
    return output


def test_the_restored_script_prints_what_the_original_prints(ledger_template, tmp_path):
    restored = personalize(ledger_template, config("ledger-report", "owner"), tmp_path / "restored")
    assert report(restored, tmp_path) == report(SOURCES["ledger-report"], tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="chmod sets only the read-only flag on Windows")
def test_the_script_holding_the_token_is_readable_by_its_owner_only(ledger_template, tmp_path):
    result = personalize_skill(ledger_template, config("ledger-report", "other"), tmp_path / "other")
    assert f"{OWNER_ONLY}scripts/report.py" in result["warnings"]
    script = tmp_path / "other" / "personalized-skill" / "scripts" / "report.py"
    assert script.stat().st_mode & 0o077 == 0


def test_another_users_script_uses_their_values(ledger_template, tmp_path):
    other = json.loads(config("ledger-report", "other").read_text(encoding="utf-8"))
    copy = personalize(ledger_template, config("ledger-report", "other"), tmp_path / "other")
    assert report(copy, tmp_path).splitlines() == [
        f"owner: {other['owner_email']}",
        f"workdir: {other['workspace_path']}",
        f"token: {len(other['api_token'])} characters",
        "items: 3, total: 49.75",
    ]
