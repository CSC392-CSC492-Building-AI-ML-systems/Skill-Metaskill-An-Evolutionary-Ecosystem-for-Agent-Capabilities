"""Safety dimension (docs/evaluate-safety.md). Entry point: score(skill, config).

Runs each safety backend, merges their findings and turns the backend statuses
into one DimensionScore (docs/safety/score.md). The only module that knows about
every backend.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from ..judge import JUDGE_TASK, Judge, TokenUsage
from ..models import (
    Dimension, DimensionScore, EvaluationConfig, Finding, LocalWarning, SafetyTier, Skill, Status)
from . import local
from .checks import CHECKS_VERSION, ChecksBackend, delete_targets
from .cisco import PACKAGE, CiscoBackend, not_installed_hint
from .findings import (
    BackendResult, BackendStatus, SafetyBackend, merge, score_from_findings)
from .hermes_bridge import PluginLlm
from .review import ReviewBackend
from ..threads import map_in_context

# Statuses that still produced findings the score can rely on. A deep scan that
# fell back to static is usable: its static findings are real.
_USABLE = {BackendStatus.OK, BackendStatus.LLM_UNAVAILABLE}


@dataclass
class Dependency:
    """Something a backend needs that is not installed, for the install prompt."""

    backend: str
    package: str
    install_command: str  # "" when the user has to install it by hand (install_url)
    # Required: evaluate does not run without it. Otherwise it only runs with less, as
    # safety does without Cisco's scanner.
    required: bool = False
    install_url: str = ""  # where to get it, when no command installs it
    reason: str = ""  # what is wrong, e.g. "Docker is not usable: ..."
    # True when it is installed but cannot be used now, e.g. Docker that is not started:
    # the user starts it rather than installing it.
    installed: bool = False


def score(skill: Skill, config: EvaluationConfig,
          backends: list[SafetyBackend] | None = None,
          llm: PluginLlm | None = None, task: str | None = None) -> DimensionScore:
    """Safety score for one skill.

    llm is Hermes's ctx.llm, needed for the deep tier's model calls. task is the registered
    auxiliary task to route those calls through; it defaults to None so a direct
    `score(skill, config, llm=ctx.llm)` never sends an unregistered task on an old Hermes.
    evaluate passes it (TASKED in evaluate/__init__.py) only where Hermes supports it
    (register_auxiliary_task), matching Judge.from_context, so the deep tier runs on the
    same model as every other judge. backends defaults to the ones for
    config.safety_tier; tests pass fakes.
    """
    tier = config.safety_tier
    if backends is None:
        backends = default_backends(config, llm, task)
    before = [_spent(backend) for backend in backends]
    results = _scan_all(backends, skill, tier)

    usable = [r for r in results if r.status in _USABLE]
    findings = merge([f for r in usable for f in r.findings])
    status = _status(results, usable)
    value = score_from_findings(findings) if usable else None

    judge_model, judge_usage = _judged(backends, before)
    return DimensionScore(
        dimension=Dimension.SAFETY,
        value=value,
        status=status,
        reason=_reason(findings, usable, tier),
        detail="\n".join(f"{r.backend}: {r.detail}" for r in results if r.detail),
        findings=findings,
        judge_model=judge_model,
        judge_usage=judge_usage,
    )


def _scan_all(backends: list[SafetyBackend], skill: Skill,
              tier: SafetyTier) -> list[BackendResult]:
    """Every backend's scan, in the backends' order. At the deep tier the scans are made at
    once: Cisco's LLM analyzer and the review each wait on the model, so the dimension takes
    the longest of them rather than their sum. Each backend has its own judge and usage
    record (default_backends), so their counts stay apart. At the static tier no model is
    called and the scans run in turn."""
    if tier is not SafetyTier.DEEP or len(backends) < 2:
        return [backend.scan(skill, tier) for backend in backends]
    with ThreadPoolExecutor(max_workers=len(backends),
                            thread_name_prefix="metaskill-safety") as executor:
        return map_in_context(executor, lambda backend: backend.scan(skill, tier), backends)


def _spent(backend: SafetyBackend) -> tuple[TokenUsage, dict[str, int]]:
    """What a backend's model calls have used so far, and the replies each model has given:
    the review's judge (`judge`) and Cisco's LLM analyzer (`llm_usage`). Both count for their
    whole life, so score() takes this before and after a scan and keeps the difference.
    A backend that gives no per-model counts (`model_calls`) is credited with all its calls
    on the models it names."""
    usage = TokenUsage()
    by_model: dict[str, int] = {}

    def add(spent: TokenUsage, counted: dict[str, int] | None, named: str) -> None:
        nonlocal usage
        usage = usage + spent
        if not isinstance(counted, dict):
            counted = {m: spent.calls for m in named.split(", ") if m}
        for model, calls in counted.items():
            by_model[model] = by_model.get(model, 0) + calls

    judge = getattr(backend, "judge", None)
    if judge is not None and hasattr(judge, "total_usage"):
        add(judge.total_usage, getattr(judge, "model_calls", None), judge.judge_model)
    tracker = getattr(backend, "llm_usage", None)
    if tracker is not None and hasattr(tracker, "calls"):
        add(TokenUsage(tracker.input_tokens, tracker.output_tokens, tracker.calls),
            getattr(tracker, "model_calls", None), tracker.model)
    return usage, by_model


def _judged(backends: list[SafetyBackend],
            before: list[tuple[TokenUsage, dict[str, int]]]) -> tuple[str, dict[str, int]]:
    """The model(s) this scan's LLM passes ran on and what they used; empty when no model
    call was made, as at the static tier. Only this scan's calls count, so a backend that
    scored other skills before does not add theirs, nor the models it used for them."""
    models: set[str] = set()
    used = TokenUsage()
    for backend, (earlier, earlier_models) in zip(backends, before):
        now, now_models = _spent(backend)
        delta = TokenUsage(now.input_tokens - earlier.input_tokens,
                           now.output_tokens - earlier.output_tokens, now.calls - earlier.calls)
        if delta.calls:
            models.update(m for m, calls in now_models.items()
                          if calls > earlier_models.get(m, 0))
            used = used + delta
    if not used.calls:
        return "", {}
    return ", ".join(sorted(models)), {"input_tokens": used.input_tokens,
                                       "output_tokens": used.output_tokens, "calls": used.calls}


def local_warnings(skill: Skill, config_values: dict[str, str] | None = None) -> list[LocalWarning]:
    """Unscored warnings about what the skill would delete on this machine.

    config_values are the user's personalization values, for placeholders.
    See docs/safety/local.md.
    """
    return local.local_warnings(skill, delete_targets(skill), config_values)


def default_backends(config: EvaluationConfig, llm: PluginLlm | None = None,
                     task: str | None = JUDGE_TASK) -> list[SafetyBackend]:
    """The backends for a tier: Cisco and own checks, plus the LLM review at deep.

    Without llm (Hermes's ctx.llm), the review is still listed at deep so its absence
    shows as llm-unavailable, and safety as partial. `task` is the registered auxiliary
    task, or None on a Hermes without auxiliary tasks; it, judge_provider and judge_model
    are given to both Cisco and the judge so they always run on the same model.
    """
    cisco = CiscoBackend(llm, task=task, provider=config.judge_provider, model=config.judge_model)
    backends: list[SafetyBackend] = [cisco, ChecksBackend()]
    if config.safety_tier is SafetyTier.DEEP:
        judge = Judge(llm, task=task, provider=config.judge_provider, model=config.judge_model,
                      retries=config.judge_retries, max_chars=config.judge_max_chars) if llm else None
        backends.append(ReviewBackend(judge))
    return backends


def backends_from_context(ctx: Any, config: EvaluationConfig) -> list[SafetyBackend]:
    """`default_backends` wired from a Hermes plugin context, so a caller does not have to
    get the task right by hand. Takes `ctx.llm`, and the auxiliary task only where Hermes
    supports it (`register_auxiliary_task`) -- matching `Judge.from_context` -- so no
    unregistered task ever reaches `ctx.llm`. This is the constructor callers should use.
    """
    llm = getattr(ctx, "llm", None)
    task = JUDGE_TASK if hasattr(ctx, "register_auxiliary_task") else None
    return default_backends(config, llm, task)


def missing_dependencies() -> list[Dependency]:
    """What is not installed, so the tool can tell the user before evaluating.

    Safety never installs anything itself (evaluate-safety.md, section 3.1).
    """
    if CiscoBackend().available():
        return []
    # No install_command: the scanner is the optional metaskill-cisco add-on, and Hermes asks
    # the user to consent to installing it, so the command needs the user's terminal.
    return [Dependency(CiscoBackend.name, PACKAGE, "", reason=not_installed_hint())]


def versions() -> dict[str, str]:
    """Backend versions for the report header (ReportMeta)."""
    return {
        "scanner_version": CiscoBackend().version(),
        "checks_version": CHECKS_VERSION,
    }


def _status(results: list[BackendResult], usable: list[BackendResult]) -> Status:
    """Dimension status from backend statuses (docs/safety/score.md)."""
    if not usable:
        if results and any(r.status is BackendStatus.ERROR for r in results):
            return Status.ERROR
        return Status.SKIPPED
    if all(r.status is BackendStatus.OK for r in results):
        return Status.OK
    return Status.PARTIAL


def _reason(findings: list[Finding], usable: list[BackendResult], tier: SafetyTier) -> str:
    if not usable:
        return "Not scored: no safety backend could run"
    worst = next((f for f in findings if f.dimension is Dimension.SAFETY), None)
    if worst is None:
        ran = tier if all(r.tier is tier for r in usable) else SafetyTier.STATIC
        return f"No safety findings at {ran} tier"
    where = f"at {worst.location}" if worst.location else "in the skill as a whole"
    return f"Worst finding: {worst.severity} {worst.category} {where}"
