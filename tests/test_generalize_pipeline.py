"""The generalization pipeline: detection, extras, placeholders, the template and its report."""

import json
import os
import stat

import pytest
from fake_classifier import FakeClassifier
from skill_fixtures.secrets import GENERIC_SECRET, assert_not_leaked

import tools
from metaskill.generalize import extras, pipeline
from metaskill.generalize.config import assign_config_fields, build_config_template
from metaskill.generalize.detect import (
    Action,
    Category,
    detect_file,
    detect_file_with_claims,
    scan_skill,
)
from metaskill.generalize.inventory import InventoryError, SourceFile
from metaskill.generalize.pipeline import generalize_skill

EMAIL = "priya.nair@acme-corp.com"
NAME = "Priya Nair"
TEXT = f"# Helper\n\nContact {NAME} at {EMAIL} if the steps fail.\n"


@pytest.fixture(autouse=True)
def clean_registry():
    """Tests register fake extras; leave the shared registry as it was."""
    registry = extras.registry()
    saved = dict(registry)
    registry.clear()
    yield registry
    registry.clear()
    registry.update(saved)


@pytest.fixture
def skill(tmp_path):
    root = tmp_path / "skill"
    root.mkdir()
    (root / "SKILL.md").write_text(TEXT, encoding="utf-8", newline="")
    return root


@pytest.fixture
def out(tmp_path):
    return str(tmp_path / "out")


def write_skill(root, files):
    """A skill with *files*, plus a plain SKILL.md unless one is given (generalize needs one)."""
    files = {"SKILL.md": "# Skill\n", **files}
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root


def write_decisions(path, decisions):
    path.write_text(json.dumps(decisions), encoding="utf-8")
    return path


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fake_extra(name="fake", hits=None, calls=None, error=None, value=NAME, label="given name"):
    def detect(text, skip, deadline):
        if calls is not None:
            calls.append((text, list(skip)))
        if error is not None:
            raise error
        if hits is not None:
            return hits(text)
        start = text.find(value)
        if start < 0:
            return []
        return [{"start": start, "end": start + len(value), "label": label, "score": 0.9}]
    return {"api": extras.API, "name": name, "detect": detect}


# --- detection and extras ---------------------------------------------------------

def test_regex_only_replaces_and_offers_the_addon(skill, out):
    result = pipeline.generalize_skill(str(skill), out)
    assert result["status"] == "ok"
    assert result["detectors"] == ["regex"]
    assert result["counts"]["files_scanned"] == 1
    assert result["counts"]["by_category"] == {"email": 1}
    assert result["counts"]["replacements"] == 1
    assert "metaskill-laya" in result["note"] and "ask" in result["note"]
    assert isinstance(result["message"], str) and result["message"]
    assert EMAIL not in json.dumps(result)


def test_extra_runs_after_regex_and_skips_claimed_spans(skill, out, clean_registry):
    calls = []
    clean_registry["fake"] = fake_extra(calls=calls)
    result = pipeline.generalize_skill(str(skill), out)

    assert result["detectors"] == ["regex", "fake"]
    assert result["counts"]["by_category"] == {"email": 1, "personal_data": 1}
    assert result["counts"]["by_detector"] == {"fake": 1, "regex": 1}
    assert result["counts"]["by_action"]["review"] >= 1
    assert "note" not in result
    [(text, skip)] = calls  # once, over the source only: the output is not rescanned by extras
    start = text.find(EMAIL)
    assert skip == [(start, start + len(EMAIL))]
    assert NAME not in json.dumps(result) and EMAIL not in json.dumps(result)


def test_extra_findings_are_personal_data_left_for_review(clean_registry):
    clean_registry["fake"] = fake_extra()
    source = SourceFile("SKILL.md", TEXT)
    run = extras.run_extra(extras.registered()[0], [source], {}, deadline=float("inf"))
    [finding] = run.findings
    assert finding.category is Category.PERSONAL_DATA
    assert finding.action is Action.REVIEW
    assert finding.detector == "fake"
    assert finding.rule == "fake:given_name"
    assert (finding.line, finding.value) == (3, NAME)


def test_invalid_and_overlapping_hits_are_dropped(clean_registry):
    def hits(text):
        start = text.find(EMAIL)
        return [
            {"start": start, "end": start + 5, "label": "email"},  # inside a claimed span
            {"start": 5, "end": 2, "label": "x"},  # backwards
            {"start": 0, "end": len(text) + 10, "label": "x"},  # out of range
            {"start": "a", "end": 3},  # malformed
            "not a dict",
            {"start": 0, "end": 1, "label": "title"},
            {"start": 0, "end": 2, "label": "title"},  # overlaps the previous hit
        ]
    source = SourceFile("SKILL.md", TEXT)
    start = TEXT.find(EMAIL)
    entry = fake_extra(hits=hits)
    run = extras.run_extra(entry, [source], {"SKILL.md": [(start, start + len(EMAIL))]}, float("inf"))
    assert [(f.start, f.end) for f in run.findings] == [(0, 1)]


def test_extra_failure_keeps_regex_results_passes_the_hint_and_is_partial(skill, out, clean_registry):
    error = RuntimeError(f"model choked on {EMAIL}")
    error.hint = "restart Hermes"
    clean_registry["fake"] = fake_extra(error=error)
    result = pipeline.generalize_skill(str(skill), out)

    assert result["status"] == "partial"  # detection did not finish
    assert result["detectors"] == ["regex"]
    assert result["counts"]["findings"] == 1
    assert result["counts"]["replacements"] == 1
    assert result["warnings"] == ["fake detector failed (RuntimeError): restart Hermes"]
    assert EMAIL not in json.dumps(result)  # the message is not passed on, only the hint


def test_extra_stops_at_the_time_limit(skill, out, clean_registry, monkeypatch):
    calls = []
    clean_registry["fake"] = fake_extra(calls=calls)
    monkeypatch.setenv(extras.TIME_LIMIT_ENV, "0")
    result = pipeline.generalize_skill(str(skill), out)
    assert calls == []
    assert result["status"] == "partial"
    assert result["warnings"] == [
        f"fake stopped at the time limit after 0 of 1 files; raise {extras.TIME_LIMIT_ENV} to scan more"]


def test_extra_gets_the_deadline_and_can_stop_inside_a_file(clean_registry):
    seen = []

    def detect(text, skip, deadline):
        seen.append(deadline)
        if len(seen) == 2:
            raise TimeoutError
        return []
    entry = {"api": extras.API, "name": "fake", "detect": detect}
    files = [SourceFile(name, TEXT) for name in ("a.md", "b.md", "c.md")]
    run = extras.run_extra(entry, files, {}, deadline=1e12)
    assert seen == [1e12, 1e12]  # c.md was not started
    assert run.files_scanned == 1  # b.md was cut off, so it does not count
    assert run.warning == (
        f"fake stopped at the time limit after 1 of 3 files; raise {extras.TIME_LIMIT_ENV} to scan more")


@pytest.mark.parametrize("value, expected", [("", 600.0), ("12.5", 12.5), ("-3", 0.0), ("soon", 600.0)])
def test_time_limit_setting(monkeypatch, value, expected):
    monkeypatch.setenv(extras.TIME_LIMIT_ENV, value) if value else monkeypatch.delenv(
        extras.TIME_LIMIT_ENV, raising=False)
    assert extras.time_limit() == expected


@pytest.mark.parametrize("entry", [
    {"api": 2, "name": "future", "detect": lambda text, skip: []},
    {"api": 1, "name": "broken", "detect": "not callable"},
    {"api": 1, "detect": lambda text, skip: []},
    "not a dict",
])
def test_registered_ignores_entries_it_cannot_run(clean_registry, entry):
    clean_registry["x"] = entry
    assert extras.registered() == []


def test_registry_is_shared_through_sys_modules(clean_registry):
    import sys
    assert sys.modules[extras.REGISTRY].detectors is clean_registry


def test_inventory_over_limit_is_an_error(skill, out, monkeypatch):
    def over_limit(path, **limits):
        raise InventoryError(f"{path}: 900 eligible files is over the limit of 500")
    monkeypatch.setattr(pipeline, "load_inventory", over_limit)
    result = pipeline.generalize_skill(str(skill), out)
    assert result["status"] == "error"
    assert "over the limit" in result["error"]
    assert not os.path.exists(out)


def test_skipped_files_are_summarized(skill, out):
    (skill / "logo.png").write_bytes(b"\x89PNG")
    result = pipeline.generalize_skill(str(skill), out)
    assert result["counts"]["files_skipped"] == 1
    assert result["counts"]["files_copied_unchecked"] == 1
    assert result["warnings"] == ["skipped files: 1 unsupported",
                                  "1 file(s) copied without being checked (1 unsupported): logo.png"]
    assert result["status"] == "ok"  # an image holds no setup to replace


def test_tool_passes_review_decisions_to_generalize(tmp_path, clean_registry):
    skill = write_skill(tmp_path / "skill", {"settings.yaml": "project_id: project-42\n"})
    [finding] = [f for f in scan_skill(skill).findings if f.action is Action.REVIEW]
    decisions = write_decisions(tmp_path / "decisions.json", {finding.id: "approve"})
    output = tmp_path / "tool-out"
    result = json.loads(tools.metaskill({
        "operation": "generalize", "skill_path": str(skill), "output_path": str(output),
        "decisions_path": str(decisions)}))
    assert result["status"] == "ok", result
    assert "{{config.project_id}}" in (output / "generalized-skill/settings.yaml").read_text()


@pytest.mark.parametrize("operation, decisions, expected", [
    ("generalize", "missing.json", "decisions_path does not exist or is not a file"),
    ("personalize", "decisions.json", "decisions_path is only for generalize"),
])
def test_tool_checks_decisions_path(tmp_path, operation, decisions, expected):
    skill = write_skill(tmp_path / "skill", {})
    (tmp_path / "decisions.json").write_text("{}", encoding="utf-8")
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    result = json.loads(tools.metaskill({
        "operation": operation, "skill_path": str(skill),
        "config_path": str(tmp_path / "config.json"),
        "decisions_path": str(tmp_path / decisions)}))
    assert result["status"] == "error" and result["error"] == expected


def test_command_parses_decisions_for_generalize_only():
    assert tools._parse_command('generalize my-skill --decisions "d.json"') == (
        "generalize", "my-skill", None, None, "d.json")
    assert tools._parse_command("personalize my-skill --decisions d.json") is None
    assert tools._parse_command("generalize s --config c.json --decisions d.json") is None


def test_command_summary_prints_generalize_partial_message(tmp_path):
    skill = write_skill(tmp_path / "skill", {"settings.yaml": "project_id: project-42\n"})
    result = tools.run("generalize", str(skill), output_path=str(tmp_path / "out"))
    assert result["status"] == "partial"
    text = tools._summary(result, [str(skill)])
    assert result["message"] in text
    assert "metaskill generalize finished." not in text


def test_claims_cover_findings_and_rejected_example_values():
    example_phone = "(702) 555-0100"  # 555 numbers are reserved for examples
    text = f"Call {example_phone} or mail priya@acme-corp.com\n"
    source = SourceFile("notes.md", text)
    findings, claimed = detect_file_with_claims(source)
    assert findings == detect_file(source)
    email = text.find("priya@")
    assert (email, len(text) - 1) in claimed
    example = text.find(example_phone)
    assert (example, example + len(example_phone)) in claimed  # reserved, not reported
    assert not any(f.start == example for f in findings)


def test_tool_routes_generalize_to_the_pipeline(skill, tmp_path, clean_registry):
    output = tmp_path / "tool-out"
    result = json.loads(tools.metaskill({
        "operation": "generalize", "skill_path": str(skill), "output_path": str(output)}))
    assert result["success"] is True
    assert result["status"] == "ok"
    assert result["operation"] == "generalize"
    assert result["detectors"] == ["regex"]
    assert result["counts"]["findings"] == 1
    assert len(result["artifacts"]) == 4
    assert (output / "generalized-skill" / "SKILL.md").is_file()
    assert EMAIL not in json.dumps(result)


# --- optional classifier (classify.py) ------------------------------------------

HOST_SKILL = "# Ops\n\nCheck https://grafana.corp/d/x and ask priya.nair@acme-corp.com.\n"


@pytest.fixture
def host_skill(tmp_path):
    root = tmp_path / "ops"
    root.mkdir()
    (root / "SKILL.md").write_text(HOST_SKILL, encoding="utf-8")
    return root


def test_without_a_classifier_nothing_is_sent_and_the_result_says_so(host_skill, out):
    result = pipeline.generalize_skill(str(host_skill), out)
    assert result["classification"] == {"used": False}


def test_a_classifier_is_reported_with_counts_only(host_skill, out):
    fake = FakeClassifier()
    result = pipeline.generalize_skill(str(host_skill), out, classifier=fake)
    assert [r.value for r in fake.received] == ["grafana.corp"]  # the email was decided
    assert result["classification"] == {
        "used": True, "classifier": "fake", "candidates_sent": 1, "candidates_not_sent": 0,
        "models": [], "by_label": {"organization": 1}, "replace_suggested": 1,
    }
    # A suggestion never changes what generalization does with the finding.
    assert result["counts"]["by_action"] == {"replace": 1, "review": 1}
    assert result["counts"]["unresolved_reviews"] == 1
    assert "grafana.corp" not in json.dumps(result) and EMAIL not in json.dumps(result)
    assert result["status"] == "partial" and result["detectors"] == ["regex"]


def test_a_failing_classifier_keeps_the_regex_results(host_skill, tmp_path):
    without = pipeline.generalize_skill(str(host_skill), str(tmp_path / "a"))
    result = pipeline.generalize_skill(
        str(host_skill), str(tmp_path / "b"),
        classifier=FakeClassifier(error=ConnectionError("grafana.corp")))
    assert result["counts"] == without["counts"]
    assert without["counts"]["by_action"] == {"replace": 1, "review": 1}
    assert result["classification"]["candidates_sent"] == 1
    assert result["classification"]["by_label"] == {"uncertain": 1}
    assert any("ConnectionError" in w for w in result["warnings"])
    assert "grafana.corp" not in json.dumps(result)


def test_the_classifier_sees_extra_detector_findings_masked(host_skill, out, clean_registry):
    def detect(text, skip, deadline):
        start = text.find("Ops")
        return [{"start": start, "end": start + 3, "label": "given name", "score": 0.9}]

    clean_registry["fake"] = {"api": extras.API, "name": "fake", "detect": detect}
    fake = FakeClassifier()
    pipeline.generalize_skill(str(host_skill), out, classifier=fake)
    [request] = fake.received
    assert "[REDACTED:personal_data]" in request.context and "Ops" not in request.context


# --- config template ------------------------------------------------------------

def test_config_template_has_required_metadata_and_blank_examples(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Contact user@company.ca",
        "config.json": '{"api_key": "' + GENERIC_SECRET + '"}',
    })
    result = scan_skill(skill)
    source_by_path = {item.path: item for item in result.files}
    replacements = [
        (finding, source_by_path[finding.file].text[finding.start:finding.end])
        for finding in result.findings
        if finding.action is Action.REPLACE
    ]
    fields, placeholders = assign_config_fields(replacements)
    schema, example = build_config_template(fields)

    assert all(name in schema["required"] for name in fields)
    assert schema["additionalProperties"] is False
    assert all(set(field) >= {"name", "type", "required", "description", "validation", "sensitive"}
               for field in schema["properties"].values())
    assert all(value == "" for value in example.values())
    assert set(placeholders.values()) == set(fields)
    assert fields["api_key"].sensitive is True
    assert fields["contact_email"].category is Category.EMAIL


def test_workspace_settings_are_named_after_what_they_hold(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Post to #tidewater-releases and upload to s3://tidewater-reports-prod.\n",
    })
    result = scan_skill(skill)
    text = result.files[0].text
    fields, _ = assign_config_fields((f, text[f.start:f.end]) for f in result.findings)
    assert set(fields) == {"chat_channel", "storage_bucket"}


# --- the generalized template ---------------------------------------------------

def test_pipeline_replaces_values_without_changing_source_or_leaking_secret(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Contact user@company.ca for help.\n",
        "scripts/run.py": f'API_TOKEN = "{GENERIC_SECRET}"\nprint("ready")\n',
        "references/usage.md": "Keep this sentence.\n",
    })
    before = {path.relative_to(skill).as_posix(): path.read_bytes()
              for path in skill.rglob("*") if path.is_file()}
    output = tmp_path / "result"

    response = generalize_skill(skill, output)

    generated = output / "generalized-skill"
    assert "{{config.contact_email}}" in (generated / "SKILL.md").read_text()
    assert "{{config.api_token}}" in (generated / "scripts/run.py").read_text()
    assert "Keep this sentence." in (generated / "references/usage.md").read_text()
    schema = read_json(output / "config.schema.json")
    example = read_json(output / "config.example.json")
    report_text = (output / "findings.json").read_text()
    assert schema["required"] == ["api_token", "contact_email"]
    assert example == {"api_token": "", "contact_email": ""}
    assert_not_leaked([GENERIC_SECRET], report_text, json.dumps(schema), json.dumps(example),
                      json.dumps(response))
    assert_not_leaked([GENERIC_SECRET], *(
        path.read_text(encoding="utf-8") for path in generated.rglob("*") if path.is_file()
    ))
    assert response["status"] == "ok"
    assert response["artifacts"] == [
        str(output / "generalized-skill"), str(output / "config.schema.json"),
        str(output / "config.example.json"), str(output / "findings.json"),
    ]
    assert response["counts"]["placeholders"] == 2
    assert response["counts"]["residual_findings"] == 0
    assert response["unresolved"] == []
    report = json.loads(report_text)
    assert report["version"] == 1
    assert report["validation"] == {
        "all_placeholders_defined": True, "schema_and_example_match": True,
        "example_values_blank": True, "approved_values_replaced": True,
        "residual_detection_ran": True, "residual_count": 0, "unexpected_residual_count": 0,
        "template_over_personalize_limits": False,
    }
    replaced = [row for row in report["findings"] if row["status"] == "replaced"]
    assert {row["placeholder"] for row in replaced} == {
        "{{config.api_token}}", "{{config.contact_email}}"}
    after = {path.relative_to(skill).as_posix(): path.read_bytes()
             for path in skill.rglob("*") if path.is_file()}
    assert after == before


def test_pipeline_shares_same_value_and_purpose_placeholder(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Email user@company.ca.\n",
        "notes.txt": "Send a copy to user@company.ca.\n",
    })
    output = tmp_path / "result"
    response = generalize_skill(skill, output)

    assert response["counts"]["placeholders"] == 1
    assert "{{config.contact_email}}" in (output / "generalized-skill/SKILL.md").read_text()
    assert "{{config.contact_email}}" in (output / "generalized-skill/notes.txt").read_text()


def test_review_findings_stay_unchanged_and_can_be_approved(tmp_path):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "A safe skill.\n", "settings.yaml": "project_id: project-42\n"})
    [finding] = scan_skill(skill).findings
    assert finding.action is Action.REVIEW

    review_output = tmp_path / "review"
    response = generalize_skill(skill, review_output)
    assert response["status"] == "partial"
    assert response["counts"]["unresolved_reviews"] == 1
    assert "1 findings left for review are unchanged in the template" in response["warnings"]
    assert "project-42" in (review_output / "generalized-skill/settings.yaml").read_text()
    assert read_json(review_output / "findings.json")["findings"][0]["status"] == "review"

    decisions = write_decisions(tmp_path / "decisions.json", {finding.id: "approve"})
    approved_output = tmp_path / "approved"
    response = generalize_skill(skill, approved_output, decisions_path=decisions)
    assert response["status"] == "ok"
    assert "{{config.project_id}}" in (
        approved_output / "generalized-skill/settings.yaml").read_text()
    [row] = read_json(approved_output / "findings.json")["findings"]
    assert (row["status"], row["decision"]) == ("replaced", "approve")


def test_skipped_review_decision_keeps_value_and_is_not_partial(tmp_path):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "A safe skill.\n", "settings.yaml": "project_id: project-42\n"})
    [finding] = scan_skill(skill).findings
    decisions = write_decisions(tmp_path / "decisions.json", {finding.id: "skip"})
    output = tmp_path / "result"

    response = generalize_skill(skill, output, decisions_path=decisions)

    assert "project-42" in (
        output / "generalized-skill/settings.yaml").read_text(encoding="utf-8")
    assert response["status"] == "ok"
    assert response["unresolved"] == []
    assert response["counts"]["skipped_reviews"] == 1
    assert response["counts"]["unresolved_reviews"] == 0
    report = read_json(output / "findings.json")
    [row] = report["findings"]
    assert (row["action"], row["status"], row["decision"]) == ("keep", "skipped", "skip")
    assert report["unresolved_review_findings"] == []


def test_pipeline_rejects_output_inside_source_and_existing_output(tmp_path):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "No private values here."})
    inside = generalize_skill(skill, skill / "out")
    assert inside["status"] == "error" and "outside" in inside["error"]
    assert not (skill / "out").exists()

    containing = generalize_skill(skill / "SKILL.md", tmp_path / "skill" / "SKILL.md")
    assert containing["status"] == "error"

    existing = tmp_path / "existing"
    existing.mkdir()
    (existing / "keep.txt").write_text("mine", encoding="utf-8")
    result = generalize_skill(skill, existing)
    assert result["status"] == "error" and "already exists" in result["error"]
    assert [p.name for p in existing.iterdir()] == ["keep.txt"]


def test_an_empty_output_directory_is_accepted(tmp_path):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "No private values here."})
    output = tmp_path / "empty"
    output.mkdir()
    result = generalize_skill(skill, output)
    assert result["status"] == "ok"
    assert (output / "generalized-skill/SKILL.md").is_file()


def test_output_is_checked_before_detection(tmp_path, clean_registry):
    calls = []
    clean_registry["fake"] = fake_extra(calls=calls)
    skill = write_skill(tmp_path / "skill", {"SKILL.md": TEXT})
    existing = tmp_path / "existing"
    existing.mkdir()
    (existing / "x").write_text("", encoding="utf-8")
    assert generalize_skill(skill, existing)["status"] == "error"
    assert calls == []


def test_pipeline_applies_exact_spans_and_preserves_environment_interfaces(tmp_path):
    original = (
        "Before ram.tati@company.ca, middle sohan.tati@company.ca, after. "
        "Read os.environ['SERVICE_KEY'] and ${DEPLOY_REGION}.\n"
    )
    skill = write_skill(tmp_path / "skill", {"SKILL.md": original})
    output = tmp_path / "result"

    response = generalize_skill(skill, output)

    transformed = (output / "generalized-skill/SKILL.md").read_text(encoding="utf-8")
    assert transformed == (
        "Before {{config.contact_email}}, middle {{config.contact_email_2}}, after. "
        "Read os.environ['SERVICE_KEY'] and ${DEPLOY_REGION}.\n"
    )
    assert response["counts"]["placeholders"] == 2
    report = read_json(output / "findings.json")
    kept = [row for row in report["findings"] if row["category"] == "environment_variable"]
    assert len(kept) == 2
    assert all(row["action"] == "keep" and row["status"] == "kept" for row in kept)
    residual_kept = [row for row in report["residual_findings"] if row["status"] == "kept"]
    assert len(residual_kept) == 2
    assert response["counts"]["unexpected_residual_findings"] == 0


def test_repeated_values_with_different_purposes_get_distinct_fields(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "A safe skill.\n",
        "settings.yaml": "project_id: shared-42\naccount_id: shared-42\n"
    })
    output = tmp_path / "result"
    review_findings = [finding for finding in scan_skill(skill).findings
                       if finding.action is Action.REVIEW]
    decisions = write_decisions(
        tmp_path / "decisions.json", {finding.id: "approve" for finding in review_findings})

    generalize_skill(skill, output, decisions_path=decisions)

    text = (output / "generalized-skill/settings.yaml").read_text(encoding="utf-8")
    assert "project_id: {{config.project_id}}" in text
    assert "account_id: {{config.account_id}}" in text
    example = read_json(output / "config.example.json")
    assert example == {"account_id": "", "project_id": ""}


def test_report_has_safe_review_details_and_residuals(tmp_path):
    source_value = "project-42-private"
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "A safe skill.\n",
        "settings.yaml": f"project_id: {source_value}\n"
    })
    output = tmp_path / "result"

    response = generalize_skill(skill, output)

    report_text = (output / "findings.json").read_text(encoding="utf-8")
    report = json.loads(report_text)
    assert source_value not in report_text and source_value not in json.dumps(response)
    assert response["status"] == "partial"
    [unresolved] = response["unresolved"]
    assert set(unresolved) >= {"id", "file", "line", "column", "category", "rule", "detector",
                               "confidence", "original_action", "action", "status", "sensitive"}
    assert report["unresolved_review_findings"][0]["status"] == "review"
    [residual] = report["residual_findings"]
    assert residual["status"] == "expected_review"
    assert residual["confidence"] == 0.6
    assert report["findings"][0]["action"] == "review"
    assert response["counts"]["unexpected_residual_findings"] == 0


def test_approved_values_that_remain_are_reported_without_values(tmp_path, monkeypatch):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "A safe skill.\n",
        "settings.json": '{"api_token": "' + GENERIC_SECRET + '"}\n'
    })
    monkeypatch.setattr(pipeline, "replace_spans", lambda text, replacements: text)
    output = tmp_path / "result"

    response = pipeline.generalize_skill(skill, output)

    report_text = (output / "findings.json").read_text(encoding="utf-8")
    report = json.loads(report_text)
    assert response["status"] == "partial"
    assert response["counts"]["approved_values_remaining"] == 1
    assert "1 copies of approved values remain in the output" in response["warnings"]
    assert report["validation"]["approved_values_replaced"] is False
    [row] = report["approved_values_remaining"]
    assert set(row) == {"id", "file", "line", "category"}
    assert_not_leaked([GENERIC_SECRET], report_text, json.dumps(response))


def test_a_value_detected_in_every_file_leaves_no_copy(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Mail user@company.ca.\n",
        "notes.txt": "The owner is user@company.ca\n",
    })
    output = tmp_path / "result"
    response = generalize_skill(skill, output)
    # Both copies are detected, so both are replaced and nothing remains.
    assert response["counts"]["approved_values_remaining"] == 0


def test_invalid_review_decisions_are_rejected(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "A safe skill.\n",
        "settings.yaml": "project_id: project-42\n",
        "conf.json": '{"api_token": "' + GENERIC_SECRET + '"}\n',
    })
    findings = scan_skill(skill).findings
    review = next(item for item in findings if item.action is Action.REVIEW)
    replace = next(item for item in findings if item.action is Action.REPLACE)

    for index, payload in enumerate((
        {"unknown-finding": "approve"},
        {review.id: "replace"},
        {replace.id: "skip"},
        [review.id],
    )):
        decisions = write_decisions(tmp_path / f"decisions-{index}.json", payload)
        output = tmp_path / f"out-{index}"
        result = generalize_skill(skill, output, decisions_path=decisions)
        assert result["status"] == "error" and "decisions" in result["error"]
        assert not output.exists()


def test_malformed_decisions_error_does_not_echo_file_contents(tmp_path):
    secret_text = "sensitive-project-value"
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "Safe instructions."})
    decisions = tmp_path / "decisions.json"
    decisions.write_text('{ "oops": "' + secret_text, encoding="utf-8")

    result = generalize_skill(skill, tmp_path / "result", decisions_path=decisions)
    assert result["status"] == "error" and "decisions" in result["error"]
    assert secret_text not in json.dumps(result)


def test_extra_findings_can_be_approved_and_are_sensitive(tmp_path, clean_registry):
    clean_registry["laya"] = fake_extra(name="laya", value="Alex Rivera", label="person name")
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "Contact Alex Rivera for support.\n"})
    output = tmp_path / "result"
    response = generalize_skill(skill, output)

    report_text = (output / "findings.json").read_text(encoding="utf-8")
    report = json.loads(report_text)
    assert "Alex Rivera" not in report_text and "Alex Rivera" not in json.dumps(response)
    assert response["detectors"] == ["regex", "laya"]
    assert report["detectors"] == ["regex", "laya"]
    [finding] = [row for row in report["findings"] if row["detector"] == "laya"]
    assert finding["rule"] == "laya:person_name"
    assert (finding["action"], finding["status"]) == ("review", "review")
    assert response["status"] == "partial"

    decisions = write_decisions(tmp_path / "decisions.json", {finding["id"]: "approve"})
    approved = tmp_path / "approved"
    response = generalize_skill(skill, approved, decisions_path=decisions)
    text = (approved / "generalized-skill/SKILL.md").read_text(encoding="utf-8")
    assert "Alex Rivera" not in text
    [key] = read_json(approved / "config.example.json")
    assert f"{{{{config.{key}}}}}" in text
    schema = read_json(approved / "config.schema.json")
    assert schema["properties"][key]["sensitive"] is True
    assert response["status"] == "ok"


def test_regex_finding_wins_when_an_extra_reports_the_same_span(tmp_path, clean_registry):
    email = "user@company.ca"
    clean_registry["laya"] = fake_extra(name="laya", value=email, label="person name")
    skill = write_skill(tmp_path / "skill", {"SKILL.md": f"Contact {email}.\n"})
    output = tmp_path / "result"
    generalize_skill(skill, output)
    report = read_json(output / "findings.json")
    [row] = report["findings"]
    assert row["category"] == "email"


def test_unscanned_files_are_copied_unchanged_and_reported(tmp_path):
    png = b"\x89PNG\x00not text"
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "A safe skill.\n",
        "assets/private.png": png,
        "LICENSE": "MIT\n",
    })
    output = tmp_path / "result"

    response = generalize_skill(skill, output)

    assert response["status"] == "ok"
    generated = output / "generalized-skill"
    assert sorted(item.relative_to(generated).as_posix()
                  for item in generated.rglob("*") if item.is_file()) == [
        "LICENSE", "SKILL.md", "assets/private.png"]
    assert (generated / "assets/private.png").read_bytes() == png
    report = read_json(output / "findings.json")
    assert report["scanned_files"] == ["SKILL.md"]
    skipped = [{"path": "LICENSE", "reason": "unsupported"},
               {"path": "assets/private.png", "reason": "unsupported"}]
    assert report["skipped_files"] == skipped
    assert report["copied_unchecked"] == skipped
    assert ("2 file(s) copied without being checked (2 unsupported): LICENSE, assets/private.png"
            in response["warnings"])


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="needs POSIX symlinks")
def test_symlinks_are_never_copied(tmp_path):
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"\x89PNG\x00secret")
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "A safe skill.\n"})
    (skill / "logo.png").symlink_to(outside)
    output = tmp_path / "result"

    response = generalize_skill(skill, output)

    assert not (output / "generalized-skill/logo.png").exists()
    assert response["counts"]["files_copied_unchecked"] == 0


def test_too_large_supporting_file_is_copied_unchanged_even_when_output_grows(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "contact: a@b.co\n",
        "references/big.md": "x" * 20 + "\n",
    })
    output = tmp_path / "result"

    response = generalize_skill(skill, output, max_file_bytes=18)

    # Text that was not checked may still hold a value: the template is not fully generalized.
    assert response["status"] == "partial"
    assert "references/big.md" in response["message"]
    assert (output / "generalized-skill/references/big.md").read_text(encoding="utf-8") == (
        "x" * 20 + "\n")
    report = read_json(output / "findings.json")
    assert report["copied_unchecked"] == [{"path": "references/big.md", "reason": "too_large"}]
    assert ("1 file(s) copied without being checked (1 too_large): references/big.md"
            in response["warnings"])


def test_no_skill_md_is_an_error_and_writes_nothing(tmp_path):
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "notes.md").write_text("Contact user@company.ca\n", encoding="utf-8")
    output = tmp_path / "result"

    response = generalize_skill(skill, output)

    assert response["status"] == "error"
    assert "no SKILL.md" in response["error"]
    assert not output.exists()


def test_a_file_over_the_file_limit_is_not_partial_because_personalize_fills_it(
        tmp_path, monkeypatch):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "Contact user@company.ca\n" * 5})
    monkeypatch.setattr(pipeline, "MAX_FILE_BYTES", 60)
    output = tmp_path / "result"

    response = generalize_skill(skill, output)

    assert response["status"] == "ok"
    assert not any("byte limit" in w for w in response["warnings"])
    report = read_json(output / "findings.json")
    assert "files_too_large_to_personalize" not in report["validation"]


def test_existing_placeholders_are_kept_out_of_the_schema_without_key_collisions(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Use {{config.contact_email}} and contact user@company.ca.\n"
    })
    output = tmp_path / "result"

    response = generalize_skill(skill, output)
    assert response["status"] == "ok"
    assert ("1 placeholders already in the source were left as they are and are not in "
            "the config schema") in response["warnings"]

    generalized = (output / "generalized-skill/SKILL.md").read_text(encoding="utf-8")
    assert generalized == "Use {{config.contact_email}} and contact {{config.contact_email_2}}.\n"
    schema = read_json(output / "config.schema.json")
    example = read_json(output / "config.example.json")
    assert set(schema["properties"]) == {"contact_email_2"}  # the new one only
    assert example == {"contact_email_2": ""}
    assert read_json(output / "findings.json")["existing_placeholders"] == ["contact_email"]

    # A rerun on its own output finds nothing new and declares nothing.
    rerun_output = tmp_path / "rerun"
    rerun = generalize_skill(output / "generalized-skill", rerun_output)
    assert rerun["status"] == "ok"
    assert read_json(rerun_output / "config.schema.json")["properties"] == {}
    assert (rerun_output / "generalized-skill/SKILL.md").read_text(encoding="utf-8") == generalized


def test_output_scan_uses_expanded_limits_for_larger_placeholders(tmp_path):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "contact: a@b.co\n"})
    output = tmp_path / "result"

    response = generalize_skill(skill, output, max_file_bytes=17, max_total_bytes=17)

    assert response["status"] == "ok"
    report = read_json(output / "findings.json")
    assert "{{config.contact_email}}" in (
        output / "generalized-skill/SKILL.md").read_text(encoding="utf-8")
    assert report["validation"]["residual_detection_ran"] is True
    assert response["counts"]["residual_findings"] == 0


def test_same_value_in_skipped_finding_does_not_flag_replaced_span(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "A safe skill.\n",
        "settings.yaml": "project_id: shared-42\naccount_id: shared-42\n"
    })
    findings = scan_skill(skill).findings
    project = next(item for item in findings if item.name == "project_id")
    account = next(item for item in findings if item.name == "account_id")
    decisions = write_decisions(
        tmp_path / "decisions.json", {project.id: "approve", account.id: "skip"})
    output = tmp_path / "result"

    response = generalize_skill(skill, output, decisions_path=decisions)

    report = read_json(output / "findings.json")
    assert response["counts"]["approved_values_remaining"] == 0
    assert report["validation"]["approved_values_replaced"] is True
    assert response["status"] == "ok"


def test_skipped_reviews_are_not_double_counted_as_unexpected_residuals(tmp_path):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "A safe skill.\n", "settings.yaml": "project_id: project-42\n"})
    [finding] = scan_skill(skill).findings
    decisions = write_decisions(tmp_path / "decisions.json", {finding.id: "skip"})
    output = tmp_path / "result"

    response = generalize_skill(skill, output, decisions_path=decisions)

    assert response["counts"]["unexpected_residual_findings"] == 0
    assert not any("were not expected" in warning for warning in response["warnings"])
    assert response["warnings"] == []


def test_single_file_input_allows_sibling_output_directory(tmp_path):
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("A safe standalone skill.\n", encoding="utf-8")
    output = tmp_path / "out"

    result = generalize_skill(skill_file, output)

    assert result["status"] == "ok"
    assert (output / "generalized-skill/SKILL.md").is_file()
    assert skill_file.read_text(encoding="utf-8") == "A safe standalone skill.\n"


@pytest.mark.skipif(os.name != "posix", reason="executable bits are POSIX-specific")
def test_generated_bundle_preserves_executable_mode_without_special_bits(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Run scripts/run.sh.\n",
        "scripts/run.sh": "#!/bin/sh\necho ready\n",
    })
    script = skill / "scripts/run.sh"
    script.chmod(0o755 | stat.S_ISGID)
    output = tmp_path / "result"

    generalize_skill(skill, output)

    mode = stat.S_IMODE((output / "generalized-skill/scripts/run.sh").stat().st_mode)
    assert mode == stat.S_IMODE(script.stat().st_mode) & 0o777
    assert mode & stat.S_IXUSR
    assert not mode & stat.S_ISGID


def test_interruption_removes_staging_and_new_parent_directories(tmp_path, monkeypatch):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "A safe skill.\n"})
    output = tmp_path / "new-parent" / "nested" / "result"

    def interrupt(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(pipeline, "_copy_inventory", interrupt)
    with pytest.raises(KeyboardInterrupt):
        generalize_skill(skill, output)

    assert not (tmp_path / "new-parent").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["skill"]


@pytest.mark.skipif(os.name != "posix", reason="directory modes are POSIX-specific")
def test_staging_output_permissions_follow_umask(tmp_path):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "A safe skill.\n"})
    output = tmp_path / "result"
    old_umask = os.umask(0o027)
    try:
        generalize_skill(skill, output)
    finally:
        os.umask(old_umask)

    assert stat.S_IMODE(output.stat().st_mode) == 0o750
    assert stat.S_IMODE((output / "generalized-skill").stat().st_mode) == 0o750


@pytest.mark.skipif(os.name != "posix", reason="symlinks need privileges on Windows")
def test_pipeline_rejects_symlink_output_and_skill_paths(tmp_path):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "Safe instructions."})
    real_output = tmp_path / "real-output"
    real_output.mkdir()
    link_output = tmp_path / "linked-output"
    link_output.symlink_to(real_output, target_is_directory=True)

    result = generalize_skill(skill, link_output)
    assert result["status"] == "error" and "symlink" in result["error"]
    assert list(real_output.iterdir()) == []

    link_skill = tmp_path / "linked-skill"
    link_skill.symlink_to(skill, target_is_directory=True)
    result = generalize_skill(link_skill, tmp_path / "out")
    assert result["status"] == "error" and "symlink" in result["error"]
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("standalone", [False, True])
def test_oversized_skill_md_is_refused_without_creating_output(tmp_path, standalone):
    from metaskill.generalize.inventory import MAX_FILE_BYTES

    skill = write_skill(tmp_path / "skill", {"SKILL.md": "x" * (MAX_FILE_BYTES + 1)})
    source = skill / "SKILL.md" if standalone else skill
    output = tmp_path / "new-parent" / "result"
    result = generalize_skill(source, output)
    assert result["status"] == "error"
    assert "SKILL.md" in result["error"] and "too_large" in result["error"]
    assert not output.parent.exists()
    assert (skill / "SKILL.md").stat().st_size == MAX_FILE_BYTES + 1


@pytest.mark.parametrize("body", [b"bad\xffencoding", b"binary\x00content", b"x" * 33])
def test_skipped_root_skill_md_is_refused_even_with_readable_supporting_files(tmp_path, body):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": body, "scripts/run.py": "print('hello')\n",
    })
    output = tmp_path / "result"
    output.mkdir()  # refusal must leave an existing empty destination alone
    result = generalize_skill(skill, output, max_file_bytes=32)
    assert result["status"] == "error" and "SKILL.md" in result["error"]
    assert list(output.iterdir()) == []


def test_inventory_with_no_readable_supported_sources_is_refused(tmp_path):
    skill = tmp_path / "skill"
    (skill / "assets").mkdir(parents=True)
    (skill / "assets/logo.png").write_bytes(b"image")
    output = tmp_path / "result"
    result = generalize_skill(skill, output)
    assert result["status"] == "error" and "no readable supported source files" in result["error"]
    assert not output.exists()


def bare_skill(root, files):
    """A skill with exactly *files*: unlike write_skill, no SKILL.md is added."""
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


@pytest.mark.parametrize("files", [
    {"scripts/run.py": "print('hello')\n"},
    {"docs/SKILL.md": "Instructions in a subfolder.\n", "scripts/run.py": "print('hello')\n"},
])
def test_a_skill_without_a_top_level_skill_md_is_refused(tmp_path, files):
    skill = bare_skill(tmp_path / "skill", files)
    output = tmp_path / "result"
    output.mkdir()
    result = generalize_skill(skill, output)
    assert result["status"] == "error" and "no SKILL.md at the top" in result["error"]
    assert list(output.iterdir()) == []


def test_a_standalone_file_not_named_skill_md_is_refused(tmp_path):
    notes = bare_skill(tmp_path / "skill", {"notes.md": "Mail user@company.ca.\n"}) / "notes.md"
    result = generalize_skill(notes, tmp_path / "result")
    assert result["status"] == "error" and "no SKILL.md at the top" in result["error"]
    assert not (tmp_path / "result").exists()


def test_a_lowercase_skill_md_is_the_entry_point(tmp_path):
    skill = bare_skill(tmp_path / "skill", {"skill.md": "A safe skill.\n"})
    assert [p.name for p in skill.iterdir()] == ["skill.md"]
    assert generalize_skill(skill, tmp_path / "result")["status"] == "ok"


def test_an_unreadable_skill_md_in_a_subfolder_does_not_block_generalization(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "A safe skill.\n", "docs/SKILL.md": b"bad\xffencoding",
    })
    output = tmp_path / "result"
    result = generalize_skill(skill, output)
    assert result["status"] == "partial" and "docs/SKILL.md" in result["message"]
    assert "skipped files: 1 not_utf8" in result["warnings"]
    # A supporting file, so it is copied unchanged and listed as unchecked (#42), not refused.
    assert (output / "generalized-skill/docs/SKILL.md").read_bytes() == b"bad\xffencoding"
    assert ("1 file(s) copied without being checked (1 not_utf8): docs/SKILL.md"
            in result["warnings"])


def test_tool_does_not_report_success_for_an_oversized_skill_md(tmp_path):
    from metaskill.generalize.inventory import MAX_FILE_BYTES

    skill = write_skill(tmp_path / "skill", {"SKILL.md": "x" * (MAX_FILE_BYTES + 1)})
    output = tmp_path / "result"
    result = json.loads(tools.metaskill({"operation": "generalize", "skill_path": str(skill),
                                       "output_path": str(output)}))
    assert result["status"] == "error" and result["success"] is False
    assert not output.exists()


def test_classifier_attaches_per_finding_suggestions_without_leaking_values(host_skill, out):
    fake = FakeClassifier()
    result = pipeline.generalize_skill(str(host_skill), out, classifier=fake)
    report = read_json(pipeline.Path(out) / "findings.json")

    assert "grafana.corp" not in json.dumps(report)
    assert EMAIL not in json.dumps(report)

    [unresolved] = result["unresolved"]
    assert unresolved["classification"] == {
        "label": "organization",
        "replace": True,
        "config_key": "organization_host",
    }
    assert report["unresolved_review_findings"] == result["unresolved"]

    by_action = {row["action"]: row for row in report["findings"]}
    assert "classification" not in by_action["replace"]
    assert by_action["review"]["classification"] == {
        "label": "organization",
        "replace": True,
        "config_key": "organization_host",
    }


def test_placeholder_pattern_caps_keys_at_64_characters():
    from metaskill.generalize.config import PLACEHOLDER_PATTERN

    key64 = "a" + "b" * 63
    key65 = "a" + "b" * 64
    assert PLACEHOLDER_PATTERN.fullmatch(f"{{{{config.{key64}}}}}") is not None
    assert PLACEHOLDER_PATTERN.fullmatch(f"{{{{config.{key65}}}}}") is None



# --- Login and settings files ------------------------------------------------------------
# Built at run time, like skill_fixtures.secrets, so no secret scanner flags this source.
LOGIN_SECRET = "Xq7!pL2" + "@vR9#mK4z"


@pytest.mark.parametrize("name, text", [
    (".envrc", f"export DB_PASSWORD='{LOGIN_SECRET}'\n"),
    (".netrc", f"machine api.example.net login dana password {LOGIN_SECRET}\n"),
    (".netrc", f"machine api.example.net\n  login dana\n  password {LOGIN_SECRET}\n"),
    ("_netrc", f"machine api.example.net login dana password {LOGIN_SECRET}\n"),
    (".pgpass", f"db.example.net:5432:app:dana:{LOGIN_SECRET}\n"),
    (".git-credentials", f"https://dana:{LOGIN_SECRET}@github.com\n"),
    ("credentials", f"[default]\naws_secret_access_key = {LOGIN_SECRET}\n"),
    ("app.conf", f"password = {LOGIN_SECRET}\n"),
    ("db.properties", f"db.password={LOGIN_SECRET}\n"),
    ("settings.xml", f"<server><id>nexus</id><password>{LOGIN_SECRET}</password></server>\n"),
    ("secrets.xml", f'<cfg><ns:apiKey type="x">{LOGIN_SECRET}</ns:apiKey></cfg>\n'),
    # XML outside an element's text: CDATA, .NET key/value pairs (either order), name/value
    # entries, a secret-named attribute, and a connection string's Password=.
    ("cdata.xml", f"<cfg><password><![CDATA[{LOGIN_SECRET}]]></password></cfg>\n"),
    ("web.xml", f'<appSettings><add key="ApiKey" value="{LOGIN_SECRET}"/></appSettings>\n'),
    ("app.xml", f"<appSettings><add value='{LOGIN_SECRET}' key='DbPassword' /></appSettings>\n"),
    ("ant.xml", f'<project><property name="db.password" value="{LOGIN_SECRET}"/></project>\n'),
    ("conn.xml", f'<db user="dana" password="{LOGIN_SECRET}"/>\n'),
    ("dotnet.xml", '<connectionStrings><add name="Db" connectionString="Server=db;User Id=dana;'
                   f'Password={LOGIN_SECRET};"/></connectionStrings>\n'),
], ids=lambda value: value if "\n" not in value else "")  # the file name, never the secret
def test_login_and_settings_files_are_scanned(tmp_path, name, text):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "Deploy it.\n", name: text})
    output = tmp_path / "result"
    result = generalize_skill(skill, output)
    written = (output / "generalized-skill" / name).read_text(encoding="utf-8")
    assert_not_leaked([LOGIN_SECRET], written, json.dumps(result),
                      (output / "findings.json").read_text(encoding="utf-8"))
    assert read_json(output / "findings.json")["copied_unchecked"] == []


@pytest.mark.parametrize("name, text", [
    ("settings.xml", "<policy><passwordPolicy>strict</passwordPolicy></policy>\n"),  # a setting
    ("settings.xml", "<server><password>${env.NEXUS_PASSWORD}</password></server>\n"),
    (".pgpass", "# host:port:db:user:password\n"),  # a comment
    (".pgpass", f"  # db.example.net:5432:app:dana:{LOGIN_SECRET}\n"),  # an indented comment
    ("app.xml", '<add key="Theme" value="dark1234"/><add key="tokenExpiry" value="3600"/>\n'),
    ("app.xml", '<add name="Db" connectionString="Server=db;Password=$(DB_PASSWORD)"/>\n'),
    (".netrc", "machine api.example.net login dana\n"),  # no password in it
], ids=lambda value: value if "\n" not in value else "")  # the file name, never the text
def test_login_file_shapes_without_a_secret(tmp_path, name, text):
    skill = write_skill(tmp_path / "skill", {"SKILL.md": "Deploy it.\n", name: text})
    findings = [f for f in scan_skill(skill).findings if f.file == name]
    assert not [f for f in findings if f.rule in ("xml_secret", "pgpass_password",
                                                  "netrc_password")]


def test_an_xml_password_is_escaped_when_personalized(tmp_path):
    from metaskill.personalize import personalize_skill
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Deploy it.\n",
        "settings.xml": f"<server><password>{LOGIN_SECRET}</password></server>\n"})
    generalize_skill(skill, tmp_path / "template")
    [key] = read_json(tmp_path / "template" / "config.example.json")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({key: 'a&b<c>"d'}), encoding="utf-8")
    result = personalize_skill(tmp_path / "template", config, tmp_path / "mine")
    assert result["status"] == "ok", result
    written = (tmp_path / "mine" / "personalized-skill" / "settings.xml").read_text(encoding="utf-8")
    assert "a&amp;b&lt;c&gt;&quot;d" in written  # escaped where the placeholder stood
    import xml.etree.ElementTree as ElementTree
    assert ElementTree.fromstring(written).find("password").text == 'a&b<c>"d'


def test_an_unchecked_text_file_is_named_and_makes_the_run_partial(tmp_path):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Deploy it.\n", "deploy.bat": "set TOKEN=example\n",
        "LICENSE": "MIT\n", "logo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"})
    result = generalize_skill(skill, tmp_path / "result")
    assert result["status"] == "partial"
    assert "1 text file was copied without being checked" in result["message"]
    assert "deploy.bat" in result["message"]
    assert "LICENSE" not in result["message"] and "logo.png" not in result["message"]
    assert any(w.endswith("LICENSE, deploy.bat, logo.png") for w in result["warnings"])


@pytest.mark.parametrize("name", [
    "COPYING", "README", "README.rst", "CHANGELOG", "icon.svg", "style.css", ".gitattributes",
])
def test_files_that_hold_no_setup_leave_the_run_ok(tmp_path, name):
    skill = write_skill(tmp_path / "skill", {
        "SKILL.md": "Deploy it.\n", name: "Plain text.\n",
        "logo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"})
    result = generalize_skill(skill, tmp_path / "result")
    assert result["status"] == "ok"
    assert any(name in w for w in result["warnings"])  # still named as unchecked


def test_cdata_and_comments_take_a_value_as_it_is(tmp_path):
    from metaskill.personalize.transform import substitute
    text = ("<a><password><![CDATA[{{config.p}}]]></password><!-- {{config.p}} -->"
            '<v x="{{config.p}}">{{config.p}}</v></a>')
    written = substitute(text, {"p": "a&b]]>c"}, "settings.xml").text
    assert "<!-- a&b]]>c -->" in written  # a comment is not parsed
    import xml.etree.ElementTree as ElementTree
    root = ElementTree.fromstring(written)
    assert root.find("password").text == root.find("v").text == root.find("v").get("x") == "a&b]]>c"
