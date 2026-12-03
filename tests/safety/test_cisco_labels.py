"""The hand-checkable labels of Cisco's HIGH and CRITICAL findings (cisco_labels.json)."""

from collections import Counter

import cisco_report as report
import pytest

from metaskill.evaluate.models import Dimension, SafetyTier
from metaskill.evaluate.safety.cisco import TESTED_VERSION, CiscoBackend

ROWS = report.labels()
DOC = report.here.parents[1] / "docs" / "safety" / "cisco-labels.md"


@pytest.mark.parametrize("row", ROWS, ids=lambda r: f"{r['skill']}-{r['rule']}-{r['line']}")
def test_each_label_points_at_the_text_it_judges(row):
    path = report.ROOTS[row["corpus"]] / row["skill"] / row["location"].rpartition(":")[0]
    line = path.read_text(encoding="utf-8").split("\n")[row["line"] - 1]
    assert row["text"] and row["text"] in line.strip()
    assert row["verdict"] in report.VERDICTS and row["reason"].strip()
    assert row["severity"] in report.HIGH_UP


def test_the_document_shows_the_table_of_the_current_labels():
    assert report.table(ROWS) in DOC.read_text(encoding="utf-8")


def test_the_labels_are_exactly_what_the_pinned_scanner_reports():
    """Needs the optional Cisco scanner at the pinned version; skipped without it."""
    pytest.importorskip("skill_scanner")
    if CiscoBackend().version() != TESTED_VERSION:
        pytest.skip(f"the labels are for scanner {TESTED_VERSION}")
    found = Counter()
    for corpus, root in report.ROOTS.items():
        for manifest in sorted(root.rglob("SKILL.md")):
            result = CiscoBackend().scan(report.load(manifest.parent), SafetyTier.STATIC)
            assert result.status.name == "OK", result.detail
            for f in result.findings:
                if f.dimension is Dimension.SAFETY and f.severity.value in report.HIGH_UP:
                    skill = manifest.parent.relative_to(root).as_posix()
                    found[corpus, skill, f.rule, f.severity.name, f.location] += 1
    assert found == Counter(
        (r["corpus"], r["skill"], r["rule"], r["severity"], r["location"]) for r in ROWS)
