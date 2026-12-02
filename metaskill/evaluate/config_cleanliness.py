"""Configuration Cleanliness (docs/evaluate/config_cleanliness.md).

Hand-written, hash-pinned evidence decides where there is any (the bundled pilot skills): a confirmed
Separation failure scores 0, a fully reviewed reference 1. Every other skill is scored on Separation by
config_separation.py when a judge model is available: what in the skill belongs to the one user or
organization it was written for. Separation asks JUDGE_MODEL itself, whatever judge_model is, since a
smaller model misses most values; where Hermes refuses that model it runs on the shared judge and says so. That score is `partial`, as Documentation, Integrity and Necessary
setup are not scored without reviewed evidence. Without a judge the dimension is skipped, with the
deterministic findings it always reports (config-checks, config-evidence).
"""

import json
from collections.abc import Iterable
from dataclasses import asdict
from typing import Any

from . import config_separation
from .config_checks import FixedSettingEvidence, check_configuration
from .config_evidence import collect_configuration_evidence
from .golden.config_evidence import configuration_evidence, reference_usage
from .judge import Judge, JudgeUnavailable
from .models import Dimension, DimensionScore, EvaluationConfig, Finding, Severity, Skill, Status

# Version of how this dimension is scored, recorded as ReportMeta.config_cleanliness_version: scores from
# different versions do not compare. 1: hand-written evidence only (other skills unscored). 2: Separation
# found by config_separation.py for every skill, when a judge is available.
METHOD_VERSION = "2"

# The model Separation asks, whatever judge_model is: gpt-5.4-nano missed most real values in the
# measurement (benchmarks/config_separation), gpt-5.4-mini met the bar. Hermes only allows it with
# plugins.entries.metaskill.llm.allow_model_override; otherwise Separation falls back to the shared judge.
JUDGE_MODEL = "gpt-5.4-mini"

SCHEMA_NAME = "config.schema.json"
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
    task: str | None = None,
) -> DimensionScore:
    """Configuration Cleanliness for one skill. Hand-written evidence decides where there is any;
    otherwise Separation is scored by a judge of its own on JUDGE_MODEL, built on `llm` (through `task`,
    the auxiliary task, where Hermes registered it). If Hermes refuses that model, or there is no `llm`,
    `judge` (the run's shared Judge) is used, or one on judge_model. Other judge errors propagate, as for
    Clarity: evaluate reports them on the dimension. The own judge's model and tokens are recorded on the
    score; the shared judge's are totalled by evaluate."""
    schema, schema_detail = _schema(skill)
    discovered = collect_configuration_evidence(skill)
    schema_detail += " " + discovered.detail
    pilot_fixed, unused = configuration_evidence(skill)
    fixed_settings = (*fixed_settings, *pilot_fixed)
    reviewed_usage = reference_usage(skill)
    if consumed_settings is None:
        consumed_settings = reviewed_usage
        usage_complete = reviewed_usage is not None
    if not fixed_settings and reviewed_usage is None:
        schema_detail += " No reviewed profile-variability evidence supplied."
    if consumed_settings is None:
        schema_detail += " Necessary Setup needs a complete usage inventory."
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
    if schema is not None and reviewed_usage is not None and not any(f.source == "config-checks" for f in findings):
        return DimensionScore(
            dimension=Dimension.CONFIG_CLEANLINESS,
            value=1.0,
            status=Status.OK,
            reason="All four Configuration Cleanliness properties pass for the reviewed reference.",
            detail="The required organization is documented, consumed, and supplied through configuration.",
            findings=findings,
        )
    if judge is None and llm is None:
        return DimensionScore(
            dimension=Dimension.CONFIG_CLEANLINESS,
            value=None,
            status=Status.SKIPPED,
            reason="Configuration Cleanliness score unavailable: incomplete coverage.",
            detail=schema_detail + " Separation needs a judge model, and none is available.",
            findings=findings,
        )
    note = ""
    if llm is not None:
        own = Judge(llm, task=task, provider=config.judge_provider, model=JUDGE_MODEL,
                    retries=config.judge_retries, max_chars=config.judge_max_chars)
        own.backoff = getattr(judge, "backoff", None)  # the run's rate-limit pause and retries
        try:
            return _recorded(_separation(skill, own, findings), own)
        except JudgeUnavailable as e:
            why = (f"Hermes did not allow it: set allow_model_override: true and allowed_models: "
                   f"[{JUDGE_MODEL}] under plugins.entries.metaskill.llm in config.yaml"
                   if isinstance(e.__cause__, PermissionError) else str(e))
            note = (f" Separation asks {JUDGE_MODEL}, which was not available ({why}); it ran on the "
                    "shared judge model instead, which may find fewer values.")
    if judge is None:  # tests and direct calls: no shared judge
        judge = Judge(llm, task=task, provider=config.judge_provider, model=config.judge_model,
                      retries=config.judge_retries, max_chars=config.judge_max_chars)
        result = _recorded(_separation(skill, judge, findings), judge)
    else:
        result = _separation(skill, judge, findings)
    result.detail += note
    return result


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
        status=Status.PARTIAL,
        reason=reason,
        detail="Separation only: Documentation, Integrity and Necessary setup need reviewed evidence. "
               "Organization and person names are listed for review, not scored." + seen,
        findings=findings,
    )


def _kind(cls: Any) -> str:
    """The class of a counted value in plain words: "replaced by generalize: credential" is a credential."""
    return str(cls).rsplit(": ", 1)[-1].replace("_", " ")


def _rule(cls: Any) -> str:
    return "fixed-" + "-".join(_kind(cls).split())
