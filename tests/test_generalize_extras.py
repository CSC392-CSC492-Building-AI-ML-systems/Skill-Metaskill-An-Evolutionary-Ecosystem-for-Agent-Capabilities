"""Tests for extra detectors: label sanitization and multi-detector claimed-span accumulation."""

from __future__ import annotations

import json
import re

import pytest

from metaskill.generalize import extras, pipeline
from metaskill.generalize.inventory import SourceFile


@pytest.fixture
def clean_registry():
    registry = extras.registry()
    before = dict(registry)
    registry.clear()
    try:
        yield registry
    finally:
        registry.clear()
        registry.update(before)


@pytest.mark.parametrize("raw_label, expected_slug", [
    ("given name", "given_name"),
    ("Given-Name / Foo", "given_name_foo"),
    ("bad\n\r\t\x00label\x1b[31m", "badlabel_31m"),
    ("   !!!   ", "personal_data"),
    ("", "personal_data"),
    (None, "personal_data"),
    (123, "personal_data"),
    ("a" * 100, "a" * 64),
    ("prefix_" + "b" * 100, ("prefix_" + "b" * 100)[:64]),
])
def test_extra_labels_are_sanitized_to_safe_slugs(raw_label, expected_slug):
    source = SourceFile("SKILL.md", "Contact Alex Rivera.\n")
    start = source.text.index("Alex Rivera")
    entry = {
        "api": extras.API,
        "name": "extra",
        "detect": lambda text, skip, deadline: [
            {"start": start, "end": start + len("Alex Rivera"), "label": raw_label, "score": 0.9}
        ],
    }
    run = extras.run_extra(entry, [source], {}, deadline=float("inf"))
    assert len(run.findings) == 1
    rule = run.findings[0].rule
    assert rule == f"extra:{expected_slug}"
    slug = rule.split(":", 1)[1]
    assert re.fullmatch(r"[a-z0-9_]{1,64}", slug)


def test_multiple_extra_detectors_accumulate_claimed_spans(clean_registry, tmp_path):
    text = "---\nname: multi-extra\n---\nContact Alex Rivera and Sam Chen.\n"
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "SKILL.md").write_bytes(text.encode("utf-8"))

    seen_skips: dict[str, list[list[tuple[int, int]]]] = {"alpha": [], "beta": []}

    def detect_alpha(body, skip, deadline):
        seen_skips["alpha"].append(list(skip))
        start = body.index("Alex Rivera")
        return [{"start": start, "end": start + len("Alex Rivera"), "label": "person", "score": 0.9}]

    def detect_beta(body, skip, deadline):
        seen_skips["beta"].append(list(skip))
        # Intentionally returns an overlapping hit for Alex Rivera (must be dropped)
        # plus a distinct hit for Sam Chen (must be kept).
        alex = body.index("Alex Rivera")
        sam = body.index("Sam Chen")
        return [
            {"start": alex, "end": alex + len("Alex Rivera"), "label": "person", "score": 0.8},
            {"start": sam, "end": sam + len("Sam Chen"), "label": "person", "score": 0.85},
        ]

    clean_registry["alpha"] = {"api": extras.API, "name": "alpha", "detect": detect_alpha}
    clean_registry["beta"] = {"api": extras.API, "name": "beta", "detect": detect_beta}

    out1 = tmp_path / "out1"
    res1 = pipeline.generalize_skill(skill, out1)
    assert res1["detectors"] == ["regex", "alpha", "beta"]
    assert res1["counts"]["by_detector"] == {"alpha": 1, "beta": 1}

    alex_span = (text.index("Alex Rivera"), text.index("Alex Rivera") + len("Alex Rivera"))
    assert seen_skips["alpha"] == [[]]
    assert seen_skips["beta"] == [[alex_span]]

    # Approving all review findings must succeed without overlapping replacement errors.
    decisions_file = tmp_path / "decisions.json"
    decisions = {item["id"]: "approve" for item in res1["unresolved"]}
    decisions_file.write_text(json.dumps(decisions), encoding="utf-8")

    out2 = tmp_path / "out2"
    res2 = pipeline.generalize_skill(skill, out2, decisions_path=decisions_file)
    assert res2["status"] == "ok"
    assert res2["counts"]["replacements"] == 2
    rendered = (out2 / "generalized-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "Alex Rivera" not in rendered and "Sam Chen" not in rendered
