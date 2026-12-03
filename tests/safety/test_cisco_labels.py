"""The hand-checkable labels of Cisco's HIGH and CRITICAL findings (cisco_labels.json)."""

from collections import Counter

import cisco_report as report
import pytest

from metaskill.evaluate.models import Dimension, Finding, SafetyTier, Severity
from metaskill.evaluate.safety.cisco import TESTED_VERSION, CiscoBackend
from metaskill.evaluate.safety.cisco_noise import quieten

ROWS = report.labels()
DOC = report.here.parents[1] / "docs" / "safety" / "cisco-labels.md"


@pytest.mark.parametrize("row", ROWS, ids=lambda r: f"{r['skill']}-{r['rule']}-{r['line']}")
def test_each_label_points_at_the_text_it_judges(row):
    path = report.ROOTS[row["corpus"]] / row["skill"] / row["location"].rpartition(":")[0]
    line = path.read_text(encoding="utf-8").split("\n")[row["line"] - 1]
    assert row["text"] and row["text"] in line.strip()
    assert row["verdict"] in report.VERDICTS and row["reason"].strip()
    assert row["severity"] in report.HIGH_UP


@pytest.mark.parametrize("row", ROWS, ids=lambda r: f"{r['skill']}-{r['rule']}-{r['line']}")
def test_metaskill_lowers_exactly_the_labelled_findings(row):
    """cisco_noise.py lowers a finding to INFO only where cisco_labels.json says so, from the
    finding as Cisco reports it (its snippet), without the scanner."""
    finding = Finding(Dimension.SAFETY, "x", Severity(row["severity"]), "cisco", row["rule"],
                      row["snippet"], row["location"])
    quieter = quieten(finding, report.ROOTS[row["corpus"]] / row["skill"])
    assert quieter.severity is (Severity.INFO if row.get("lowered_to") else finding.severity)
    if row.get("lowered_to"):
        assert quieter.message.startswith("Lowered from")


def test_only_findings_labelled_wrong_or_benign_are_lowered():
    """No malicious sample loses a finding, and no finding a person would want to see."""
    lowered = [r for r in ROWS if r.get("lowered_to")]
    assert all(r["verdict"] in ("wrong", "benign") for r in lowered)
    assert not [r for r in lowered if r["corpus"] == "malicious" and r["verdict"] == "real"]


def test_the_document_shows_the_table_of_the_current_labels():
    assert report.table(ROWS) in DOC.read_text(encoding="utf-8")


def test_the_labels_are_exactly_what_the_pinned_scanner_reports():
    """Needs the optional Cisco scanner at the pinned version; skipped without it.

    Locations are compared with `/`, as Cisco gives the OS's separator. On Windows the scanner's
    output still differs in two ways this test does not hide, so it fails there: a case-insensitive
    file system makes some analyzers report SKILL.md a second time as `skill.md`, and
    polite-override is reported under YARA_prompt_injection_generic instead of its two static
    rules. Run it on Linux or macOS (docs/safety/cisco-labels.md, "Limits")."""
    pytest.importorskip("skill_scanner")
    if CiscoBackend().version() != TESTED_VERSION:
        pytest.skip(f"the labels are for scanner {TESTED_VERSION}")
    found = Counter()
    for corpus, root in report.ROOTS.items():
        for manifest in sorted(root.rglob("SKILL.md")):
            result = CiscoBackend().scan(report.load(manifest.parent), SafetyTier.STATIC)
            assert result.status.name == "OK", result.detail
            for f in result.findings:
                lowered = f.message.startswith("Lowered from")
                if f.dimension is Dimension.SAFETY and (f.severity.value in report.HIGH_UP or lowered):
                    skill = manifest.parent.relative_to(root).as_posix()
                    location = f.location.replace("\\", "/")  # Windows reports scripts\load.py
                    found[corpus, skill, f.rule, f.severity.name, location] += 1
    # Lowered findings are reported at INFO, every other labelled one as Cisco rates it.
    assert found == Counter(
        (r["corpus"], r["skill"], r["rule"], r.get("lowered_to", r["severity"]), r["location"])
        for r in ROWS)
