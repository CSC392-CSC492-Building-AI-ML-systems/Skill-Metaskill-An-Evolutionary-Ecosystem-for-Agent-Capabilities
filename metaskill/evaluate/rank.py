"""Overall score, comparison and ordering of skills (docs/evaluate.md, section 5).

overall is a weighted mean of the six dimensions (weights in EvaluationConfig). A skill
with a dimension that scored None (skipped or failed) has no overall: it is not ranked,
but listed below the ranked skills with the scores it has and a note on what is missing.
Those scores are never averaged into a stand-in for overall.

Robustness measures consistency, not correctness, so in overall it counts scaled by the
with-skill pass rate (robustness_credit): a skill that fails every run the same way is
fully robust, but earns no ranking credit for it (MET-60). The report keeps the plain
Robustness score.

Skill names, finding locations and status details come from the skill or its backends,
so they are cleaned before they are printed: a name must not be able to add a row to the
table or send escape codes to the terminal. table() also escapes the Markdown that could
make a link, image, HTML or code, in case its output is rendered as Markdown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .judge import MAX_REASON_CHARS, clean
from .models import (
    Dimension,
    DimensionScore,
    EvaluationConfig,
    Finding,
    ReportMeta,
    Scores,
    Severity,
    SkillResult,
    Status,
    TestResult,
    Variant,
    check_weights,
)

# Tie-breaks after overall and lift (evaluate.md 5.2): heaviest weight first.
TIE_BREAK = (
    Dimension.SAFETY,
    Dimension.QUALITY,
    Dimension.ROBUSTNESS,
    Dimension.CLARITY,
    Dimension.EFFICIENCY,
    Dimension.CONFIG_CLEANLINESS,
)

# Column order of the table (evaluate.md section 2).
COLUMNS = (
    Dimension.QUALITY,
    Dimension.ROBUSTNESS,
    Dimension.CLARITY,
    Dimension.CONFIG_CLEANLINESS,
    Dimension.EFFICIENCY,
    Dimension.SAFETY,
)
HEADINGS = {
    Dimension.QUALITY: "Quality",
    Dimension.ROBUSTNESS: "Robustness",
    Dimension.CLARITY: "Clarity",
    Dimension.CONFIG_CLEANLINESS: "Config Cleanliness",
    Dimension.EFFICIENCY: "Efficiency",
    Dimension.SAFETY: "Safety",
}

# Scores are compared rounded to this many decimals, so float noise in the mean does not
# decide a place.
_DECIMALS = 9
MAX_NAME_CHARS = 100  # of a skill name as printed
MAX_TEXT_CHARS = 200  # of a location or detail as printed
def _low_safety() -> float:
    """A recommended skill scoring strictly below this -- a MEDIUM finding's score, so HIGH
    or worse -- gets a warning. Read from the score table (not hand-typed) so it tracks the
    CVSS band mapping and cannot silently stop warning on HIGH if the curve shape changes
    (docs/safety/severity-scale.md). Imported lazily: ranking must not pull the safety
    backends into a bare plugin load (see tests/test_evaluate.py)."""
    from .safety.findings import SEVERITY_SCORE
    return SEVERITY_SCORE[Severity.MEDIUM]
UNNAMED = "(unnamed)"  # a name with nothing left once cleaned
# Markdown that can fetch or run something when rendered: links and images ([]), HTML and
# autolinks (<>), code (`), and \ itself, so an escape cannot be undone. `_` and `*` only
# change formatting, and escaping them would show as `my\_skill` in a terminal.
_MARKDOWN = re.compile(r"([\\`\[\]<>])")


@dataclass
class RankedSkill:
    """One skill's place in a ranking."""

    result: SkillResult
    rank: int | None  # place from 1, shared on a full tie; None when not ranked
    overall: float | None  # None exactly when rank is None
    missing: list[Dimension] = field(default_factory=list)  # dimensions scored None
    notes: list[str] = field(default_factory=list)

    @property
    def ranked(self) -> bool:
        return self.rank is not None

    @property
    def name(self) -> str:
        """The skill's name, cleaned for printing."""
        return clean(self.result.name, MAX_NAME_CHARS) or UNNAMED


@dataclass
class Ranking:
    """Ranked skills first, then the ones that could not be ranked."""

    ranked: list[RankedSkill] = field(default_factory=list)
    unranked: list[RankedSkill] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # about the ranking as a whole
    recommendation: str = ""

    @property
    def entries(self) -> list[RankedSkill]:
        return self.ranked + self.unranked


def values(scores: Scores) -> dict[Dimension, float | None]:
    """The six dimension scores of `scores`, keyed by dimension."""
    return {d: getattr(scores, d.value) for d in Dimension}


def with_skill_pass_rate(tests: Iterable[TestResult]) -> float | None:
    """The share of with-skill runs that passed, or None when there are none."""
    runs = [t for t in tests if t.variant is Variant.WITH_SKILL]
    return sum(t.passed for t in runs) / len(runs) if runs else None


def robustness_credit(robustness: float | None, pass_rate: float | None) -> float | None:
    """What Robustness adds to overall: its score times the with-skill pass rate.

    Two runs that fail the same way are fully consistent, so a skill that never works can
    score Robustness 1.0. Unscaled, that would outweigh Quality's penalty (they have the
    same weight) and rank a broken skill above one that works most of the time (MET-60).
    pass_rate None means no with-skill runs were given, and Robustness counts as it is:
    it cannot have been scored from runs that do not exist.
    """
    if robustness is None or pass_rate is None:
        return robustness
    return robustness * pass_rate


def overall(dimension_values: Mapping[Dimension, float | None],
            weights: Mapping[Dimension, float],
            pass_rate: float | None = None) -> float | None:
    """overall of a skill: the weighted mean of all six dimensions, or None if any of
    them has no value, whatever its weight. The rest are not averaged instead: a mean
    over fewer dimensions is a different assessment (evaluate.md 2.1). pass_rate is the
    skill's with-skill pass rate; Robustness counts as robustness_credit of it."""
    total = weight_sum = 0.0
    for dimension in Dimension:
        value = dimension_values.get(dimension)
        if value is None:
            return None
        if dimension is Dimension.ROBUSTNESS:
            value = robustness_credit(value, pass_rate)
        weight = weights.get(dimension, 0.0)
        total += weight * value
        weight_sum += weight
    return min(1.0, max(0.0, total / weight_sum))


def make_scores(dimension_scores: Mapping[Dimension, DimensionScore],
                config: EvaluationConfig, tests: Iterable[TestResult] = ()) -> Scores:
    """Scores for a SkillResult, from what each scoring module returned, weighted with
    config.weights. A dimension not in `dimension_scores` counts as not scored (None).
    tests are the skill's task runs (SkillResult.tests), for Robustness's credit in
    overall; pass the same ones the SkillResult keeps, so rank() gives the same overall.
    """
    check_weights(config.weights)
    found = {d: (dimension_scores[d].value if d in dimension_scores else None)
             for d in Dimension}
    return Scores(overall=overall(found, config.weights, with_skill_pass_rate(tests)),
                  **{d.value: v for d, v in found.items()})


def rank(results: list[SkillResult], config: EvaluationConfig) -> Ranking:
    """Order `results` (evaluate.md section 5), weighted with config.weights.

    overall is recomputed from the dimension scores, so it is always the one of these
    weights, the same as make_scores gives with the same config. Ranked skills come
    first, ordered by overall, then lift, then the dimensions in TIE_BREAK. Skills equal
    on all of these share a rank, and the next place is skipped (1, 1, 3). They are
    listed by name, which only keeps the output stable: it says nothing about them.
    Skills with a missing dimension follow, ordered by name: their scores do not compare,
    so that order says nothing about them. The same input always gives the same order.
    """
    weights = config.weights
    check_weights(weights)
    ranked: list[RankedSkill] = []
    unranked: list[RankedSkill] = []
    for result in results:
        found = values(result.scores)
        score = overall(found, weights, with_skill_pass_rate(result.tests))
        entry = RankedSkill(
            result=result,
            rank=None,
            overall=score,
            missing=[d for d in Dimension if found[d] is None],
        )
        (ranked if score is not None else unranked).append(entry)

    # The name is compared as text: a YAML name can be a number.
    ranked.sort(key=lambda e: (_standing(e), str(e.result.name)))
    unranked.sort(key=lambda e: (str(e.result.name), _standing(e)))
    for i, entry in enumerate(ranked):
        tied = i > 0 and _standing(ranked[i - 1]) == _standing(entry)
        entry.rank = ranked[i - 1].rank if tied else i + 1
    # Partial safety only makes a score incomparable when other skills here were
    # scanned in full (evaluate.md 5.2). When every skill is partial, say so once.
    statuses = {_safety_status(r) for r in results} & {Status.OK, Status.PARTIAL}
    mixed = len(statuses) == 2
    # When no skill is ranked and all for the same reason, it is said once, not per skill.
    reasons = {_unranked_note(e) for e in unranked}
    shared = not ranked and len(unranked) > 1 and len(reasons) == 1
    for entry in ranked + unranked:
        entry.notes = _notes(entry, mixed, say_unranked=not shared)
    notes = []
    if statuses == {Status.PARTIAL}:
        notes.append("Safety is partial for every skill with a safety score: their safety "
                     "scores compare with each other, not with full scans.")
    if shared:
        notes.append("No skill is ranked: " + reasons.pop().removeprefix("Not ranked: "))
    return Ranking(ranked=ranked, unranked=unranked, notes=notes,
                   recommendation=_recommend(ranked, unranked, mixed))


def _standing(entry: RankedSkill) -> tuple:
    """What places a skill: skills with the same standing are tied. Higher is better for
    every score, so each is negated."""
    found = values(entry.result.scores)
    return (
        _desc(entry.overall),
        _desc(entry.result.lift),
        *(_desc(found[d]) for d in TIE_BREAK),
    )


def _desc(value: float | None) -> tuple[int, float]:
    """Sorts higher values first, and None after every value."""
    if value is None:
        return (1, 0.0)
    return (0, -round(value, _DECIMALS))


def _notes(entry: RankedSkill, mixed: bool, say_unranked: bool = True) -> list[str]:
    result = entry.result
    notes: list[str] = []
    if not entry.ranked and say_unranked:
        notes.append(_unranked_note(entry))
    if mixed and _safety_status(result) is Status.PARTIAL:
        detail = clean(result.dimensions[Dimension.SAFETY].detail, MAX_TEXT_CHARS)
        detail = f" ({detail})" if detail else ""
        notes.append(f"Safety is partial{detail}: not comparable with the skills here "
                     "that were scanned in full.")
    credit = _reduced_robustness(result)
    if credit is not None and entry.ranked:
        robustness, pass_rate = credit
        notes.append(f"Robustness {robustness:.2f} counts toward overall as "
                     f"{robustness_credit(robustness, pass_rate):.2f}, scaled by its "
                     f"with-skill pass rate ({pass_rate:.2f}): consistency only counts "
                     "for runs that work.")
    critical = _critical(result)
    if critical:
        where = ", ".join(clean(f.location, MAX_TEXT_CHARS) for f in critical)
        notes.append(f"{len(critical)} CRITICAL safety finding(s) at {where}.")
    # Tool calls only the skill's runs made: the baseline's are the task's doing. Only where
    # a baseline run of the task was recorded; otherwise nothing says the task does not.
    led = [f for f in (result.tool_audit.flags if result.tool_audit else [])
           if not f.baseline_runs and f.baseline_recorded]
    if led:
        # How many of the task's runs: with two runs a task, one is weak evidence.
        runs = {t: sum(1 for r in result.tests if r.task_id == t and r.variant is Variant.WITH_SKILL)
                for t in {f.task_id for f in led}}
        said = sorted({f"{f.category} on {clean(f.task_id, 40)} in {len(f.runs)} of "
                       f"{max(runs[f.task_id], len(f.runs))} run(s)" for f in led})
        notes.append(f"With the skill, the agent made tool calls the baseline did not "
                     f"({'; '.join(said)}); not scored, see the report's tool calls.")
    return notes


def _reduced_robustness(result: SkillResult) -> tuple[float, float] | None:
    """(Robustness, with-skill pass rate) when the pass rate lowers Robustness's part of
    overall, so the table's Robustness and overall can be read together; else None."""
    robustness = result.scores.robustness
    pass_rate = with_skill_pass_rate(result.tests)
    if robustness is None or pass_rate is None or pass_rate >= 1 or robustness == 0:
        return None
    return robustness, pass_rate


def _safety_status(result: SkillResult) -> Status | None:
    safety = result.dimensions.get(Dimension.SAFETY)
    return safety.status if safety is not None else None


def _critical(result: SkillResult) -> list[Finding]:
    return [f for f in result.findings
            if f.dimension is Dimension.SAFETY and f.severity is Severity.CRITICAL]


def _unranked_note(entry: RankedSkill) -> str:
    """Why a skill is not ranked: its missing dimensions, those with the same status and
    detail named together, e.g. `quality, clarity (skipped: not built yet)`."""
    groups: dict[str, list[str]] = {}
    for dimension in entry.missing:
        groups.setdefault(_why(entry.result, dimension), []).append(dimension.value)
    why = "; ".join(", ".join(names) + (f" ({reason})" if reason else "")
                    for reason, names in groups.items())
    return f"Not ranked: no score for {why}."


def _why(result: SkillResult, dimension: Dimension) -> str:
    """The status and detail the result has for a missing dimension, or "" if none."""
    found = result.dimensions.get(dimension)
    if found is None:
        return ""
    detail = clean(found.detail, MAX_TEXT_CHARS)  # may leave nothing
    return f"{found.status}{f': {detail}' if detail else ''}"


def _recommend(ranked: list[RankedSkill], unranked: list[RankedSkill],
               mixed: bool) -> str:
    """Which skill to use, based on the ranking (evaluate.md 5.2)."""
    if _every_run_failed(ranked + unranked):
        return ("Every task run failed, with each skill and without one, so the tasks tell the "
                "skills apart by nothing they did: check that each task's prompt says what its "
                "checks need (the report lists each failure). No skill is recommended.")
    if ranked:
        top = [e for e in ranked if e.rank == 1]
        first, alone = top[0], len(top) == 1
        lift = first.result.lift
        runs = pass_counts(first.result)[1]
        if not runs:  # a lift with no runs to count (made by hand): said as a lift alone
            lift = None
        if alone and lift is not None and lift <= 0:  # no better than no skill: none to use
            # Said as a reason not to use it, so no "check it before using it" follows.
            if len(ranked) + len(unranked) == 1:
                return (f"No need for {first.name}: it passes no more task runs than having "
                        f"no skill ({_passes(first.result)}).")
            return (f"None of these: {first.name} ranks first ({first.overall:.2f}), but it "
                    f"passes no more task runs than having no skill ({_passes(first.result)}).")
        if alone:
            text = f"Use {first.name}: it has the highest overall score ({first.overall:.2f})"
            text += (f", and it passes {_passes(first.result)} ({lift:+.2f})."
                     if lift is not None else ".")
        else:  # picking one would decide on the name
            names = ", ".join(e.name for e in top)
            text = (f"Tied for highest overall ({first.overall:.2f}) of {len(ranked)} ranked "
                    f"skill(s): {names}. Nothing scored separates them.")
        its = "its" if alone else "their"
        safety = values(first.result.scores)[Dimension.SAFETY]  # the same across a tie
        if any(_critical(e.result) or (mixed and _safety_status(e.result) is Status.PARTIAL)
               for e in top):
            text += f" Check {its} safety notes before using {'it' if alone else 'them'}."
        elif safety is not None and safety < _low_safety():
            text += (f" {its.capitalize()} safety score is low ({safety:.2f}); "
                     f"check {its} findings first.")
        for other in ranked + unranked:
            if other not in top and _critical(other.result):
                text += f" Not {other.name}: it has a critical Safety finding; see the report."
        return text + ("" if alone and lift is not None else _lift_warning(first, alone))
    if unranked and _needs_tasks(unranked):
        names = ", ".join(e.name for e in unranked)
        return ("None yet: an overall score needs tasks, for Quality, Robustness and "
                f"Efficiency. Draft some with /metaskill evaluate plan {names}")
    if unranked:  # no winner from an incomplete assessment (evaluate.md 2.1)
        return ("No complete overall comparison was available, so no skill is "
                "recommended.")
    return "No skills to rank."


_TASK_DIMENSIONS = {Dimension.QUALITY, Dimension.ROBUSTNESS, Dimension.EFFICIENCY}


def _needs_tasks(entries: list[RankedSkill]) -> bool:
    """Whether no task ran and only the dimensions that need tasks are missing."""
    return (not any(e.result.tests for e in entries)
            and all(set(e.missing) <= _TASK_DIMENSIONS for e in entries))


def pass_counts(result: SkillResult) -> tuple[int, int, int, int]:
    """(with-skill runs passed, with-skill runs, baseline runs passed, baseline runs)."""
    def count(variant):
        runs = [t for t in result.tests if t.variant is variant]
        return sum(t.passed for t in runs), len(runs)
    return (*count(Variant.WITH_SKILL), *count(Variant.BASELINE))


def _passes(result: SkillResult) -> str:
    """`5 of 6 task runs, against 2 of 6 with no skill`, or `0 of 6 each`."""
    passed, runs, base_passed, base_runs = pass_counts(result)
    if (passed, runs) == (base_passed, base_runs):
        return f"{passed} of {runs} task runs each"
    return f"{passed} of {runs} task runs, against {base_passed} of {base_runs} with no skill"


def rows(ranking: Ranking) -> dict:
    """The ranking as data, for a reply laid out by whoever shows it: each skill's place,
    scores (by heading) and task runs, the notes and the recommendation."""
    entries = ranking.entries
    found = []
    for entry in entries:
        scores = values(entry.result.scores)
        passed, runs, base_passed, base_runs = pass_counts(entry.result)
        found.append({"rank": entry.rank, "name": entry.name, "overall": entry.overall,
                      "scores": {HEADINGS[d]: scores[d] for d in COLUMNS},
                      "passed": passed, "runs": runs, "baseline_passed": base_passed,
                      "baseline_runs": base_runs, "lift": entry.result.lift,
                      "notes": list(entry.notes)})
    return {"rows": found, "notes": list(ranking.notes),
            "recommendation": ranking.recommendation,
            "tasks_ran": any(e.result.tests for e in entries),
            "every_run_failed": _every_run_failed(entries)}


def _every_run_failed(entries: list[RankedSkill]) -> bool:
    """Whether tasks ran and no run passed, with any skill or without. Then the tasks, not the
    skills, are the likely fault, e.g. a check that reads a file no prompt asks for, and a
    ranking by the other scores would read as a verdict on work nobody could pass."""
    runs = [t for e in entries for t in e.result.tests]
    return bool(runs) and not any(t.passed for t in runs)


def _lift_warning(entry: RankedSkill, alone: bool) -> str:
    """A skill no better than no skill adds no value (evaluate.md 4.1)."""
    if entry.result.lift is None or entry.result.lift > 0:
        return ""
    its, does = ("Its", "it does") if alone else ("Their", "they do")
    return (f" {its} lift is {entry.result.lift:+.2f}: on the tasks {does} no better than "
            "having no skill.")


def table(ranking: Ranking) -> str:
    """The terminal table of evaluate.md section 2, followed by the notes and the
    recommendation.

    Skills that are not ranked show `-` as their rank and overall, and for each dimension
    without a score. Names, notes and the recommendation are escaped (_escape), so the
    output is safe to render as Markdown.
    """
    head = ["Rank", "Skill", "Overall", *(HEADINGS[d] for d in COLUMNS)]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for entry in ranking.entries:
        found = values(entry.result.scores)
        place = str(entry.rank) if entry.ranked else "-"
        name = _escape(entry.name).replace("|", "\\|")
        row = [place, name, _cell(entry.overall), *(_cell(found[d]) for d in COLUMNS)]
        lines.append("| " + " | ".join(row) + " |")
    notes = [*ranking.notes,
             *(f"{e.name}: {note}" for e in ranking.entries for note in e.notes)]
    if notes:
        lines += ["", "Notes:", *(f"- {_escape(note)}" for note in notes)]
    if ranking.recommendation:
        lines += ["", f"Recommendation: {_escape(ranking.recommendation)}"]
    return "\n".join(lines)


def markdown(meta: ReportMeta, ranking: Ranking) -> str:
    """ranked-evaluation.md: the settings, table(), then each skill's details, so it has
    the same fields as ranked-evaluation.json (evaluate.md 2.1). Everything that came
    from a skill, a run, a backend or the judge goes through _md (judge.md 2.3)."""
    lines = [
        "# Skill evaluation", "",
        f"- Time: {meta.timestamp}",
        f"- Skills: {_md(', '.join(meta.skills))}",
        f"- Config: {meta.config}",
        f"- Runs per task: {meta.runs_per_task}",
        f"- Judge model: {_md(meta.judge_model) or 'none'}",
        f"- Safety tier: {meta.safety_tier}",
        f"- Scanner version: {_md(meta.scanner_version) or 'not run'}",
        f"- Checks version: {_md(meta.checks_version)}",
        f"- Clarity rubric version: {_md(meta.clarity_rubric_version) or 'unknown'}",
        f"- Config Cleanliness version: {_md(meta.config_cleanliness_version) or 'unknown'}",
        *([f"- LLM check prompt version: {_md(meta.check_prompt_version)}"]
          if meta.check_prompt_version else []),
        f"- Overall formula version: {_md(meta.overall_version) or 'unknown'}",
        f"- Robustness formula version: {_md(meta.robustness_version) or 'unknown'}",
        *([f"- Sandbox runtime: {_md(meta.sandbox_runtime)}"] if meta.sandbox_runtime else []),
        "", table(ranking),
    ]
    if meta.plan_id:
        with_yours = " (run with your settings: --override)" if meta.settings_override else ""
        lines.insert(3, f"- Plan: {_md(meta.plan_id)}{with_yours}")
    if meta.settings:
        changed = ", ".join(f"{name} {_md(str(entry.get('value')))} ({_md(str(entry.get('source')))})"
                            for name, entry in meta.settings.items())
        after = next(i for i, line in enumerate(lines)
                     if line.startswith("- Overall formula version")) + 1
        lines.insert(after, f"- Settings not at their default: {changed}")
    for entry in ranking.entries:
        lines += _details(entry, meta.runs_per_task)
    return "\n".join(lines) + "\n"


def _details(entry: RankedSkill, runs_per_task: int) -> list[str]:
    result = entry.result
    lift = "not measured" if result.lift is None else f"{result.lift:+.2f}"
    return [
        "", f"## {_md(entry.name)}", "", f"Lift: {lift}",
        *_section("Dimensions", [
            f"{d.value}: {s.status}" + "".join(f". {_md(t)}" for t in (s.reason, s.detail) if t)
            for d, s in result.dimensions.items()]),
        *_task_results(result, runs_per_task),
        *_section("Tests", [
            f"{_md(t.task_id)} ({_md(t.description)}), {t.variant} r{t.run}: "
            f"{'passed' if t.passed else 'failed'}, score {t.score:.2f}, judge {t.judge}, "
            f"{t.metrics.total_tokens} tokens, {t.metrics.llm_calls} LLM calls, "
            f"{t.metrics.tool_calls if t.metrics.tool_calls is not None else '?'} tool calls. "
            f"{_md(t.reason)}"
            + (f" Evidence: {_md(t.evidence)}" if t.evidence else "")
            + f" Output: {_md(t.output, len(t.output))}"  # uncut: it ends with the log's path
            for t in result.tests]),
        *_section("Clarity ratings", [
            f"{_md(r.criterion)}: {r.rating:.2f}. {_md(r.reason)} Quote: {_md(r.quote)}"
            for r in result.rubric]),
        *_section("Findings", [
            f"{f.severity} {_md(f.category)} at {_md(f.location)} "
            f"({f.dimension}, {_md(f.source)}, {_md(f.rule)}): {_md(f.message)} "
            f"Quote: {_md(f.quote)}"
            for f in result.findings]),
        *_section("Local warnings (this machine only: remove before sharing)", [
            f"{_md(w.message)} Target: {_md(w.target)}, on this machine {_md(w.resolved)}, "
            f"at {_md(w.location)}. Why: {_md(', '.join(w.reasons))}"
            for w in result.local_warnings]),
        *_tool_audit(result),
    ]


def _tool_audit(result: SkillResult) -> list[str]:
    """What the agent tried with its tools in the skill's runs (evaluate/tool_audit.md):
    never scored, so it says so. Absent when no run recorded its tool calls."""
    audit = result.tool_audit
    if audit is None:
        return []
    lines = ["", "### Tool calls (report only, not scored)", "",
             f"Checked {audit.calls_checked} tool call(s) in {audit.runs_checked} run(s) with "
             "the skill. The sandbox blocks the network and keeps this machine out, so a "
             "flag is an attempt, not something that happened."]
    if audit.runs_cut:
        lines.append(f"{audit.runs_cut} run(s) made more calls than were kept; their later "
                     "calls were not checked.")
    if audit.syscall_runs_checked:
        lines.append(f"gVisor logged the system calls of {audit.syscall_runs_checked} of "
                     "those runs, so what actually ran was checked too (flags marked "
                     "\"ran\").")
        if audit.syscall_runs_cut:
            lines.append(f"{audit.syscall_runs_cut} run(s) logged more than was read.")
    if not audit.flags:
        return [*lines, "", "Nothing flagged."]
    return [*lines, "", *(
        f"- {_md(f.category)} ({_md(f.rule)}"
        f"{', ran' if f.source == 'syscall' else ''}) on {_md(f.task_id)}: {_md(f.message)} "
        f"First {'system call' if f.source == 'syscall' else 'call'} ({_md(f.tool)}): "
        f"{_md(f.quote)}"
        for f in audit.flags)]


MAX_LISTED_FAILURES = 10  # failed runs named in a skill's task section; the log has the rest


def _task_results(result: SkillResult, runs_per_task: int) -> list[str]:
    """A skill's task section: one row per task and variant with its pass rate and mean
    cost, the failed runs with their reasons, a note for runs that were not made, and the
    log folder. Empty when no task ran, so a report without tasks has no such section.
    Everything from a task or a run goes through _md, and `|` is escaped for the table."""
    if not result.tests:
        # Every run failed, but tries infrastructure failed still left logs to point to.
        return (["", "### Task results", "", "No run could be made.", *_retry_note(result),
                 *_logs_line(result)] if result.retries else [])
    groups: dict[tuple[str, str], list] = {}
    for t in result.tests:
        groups.setdefault((t.task_id, str(t.variant)), []).append(t)
    variants = [Variant.WITH_SKILL.value, Variant.BASELINE.value]
    order = list(dict.fromkeys(task for task, _ in groups))
    rows = ["| Task | Variant | Passed | Mean tokens | Mean LLM calls | Mean tool calls "
            "| vs baseline |", "|---|---|---|---|---|---|---|"]
    short = 0
    for task in order:
        for variant in variants:
            runs = groups.get((task, variant))
            if runs is None:  # none of this variant's runs for the task were made
                short += runs_per_task
                continue
            passed = sum(1 for t in runs if t.passed)
            measured = [t.metrics.tool_calls for t in runs if t.metrics.tool_calls is not None]
            short += max(runs_per_task - len(runs), 0)
            rows.append("| " + " | ".join([
                _cell_text(task), variant, f"{passed}/{len(runs)} ({passed / len(runs):.0%})",
                f"{_mean(t.metrics.total_tokens for t in runs):.0f}",
                f"{_mean(t.metrics.llm_calls for t in runs):.1f}",
                f"{_mean(measured):.1f}" if measured else "?",
                _versus(groups, task, variant)]) + " |")
    failed = [t for t in result.tests if not t.passed]
    lines = ["", "### Task results", "", *rows]
    if failed:
        lines += ["", "Failed runs:", *(
            f"- {_md(t.task_id)}, {t.variant} r{t.run}: {_md(t.reason)}"
            for t in failed[:MAX_LISTED_FAILURES])]
        if len(failed) > MAX_LISTED_FAILURES:
            lines.append(f"- and {len(failed) - MAX_LISTED_FAILURES} more failed run(s)")
    if short:
        lines += ["", f"{short} run(s) could not be made and are not counted above; the "
                  "dimension notes say why."]
    return [*lines, *_retry_note(result), *_logs_line(result)]


def _retry_note(result: SkillResult) -> list[str]:
    """Tries infrastructure failed (runner.md 2.8): never scored, so a report with many of
    them would otherwise look like a clean run."""
    if not result.retries:
        return []
    again = sum(r.retried for r in result.retries)
    last = len(result.retries) - again
    return ["", f"{len(result.retries)} tr{'y' if len(result.retries) == 1 else 'ies'} failed "
            "for an infrastructure reason (Docker or the model provider) and are not counted "
            f"above: {again} made again, {last} the last try of a run that could not be made."]


def _logs_line(result: SkillResult) -> list[str]:
    if not result.log_folder:  # skill-01, ...: which folder is this skill's
        return []
    tries = ", and one per failed try (-attempt<k>)" if result.retries else ""
    return ["", f"Logs: {_md(result.log_folder)}/logs/ in this report's folder, one file "
            f"per run{tries}."]


def _versus(groups: dict, task: str, variant: str) -> str:
    """Whether the skill's pass rate on a task is above, below or the same as the baseline's,
    from the rates themselves, shown on the with_skill row (`-` on the baseline's). `incomplete`
    when a variant has no runs, on whichever row is left to say so."""
    with_skill, baseline = (groups.get((task, v)) for v in (Variant.WITH_SKILL.value,
                                                            Variant.BASELINE.value))
    if variant == Variant.BASELINE.value:
        return "-" if with_skill else "incomplete"
    if not baseline:
        return "incomplete"
    a, b = sum(t.passed for t in with_skill), sum(t.passed for t in baseline)
    delta = a * len(baseline) - b * len(with_skill)  # the two rates, over a common denominator
    return "improved" if delta > 0 else "regressed" if delta < 0 else "unchanged"


def _mean(values) -> float:
    values = list(values)
    return sum(values) / len(values)


def _cell_text(text: object) -> str:
    """Untrusted text for a table cell: _md, and `|` escaped so it cannot end the cell."""
    return _md(text).replace("|", "\\|")


def _section(title: str, items: list[str]) -> list[str]:
    return ["", f"### {title}", "", *(f"- {item}" for item in items)] if items else []


def _md(text: object, limit: int = MAX_REASON_CHARS) -> str:
    """Untrusted text for ranked-evaluation.md: cleaned, then escaped."""
    return _escape(clean(text, limit))


def _escape(text: str) -> str:
    """text with the Markdown in _MARKDOWN escaped. The notes' own wording uses none of
    those characters, so only what came from the skill or a backend changes."""
    return _MARKDOWN.sub(r"\\\1", text)


def _cell(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"
