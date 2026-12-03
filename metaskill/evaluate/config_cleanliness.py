"""Configuration Cleanliness (docs/evaluate/config_cleanliness.md).

The score is Separation: whether values that belong to the one user or organization a skill was written for
are written into it, where another user would have to edit the skill to change them. Hand-written, hash-pinned
evidence decides where there is any (the bundled pilot skills): a confirmed Separation failure scores 0, the
reviewed reference 1. Every other skill is scored by config_separation.py on the run's judge model
(judge_model), as Clarity is, so it works with whatever model the user's Hermes uses. Without a judge the
dimension is skipped.

Documentation, integrity and necessary-setup checks (config-checks, config-evidence) still run and are reported
as findings, but do not change the score: they need reviewed evidence that only the pilot skills have.
"""

import json
from collections.abc import Iterable
from dataclasses import asdict
from typing import Any

from . import config_separation
from .config_checks import FixedSettingEvidence, check_configuration
from .config_evidence import collect_configuration_evidence
from .golden.config_evidence import configuration_evidence, reference_usage
from .judge import Judge
from .models import Dimension, DimensionScore, EvaluationConfig, Finding, Severity, Skill, Status

# Version of how this dimension is scored, recorded as ReportMeta.config_cleanliness_version: scores from
# different versions do not compare. 1: hand-written evidence only (other skills unscored). 2: Separation
# found by config_separation.py for every skill, when a judge is available, marked partial. 3: the dimension
# is Separation alone; the other checks are findings only, and the pilot reference scores 1 on Separation.
METHOD_VERSION = "3"

SCHEMA_NAME = "config.schema.json"
# Said wherever the score is read, so documentation and integrity findings are not taken as counted.
_NOT_SCORED = " Documentation, integrity and setup findings are reported, not scored."
MAX_SCHEMA_BYTES = 256 * 1024


def _schema(skill: Skill) -> tuple[dict | None, str]:
    path = skill.path / SCHEMA_NAME
    try:
        if path.is_symlink():
            return None, "Schema is a symlink."
        if not path.is_file():
            return None, "No bundled configuration schema."
        with path.open("rb") as stream:
            raw = stream.read(MAX_SCHEMA_BYTES + 1)
        if len(raw) > MAX_SCHEMA_BYTES:
            return None, "Schema exceeds the size limit."
        schema = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None, "Bundled configuration schema could not be read as JSON."
    if not isinstance(schema, dict):
        return None, "Bundled configuration schema is not a JSON object."
    if not isinstance(schema.get("required"), list) or not isinstance(schema.get("properties"), dict):
        return None, "Schema does not declare top-level required properties."
    return schema, "Checked descriptions on declared top-level required properties."


def score(
    skill: Skill,
    config: EvaluationConfig,
    llm: object = None,
    judge: Judge | None = None,
    *,
    fixed_settings: Iterable[FixedSettingEvidence] = (),
    consumed_settings: frozenset[str] | None = None,
    usage_complete: bool = False,
) -> DimensionScore:
    """Configuration Cleanliness for one skill. Hand-written evidence decides where there is any;
    otherwise Separation is scored with `judge` (the run's shared Judge, on judge_model), or a judge built
    on `llm` when there is none (tests, direct calls). Judge errors propagate, as for Clarity: evaluate
    reports them on the dimension. The shared judge's model and tokens are totalled by evaluate; a judge
    built here records its own on the score."""
    schema, schema_detail = _schema(skill)
    discovered = collect_configuration_evidence(skill)
    schema_detail += " " + discovered.detail
    pilot_fixed, unused = configuration_evidence(skill)
    fixed_settings = (*fixed_settings, *pilot_fixed)
    reviewed_usage = reference_usage(skill)
    if consumed_settings is None:
        consumed_settings = reviewed_usage
        usage_complete = reviewed_usage is not None
    findings = check_configuration(
        schema=schema, skill_text=skill.body, fixed_settings=fixed_settings,
        consumed_settings=consumed_settings, usage_complete=usage_complete,
    )
    findings.extend(discovered.findings)
    properties = schema.get("properties", {}) if schema is not None else {}
    for name in unused:
        if name in properties:
            pointer = name.replace("~", "~0").replace("/", "~1")
            findings.append(Finding(
                dimension=Dimension.CONFIG_CLEANLINESS,
                category="integrity",
                severity=Severity.LOW,
                source="config-checks",
                rule="unused-pilot-setting",
                quote="",
                location=f"{SCHEMA_NAME}#/properties/{pointer}",
                message="The instruction-only pilot declares a setting with no consumer.",
            ))
    # A confirmed portability failure fixes the maximum score at zero,
    # even when the remaining properties have incomplete evidence.
    if any(f.rule == "fixed-profile-setting" for f in findings):
        return DimensionScore(
            dimension=Dimension.CONFIG_CLEANLINESS,
            value=0.0,
            status=Status.OK,
            reason="Confirmed Separation failure: the skill cannot adapt across intended profiles.",
            detail=schema_detail,
            findings=findings,
        )
    if schema is not None and reviewed_usage is not None:
        return DimensionScore(
            dimension=Dimension.CONFIG_CLEANLINESS,
            value=1.0,
            status=Status.OK,
            reason="Separation passes for the reviewed reference.",
            detail="Its one organization-specific setting is read from configuration, not written into the "
                   "skill." + _NOT_SCORED,
            findings=findings,
        )
    if judge is None and llm is None:
        return DimensionScore(
            dimension=Dimension.CONFIG_CLEANLINESS,
            value=None,
            status=Status.SKIPPED,
            reason="Not scored: Separation needs a judge model, and none is available.",
            detail=schema_detail,
            findings=findings,
        )
    if judge is None:  # tests and direct calls: no shared judge
        judge = Judge(llm, provider=config.judge_provider, model=config.judge_model,
                      retries=config.judge_retries, max_chars=config.judge_max_chars)
        return _recorded(_separation(skill, judge, findings), judge)
    return _separation(skill, judge, findings)


def _recorded(result: DimensionScore, judge: Judge) -> DimensionScore:
    """The score with the model and tokens of a judge evaluate does not total itself."""
    if judge.total_usage.calls:
        result.judge_model = judge.judge_model
        result.judge_usage = asdict(judge.total_usage)
    return result


def _separation(skill: Skill, judge: Judge, findings: list[Finding]) -> DimensionScore:
    """The Separation score from config_separation.py, with a finding per counted value and per value to
    review. Findings name the kind of value and where it is, never the value: the report must not repeat
    what generalize would replace (emails, paths, credentials)."""
    found = config_separation.score(skill, judge)
    if found.get("error"):
        return DimensionScore(
            dimension=Dimension.CONFIG_CLEANLINESS, value=None, status=Status.ERROR,
            reason="Not scored", detail=f"Separation could not run ({found['error']})", findings=findings)
    for entry in found["counted"]:
        more = len(entry.get("places") or ()) - 1
        also = f" It appears in {more} more place{'s' if more != 1 else ''}, counted once." if more > 0 else ""
        findings.append(Finding(
            dimension=Dimension.CONFIG_CLEANLINESS, category="separation", severity=Severity.MEDIUM,
            source="config-separation", rule=_rule(entry["class"]), quote="", location=entry["where"],
            message=f"A {_kind(entry['class'])} written into the skill belongs to the one user or organization "
                    "it was written for; another user would have to edit the skill to change it." + also))
    for entry in found["review"]:
        findings.append(Finding(
            dimension=Dimension.CONFIG_CLEANLINESS, category="separation", severity=Severity.INFO,
            source="config-separation", rule="value-to-review", quote="", location=entry["where"],
            message="A name or address the judge thought another user might change; not scored."))
    count = found["count"]
    left_out = found.get("left_out") or []
    seen = ""
    if left_out:
        shown = ", ".join(left_out[:5]) + (f" and {len(left_out) - 5} more" if len(left_out) > 5 else "")
        seen = (f" The judge saw only part of the skill (left out: {shown}); code still checked all of it for the "
                "shapes that count.")
    if left_out and count == 0:
        # Nothing found in part of the skill is not a clean skill: no score rather than a 1.0.
        return DimensionScore(
            dimension=Dimension.CONFIG_CLEANLINESS, value=None, status=Status.SKIPPED, reason="Not scored",
            detail="Separation found nothing, but the skill is larger than the judge's budget (judge_max_chars), "
                   "so a clean score would claim more than was checked." + seen,
            findings=findings)
    reason = ("Separation: nothing in the skill is one organization's own value." if count == 0 else
              f"Separation: {count} value{'s' if count != 1 else ''} only one organization would use.")
    return DimensionScore(
        dimension=Dimension.CONFIG_CLEANLINESS,
        value=found["separation"],
        status=Status.OK,
        reason=reason,
        detail="Organization and person names are listed for review, not scored." + _NOT_SCORED + seen
               + _ran_on(judge),
        findings=findings,
    )


def _ran_on(judge: Any) -> str:
    """Which model judged, where the score is read: the method has been measured on gpt-5.4-mini and
    gpt-6-luna, and a weaker model (gpt-5.4-nano) missed most values."""
    model = getattr(judge, "judge_model", "")
    if not isinstance(model, str) or not model:
        return ""
    return (f" Separation ran on {model}; it has been measured on gpt-5.4-mini and gpt-6-luna, and a "
            "weaker model may find fewer values (docs/evaluate/config_cleanliness.md).")


def _kind(cls: Any) -> str:
    """The class of a counted value in plain words: "replaced by generalize: credential" is a credential."""
    return str(cls).rsplit(": ", 1)[-1].replace("_", " ")


def _rule(cls: Any) -> str:
    return "fixed-" + "-".join(_kind(cls).split())
