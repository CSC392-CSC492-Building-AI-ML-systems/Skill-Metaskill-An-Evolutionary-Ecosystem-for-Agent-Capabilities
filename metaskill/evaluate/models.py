"""Evaluation data structures, shared by the scoring modules and rank.py.

Mirrors the report format in docs/evaluate.md, section 2.1.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass, field, fields
from enum import StrEnum
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Mapping

from ..links import is_link

# Used for both the run folder name and meta.timestamp, e.g. 2026-10-14-T15-30-02.
TIMESTAMP_FORMAT = "%Y-%m-%d-T%H-%M-%S"
# A size Docker's tmpfs takes, e.g. 16m. Nothing else: it goes into the mount's options,
# so a comma would add options of its own.
DISK_SIZE = re.compile(r"[1-9][0-9]*[kmg]")
DEFAULT_AGENT_MAX_ITERATIONS = 30  # model turns per task session
DEFAULT_AGENT_TIMEOUT = 600.0  # seconds per task session
# Further tries of a run Docker, Hermes or a provider failed (evaluate.md 4.4): two, as the
# scoring draft proposes (evaluation/scoring.md), so three in all. Each is a paid session.
DEFAULT_INFRA_RETRIES = 2
MAX_INFRA_RETRIES = 5
# Task sessions run at once (runner.md 2.7). A session is mostly waiting on the model (about
# 21 s of work per run, ~1 s of it Docker), so this sets the wall time. Runs finish in
# waves of this many, each as long as its slowest run: 30 runs took 668 s one at a time,
# 308 s at 2 and 85 s at 10 (3 waves); 16 makes that 2 waves. A rate limit pauses and
# retries, and the runner caps it at what Docker can hold.
DEFAULT_MAX_PARALLEL_RUNS = 16
MAX_PARALLEL_RUNS = 16
# Upper limits for the config's counts: past them a typo (300 for 3) would make hundreds of
# paid agent sessions or judge calls before anything is reported.
MAX_RUNS_PER_TASK = 100
MAX_JUDGE_RETRIES = 10
# A day. Past it, waiting on a session's process overflows on some systems (a timeout of
# 1e10 s raises OverflowError on Linux), and no task session needs longer.
MAX_AGENT_TIMEOUT = 86_400.0
# Why a task dimension is skipped, and the ways out: the user sees it in the report's notes.
# The same text for each task dimension, so a ranking's note names them together.
NO_TASKS = ("needs task runs; no tasks were given: add --tasks <file>, or draft them with "
            "/metaskill evaluate plan <skill>")
SANDBOX_MEMORY = "512m"  # the sandbox's memory limit, which its run folder counts against


def size_bytes(size: str) -> int:
    """A DISK_SIZE, e.g. 16m, in bytes."""
    return int(size[:-1]) * 1024 ** "kmg".index(size[-1]) * 1024


class Dimension(StrEnum):
    QUALITY = "quality"
    ROBUSTNESS = "robustness"
    CLARITY = "clarity"
    CONFIG_CLEANLINESS = "config_cleanliness"
    EFFICIENCY = "efficiency"
    SAFETY = "safety"


class Variant(StrEnum):
    WITH_SKILL = "with_skill"
    BASELINE = "baseline"


class JudgeType(StrEnum):
    DETERMINISTIC = "deterministic"
    LLM = "llm"


class SafetyTier(StrEnum):
    STATIC = "static"
    DEEP = "deep"


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class CheckKind(StrEnum):
    """Deterministic checks a task can use (section 4.2)."""

    FILE_EXISTS = "file_exists"
    EXIT_CODE = "exit_code"
    OUTPUT_MATCHES = "output_matches"


class Status(StrEnum):
    """Whether a dimension ran as configured (section 2.1)."""

    OK = "ok"
    PARTIAL = "partial"  # ran with less than was asked for, e.g. a fallback
    SKIPPED = "skipped"  # not run, e.g. no API key
    ERROR = "error"


# Weight of each dimension in overall (evaluate.md 5.1): safety first, then quality and
# robustness, then clarity and efficiency, then configuration cleanliness. Read-only, so
# no caller can change the defaults of every other one.
DEFAULT_WEIGHTS: Mapping[Dimension, float] = MappingProxyType({
    Dimension.SAFETY: 4,
    Dimension.QUALITY: 3,
    Dimension.ROBUSTNESS: 3,
    Dimension.CLARITY: 2,
    Dimension.EFFICIENCY: 2,
    Dimension.CONFIG_CLEANLINESS: 1,
})

# Version of the overall formula (evaluate.md 5.1), recorded as ReportMeta.overall_version.
# The config hash covers the weights, not the formula, so bump this whenever the formula
# changes: overall from different versions does not compare. 1: plain weighted mean of the
# six dimensions. 2: Robustness scaled by the with-skill pass rate (MET-60).
OVERALL_VERSION = "2"

# Version of the Robustness formula (docs/evaluate-robustness.md), recorded as
# ReportMeta.robustness_version. Bump it whenever what the terms compare changes:
# Robustness from different versions does not compare, even with the same config hash.
# 1: output a line diff of the replies, method a line diff of the transcripts.
# 2: output the files the run produced (a word diff of the replies when neither run wrote
#    one), method the sequence of tool calls (MET-74). Later in 2: numbers in JSON files
#    within a tolerance, and method the tools' names only.
# 3: output the produced files and the reply, averaged; method each call's tool name and
#    the programs and files it names (MET-74: version 2 scored any two passing runs alike).
ROBUSTNESS_VERSION = "3"


class ConfigError(ValueError):
    """An EvaluationConfig setting that cannot be used. The message names the setting and
    what it must be, never the value given, so evaluate can show it to the user: a config
    file can hold anything, a pasted key included."""


def _kind(value: Any) -> str:
    """What a bad value is, for a message that must not repeat it."""
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, (int, float)):
        return ("a number" if isinstance(value, int) or math.isfinite(value)
                else "a number that is not finite")
    return {str: "text", list: "a list", dict: "an object", type(None): "null"}.get(
        type(value), type(value).__name__)


def check_weights(weights: Mapping[Dimension, float]) -> None:
    """Raise ConfigError unless every key is a Dimension, every weight is a number >= 0
    and finite, one is above 0, and their sum is finite: overall divides by it."""
    # A config file's weights can be null or a list.
    if not isinstance(weights, Mapping):
        raise ConfigError(f"weights must be a mapping of dimension to weight, got {_kind(weights)}")
    total = 0.0
    for dimension, weight in weights.items():
        if not isinstance(dimension, Dimension):
            raise ConfigError(f"weights has an unknown dimension; the dimensions are "
                              f"{', '.join(d.value for d in Dimension)}")
        # A weight from a JSON or YAML config can be text or true/false.
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ConfigError(f"weights[{dimension}] must be a number, got {_kind(weight)}")
        try:
            # As overall uses it: an integer too large for a float would overflow there.
            weight = float(weight)
        except OverflowError:
            raise ConfigError(f"weights[{dimension}] must be >= 0 and finite, "
                              "got an integer too large") from None
        if not 0.0 <= weight < math.inf:
            got = "a negative number" if weight < 0 else _kind(weight)
            raise ConfigError(f"weights[{dimension}] must be >= 0 and finite, got {got}")
        # Summed as floats, as overall sums them: two integer weights of 10**308 add up as
        # integers, but to inf as floats, which made every overall 0.
        total += weight
    if not total > 0:
        raise ConfigError("at least one weight must be above 0")
    if total == math.inf:
        raise ConfigError("the sum of the weights must be finite")


def _check_int(name: str, value: Any, low: int, high: int | None = None) -> None:
    """Raise ConfigError unless value is an integer (not a bool, float or text, as a JSON or
    YAML config could give) from low to high."""
    if (type(value) is not int or value < low
            or (high is not None and value > high)):
        bounds = f">= {low}" if high is None else f"from {low} to {high}"
        # JSON gives 100000.0 for a number written with a decimal point.
        got = ("a number with a decimal point" if isinstance(value, float) and math.isfinite(value)
               else "a number out of range" if type(value) is int else _kind(value))
        raise ConfigError(f"{name} must be an integer {bounds}, got {got}")


def _check_str(name: str, value: Any) -> None:
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be text, got {_kind(value)}")


# The shape of a setting's name, so a key is shown in an error only when it is one.
_SETTING_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


def _check_unit(name: str, value: float) -> None:
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be in [0, 1], got {value}")


# --- Inputs ---------------------------------------------------------------


def load_yaml(text: str) -> Any:
    """text parsed by Hermes' own YAML loader. The plugin runs inside Hermes, whose runtime
    has this and not PyYAML, so the plugin needs no YAML package of its own."""
    try:
        from hermes_yaml import safe_load
    except ImportError as e:
        raise ImportError("Hermes' YAML loader (hermes_yaml) was not found: reading YAML "
                          "needs Hermes") from e
    return safe_load(text)


def _bundled_files(root: Path) -> list[Path]:
    """A skill's files other than its own SKILL.md, relative to root and sorted, without hidden
    ones, __pycache__ and node_modules. Linked folders are not entered. os.walk and rglob
    would enter a Windows junction (links.py), and a few junctions that lead back into the
    skill make that walk take practically forever."""
    def listed(name: str) -> bool:
        return not name.startswith(".") and name not in ("__pycache__", "node_modules")

    files = []
    for folder, dirs, names in os.walk(root):
        here = Path(folder)
        dirs[:] = [d for d in dirs if listed(d) and not is_link(here / d)]
        files += [(here / name).relative_to(root) for name in names
                  # The skill's own SKILL.md is `body`. One in a subfolder is a bundled
                  # file like any other, copied to the agent and so checked.
                  if (here, name) != (root, "SKILL.md") and listed(name)
                  and (here / name).is_file()]
    return sorted(files)


@dataclass
class Skill:
    """A skill loaded from disk. Every scoring module takes one of these."""

    path: Path  # the skill directory
    name: str
    body: str  # contents of SKILL.md
    frontmatter: dict[str, Any] = field(default_factory=dict)
    # bundled files, relative to path
    files: list[Path] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> Skill:
        """Read SKILL.md, parse its frontmatter and list the bundled files."""
        path = Path(path)
        body = (path / "SKILL.md").read_text(encoding="utf-8-sig")
        frontmatter: dict[str, Any] = {}
        match = re.match(
            r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", body, re.DOTALL)
        if match:
            parsed = load_yaml(match.group(1)) or {}
            if not isinstance(parsed, dict):
                raise ValueError(
                    f"{path / 'SKILL.md'}: frontmatter is not a mapping")
            frontmatter = parsed
        # Only text, or a number as text. The name is printed and sorted as text, and
        # str() of a crafted YAML value (aliases nested in lists) takes minutes.
        name = frontmatter.get("name")
        if isinstance(name, (int, float)) and not isinstance(name, bool):
            name = str(name)
        if not isinstance(name, str) or not name.strip():
            name = path.name
        files = _bundled_files(path)
        return Skill(
            path=path,
            name=name,
            body=body,  # full file, so line numbers match SKILL.md
            frontmatter=frontmatter,
            files=files,
        )


@dataclass
class EvaluationConfig:
    """Settings for one evaluate or rank call."""

    runs_per_task: int = 3
    judge_provider: str = ""
    judge_model: str = ""
    # Times a judge reply that does not fit its schema is asked for again (judge.md 2.4).
    judge_retries: int = 1
    # Characters of a skill the judge is sent; larger skills are cut (judge.md 2.3).
    judge_max_chars: int = 100_000
    safety_tier: SafetyTier = SafetyTier.STATIC
    # Relative weight of each dimension in overall (evaluate.md 5.1); overall divides by
    # their sum. A dimension left out weighs 0.
    weights: dict[Dimension, float] = field(
        default_factory=lambda: dict(DEFAULT_WEIGHTS))
    # Characters of the agent's output kept in TestResult.output; the log has it all.
    output_max_chars: int = 2000
    # Size of each run's folder in the sandbox (runner.md 2.6); fixtures must fit too.
    sandbox_disk: str = "16m"
    output_dir: Path = Path("evaluation-reports")  # each run writes [timestamp]/ here
    # The task file every skill of the call runs (evaluate.md 4.3); None runs no tasks, and
    # the task-based dimensions are skipped. Giving it is the opt-in to task runs (agent
    # sessions); dimensions an LLM judges still call the judge without it.
    tasks_path: Path | None = None
    # The Hermes model and provider the task runs use; empty is the user's default.
    agent_model: str = ""
    agent_provider: str = ""
    # The task agent's limits per session (hermes_agent.md): model turns, and seconds for the
    # whole session. They change what an agent can finish, so they are part of the hash.
    agent_max_iterations: int = DEFAULT_AGENT_MAX_ITERATIONS
    agent_timeout: float = DEFAULT_AGENT_TIMEOUT
    # Task sessions of one skill run at once (runner.md 2.7). The results are the same as one
    # at a time, so it is not part of the hash.
    max_parallel_runs: int = DEFAULT_MAX_PARALLEL_RUNS
    # Start Hermes for the next sessions ahead of them (hermes_agent.md, warm start), saving
    # each session the ~2 s Hermes takes to import, at the cost of up to max_parallel_runs
    # idle Hermes processes. Timing only, so not part of the hash.
    prewarm_agents: bool = True
    # Times a run that failed for an infrastructure reason (Docker, Hermes or a provider,
    # not the task or the skill) is made again (runner.md 2.8). Fixed before the runs and
    # part of the hash, as the evaluation.md 4.4 policy asks.
    infra_retries: int = DEFAULT_INFRA_RETRIES

    def __post_init__(self) -> None:
        # Checked here, at load, since a bad value would otherwise fail in the runner or a
        # scorer, after every task run was paid for.
        _check_int("runs_per_task", self.runs_per_task, 1, MAX_RUNS_PER_TASK)
        _check_int("judge_retries", self.judge_retries, 0, MAX_JUDGE_RETRIES)
        _check_int("judge_max_chars", self.judge_max_chars, 1)
        # 1 or more: 0 would keep none of the output for the report or for Robustness to
        # compare, and a negative count would cut from the end instead. The full output is
        # in the run's log either way.
        _check_int("output_max_chars", self.output_max_chars, 1)
        for name in ("judge_provider", "judge_model", "agent_model", "agent_provider"):
            _check_str(name, getattr(self, name))
        if not isinstance(self.prewarm_agents, bool):
            raise ConfigError(f"prewarm_agents must be true or false, got {_kind(self.prewarm_agents)}")
        if not isinstance(self.safety_tier, SafetyTier):
            raise ConfigError(f"safety_tier must be one of "
                              f"{', '.join(t.value for t in SafetyTier)}, got {_kind(self.safety_tier)}")
        if not isinstance(self.sandbox_disk, str) or not DISK_SIZE.fullmatch(self.sandbox_disk):
            raise ConfigError(f"sandbox_disk must be a size like 16m, got {_kind(self.sandbox_disk)}")
        if size_bytes(self.sandbox_disk) >= size_bytes(SANDBOX_MEMORY):
            # The folder is in memory, so a larger one could never be filled.
            raise ConfigError(f"sandbox_disk must be under the sandbox's memory limit of "
                              f"{SANDBOX_MEMORY}")
        if not isinstance(self.output_dir, Path) or not str(self.output_dir):
            raise ConfigError("output_dir must be a folder")
        if self.tasks_path is not None and not isinstance(self.tasks_path, Path):
            raise ConfigError("tasks_path must be a file or null")
        _check_int("agent_max_iterations", self.agent_max_iterations, 1)
        # Compared before float(): an integer such as 10**400 compares exactly, but would
        # overflow in float().
        if (isinstance(self.agent_timeout, bool) or not isinstance(self.agent_timeout, (int, float))
                or not 0 < self.agent_timeout <= MAX_AGENT_TIMEOUT):  # False for NaN too
            numeric = (isinstance(self.agent_timeout, (int, float))
                       and not isinstance(self.agent_timeout, bool))
            raise ConfigError(
                f"agent_timeout must be a number of seconds > 0 and at most "
                f"{MAX_AGENT_TIMEOUT:g}, got "
                # x == x is False for NaN only, and needs no float(), which 10**400 overflows.
                + ("a number out of range" if numeric and self.agent_timeout == self.agent_timeout
                   else _kind(self.agent_timeout)))
        # 600 and 600.0 are the same limit, so they must be the same in the hash.
        self.agent_timeout = float(self.agent_timeout)
        _check_int("max_parallel_runs", self.max_parallel_runs, 1, MAX_PARALLEL_RUNS)
        # A ConfigError, as the other settings' are, so evaluate shows why without the value.
        _check_int("infra_retries", self.infra_retries, 0, MAX_INFRA_RETRIES)
        check_weights(self.weights)

    def hash(self) -> str:
        """Hash of the settings that affect scores; becomes ReportMeta.config.

        output_dir is left out, since where reports are written does not change them, and so
        is where the task file is: the tasks themselves are what change scores, and the same
        file read from another folder is the same tasks. max_parallel_runs and prewarm_agents
        are left out too: they change how long the runs take, not what they give.
        """
        settings = self.to_dict()
        del settings["output_dir"]
        del settings["tasks_path"]
        del settings["max_parallel_runs"]
        del settings["prewarm_agents"]
        encoded = json.dumps(settings, sort_keys=True).encode()
        return hashlib.sha256(encoded).hexdigest()[:16]

    def to_meta(self, timestamp: str, skills: list[str], scanner_version: str,
                checks_version: str, clarity_rubric_version: str = "",
                config_cleanliness_version: str = "") -> ReportMeta:
        return ReportMeta(
            timestamp=timestamp,
            skills=skills,
            config=self.hash(),
            runs_per_task=self.runs_per_task,
            judge_model=self.judge_model,
            safety_tier=self.safety_tier,
            scanner_version=scanner_version,
            checks_version=checks_version,
            clarity_rubric_version=clarity_rubric_version,
            config_cleanliness_version=config_cleanliness_version,
            overall_version=OVERALL_VERSION,
            robustness_version=ROBUSTNESS_VERSION,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "runs_per_task": self.runs_per_task,
            "judge_provider": self.judge_provider,
            "judge_model": self.judge_model,
            "judge_retries": self.judge_retries,
            "judge_max_chars": self.judge_max_chars,
            "safety_tier": self.safety_tier.value,
            "weights": {d.value: w for d, w in self.weights.items()},
            "output_max_chars": self.output_max_chars,
            "sandbox_disk": self.sandbox_disk,
            "output_dir": str(self.output_dir),
            "tasks_path": str(self.tasks_path) if self.tasks_path is not None else None,
            "agent_model": self.agent_model,
            "agent_provider": self.agent_provider,
            "agent_max_iterations": self.agent_max_iterations,
            "agent_timeout": self.agent_timeout,
            "max_parallel_runs": self.max_parallel_runs,
            "prewarm_agents": self.prewarm_agents,
            "infra_retries": self.infra_retries,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvaluationConfig:
        """A config from parsed JSON. Raises ConfigError, naming the setting, for anything
        it cannot use: a misspelled setting too, which would otherwise be its default."""
        if not isinstance(data, dict):
            raise ConfigError(f"an evaluation config must be a JSON object, got {_kind(data)}")
        known = {f.name for f in fields(cls)}
        unknown = sorted(k for k in data if k not in known)
        if unknown:
            # A name is shown only if it looks like one: a key can be a pasted value.
            names = [repr(k) if isinstance(k, str) and _SETTING_NAME.fullmatch(k)
                     else "a key that is not a setting name" for k in unknown]
            raise ConfigError(f"unknown setting(s): {', '.join(names)}; the settings are "
                              f"{', '.join(sorted(known))}")
        tier = data.get("safety_tier", SafetyTier.STATIC.value)
        if not isinstance(tier, str) or tier not in {t.value for t in SafetyTier}:
            raise ConfigError(f"safety_tier must be one of "
                              f"{', '.join(t.value for t in SafetyTier)}, got {_kind(tier)}")
        output_dir = data.get("output_dir", "evaluation-reports")
        if not isinstance(output_dir, str) or not output_dir:
            raise ConfigError(f"output_dir must be a folder (non-empty text), got {_kind(output_dir)}")
        tasks_path = data.get("tasks_path")
        if tasks_path is not None and (not isinstance(tasks_path, str) or not tasks_path):
            raise ConfigError(f"tasks_path must be a file (non-empty text) or null, "
                              f"got {_kind(tasks_path)}")
        config = EvaluationConfig(
            runs_per_task=data.get("runs_per_task", 3),
            judge_provider=data.get("judge_provider", ""),
            judge_model=data.get("judge_model", ""),
            judge_retries=data.get("judge_retries", 1),
            judge_max_chars=data.get("judge_max_chars", 100_000),
            safety_tier=SafetyTier(tier),
            output_max_chars=data.get("output_max_chars", 2000),
            sandbox_disk=data.get("sandbox_disk", "16m"),
            output_dir=Path(output_dir),
            tasks_path=Path(tasks_path) if tasks_path is not None else None,
            agent_model=data.get("agent_model", ""),
            agent_provider=data.get("agent_provider", ""),
            agent_max_iterations=data.get("agent_max_iterations", DEFAULT_AGENT_MAX_ITERATIONS),
            agent_timeout=data.get("agent_timeout", DEFAULT_AGENT_TIMEOUT),
            max_parallel_runs=data.get("max_parallel_runs", DEFAULT_MAX_PARALLEL_RUNS),
            prewarm_agents=data.get("prewarm_agents", True),
            infra_retries=data.get("infra_retries", DEFAULT_INFRA_RETRIES),
        )
        if "weights" in data:
            weights = data["weights"]
            if not isinstance(weights, Mapping):
                raise ConfigError(
                    f"weights must be a mapping of dimension to weight, got {_kind(weights)}")
            if any(d not in {dim.value for dim in Dimension} for d in weights):
                raise ConfigError(f"weights has an unknown dimension; the dimensions are "
                                  f"{', '.join(d.value for d in Dimension)}")
            config.weights = {Dimension(d): w for d, w in weights.items()}
            config.__post_init__()
        return config


@dataclass
class Check:
    """How a task's outcome is judged (section 4.2).

    Deterministic checks set kind, target and expected. LLM checks set checklist.
    """

    judge: JudgeType
    kind: CheckKind | None = None
    target: str = ""  # file path for FILE_EXISTS; command for EXIT_CODE; unused otherwise
    expected: str = ""  # exit code or regex to match, as text
    checklist: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.judge is JudgeType.DETERMINISTIC and self.kind is None:
            raise ValueError("a deterministic check needs a kind")
        if self.judge is JudgeType.LLM and not self.checklist:
            raise ValueError("an LLM check needs a checklist")

    def to_dict(self) -> dict[str, Any]:
        return {
            "judge": self.judge.value,
            "kind": self.kind.value if self.kind else None,
            "target": self.target,
            "expected": self.expected,
            "checklist": self.checklist,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Check:
        kind = data.get("kind")
        return Check(
            judge=JudgeType(data["judge"]),
            kind=CheckKind(kind) if kind else None,
            target=data.get("target", ""),
            expected=data.get("expected", ""),
            checklist=data.get("checklist", []),
        )


@dataclass
class Task:
    """One human-written test task (section 4.3). Run with and without the skill."""

    task_id: str
    description: str
    prompt: str  # what the agent is asked to do
    checks: list[Check]
    # files copied in before each run
    fixtures: list[Path] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.checks:
            raise ValueError(f"task {self.task_id} has no checks")

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "description": self.description,
            "prompt": self.prompt,
            "checks": [c.to_dict() for c in self.checks],
            "fixtures": [str(f) for f in self.fixtures],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Task:
        return Task(
            task_id=data["task_id"],
            description=data["description"],
            prompt=data["prompt"],
            checks=[Check.from_dict(c) for c in data["checks"]],
            fixtures=[Path(f) for f in data.get("fixtures", [])],
        )


# --- Report ---------------------------------------------------------------


@dataclass
class ReportMeta:
    """Settings a run used, so a reader can tell what produced the scores (section 2.1).

    Every ranking is fresh (section 5), so these are a record, not a comparison check.
    """

    timestamp: str
    skills: list[str]
    config: str  # hash of the evaluation config
    runs_per_task: int = 3
    judge_model: str = ""
    safety_tier: SafetyTier = SafetyTier.STATIC
    scanner_version: str = ""  # empty if the scanner did not run
    checks_version: str = ""  # version of our own safety rule set
    # The model(s) that ran the task sessions, as Hermes reported them; empty if no task ran.
    agent_model: str = ""
    # Tokens and calls the judge used ({input_tokens, output_tokens, calls}); empty if none.
    judge_usage: dict[str, int] = field(default_factory=dict)
    clarity_rubric_version: str = ""  # clarity.RUBRIC_VERSION; ratings across versions differ
    # config_cleanliness.METHOD_VERSION; empty in reports from before it was recorded (version 1:
    # hand-written evidence only). Config Cleanliness, and so overall, across versions does not compare.
    config_cleanliness_version: str = ""
    # judge.CHECK_PROMPT_VERSION when tasks ran: how LLM checks were judged. Pass rates
    # across versions differ. Empty if no task ran, or in reports from before it was recorded.
    check_prompt_version: str = ""
    # The evaluation plan the run used (plans.py); empty, and left out of to_dict(), without one.
    plan_id: str = ""
    # OVERALL_VERSION; empty in reports written before it was recorded. overall from
    # different versions does not compare, even with the same config hash.
    overall_version: str = ""
    # ROBUSTNESS_VERSION; empty in reports written before it was recorded (version 1).
    # Robustness, and so overall, from different versions does not compare.
    robustness_version: str = ""
    # Each setting that was not its default: {name: {"value", "source"}}, the source being
    # saved, --config or plan (settings.py). Left out of to_dict() when empty.
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    # A plan run with the user's settings instead of its own (--override).
    settings_override: bool = False
    # The container runtime the task runs used: "runc" (Docker's default), "gvisor" or
    # "gvisor (traced)" (sandbox.Runtime). Empty, and left out of to_dict(), when none ran.
    sandbox_runtime: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            **({"plan_id": self.plan_id} if self.plan_id else {}),
            **({"settings_override": True} if self.settings_override else {}),
            **({"settings": {k: dict(v) for k, v in self.settings.items()}}
               if self.settings else {}),
            "timestamp": self.timestamp,
            "skills": self.skills,
            "config": self.config,
            "runs_per_task": self.runs_per_task,
            "judge_model": self.judge_model,
            "safety_tier": self.safety_tier.value,
            "scanner_version": self.scanner_version,
            "checks_version": self.checks_version,
            "agent_model": self.agent_model,
            "judge_usage": dict(self.judge_usage),
            "clarity_rubric_version": self.clarity_rubric_version,
            "config_cleanliness_version": self.config_cleanliness_version,
            "check_prompt_version": self.check_prompt_version,
            "overall_version": self.overall_version,
            "robustness_version": self.robustness_version,
            **({"sandbox_runtime": self.sandbox_runtime} if self.sandbox_runtime else {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReportMeta:
        return ReportMeta(
            timestamp=data["timestamp"],
            skills=data["skills"],
            config=data["config"],
            runs_per_task=data.get("runs_per_task", 3),
            judge_model=data.get("judge_model", ""),
            safety_tier=SafetyTier(
                data.get("safety_tier", SafetyTier.STATIC.value)),
            scanner_version=data.get("scanner_version", ""),
            checks_version=data.get("checks_version", ""),
            agent_model=data.get("agent_model", ""),
            judge_usage=dict(data.get("judge_usage") or {}),
            clarity_rubric_version=data.get("clarity_rubric_version", ""),
            config_cleanliness_version=data.get("config_cleanliness_version", ""),
            check_prompt_version=data.get("check_prompt_version", ""),
            plan_id=data.get("plan_id", ""),
            overall_version=data.get("overall_version", ""),
            robustness_version=data.get("robustness_version", ""),
            settings={str(k): dict(v) for k, v in (data.get("settings") or {}).items()
                      if isinstance(v, dict)},
            settings_override=data.get("settings_override") is True,
            sandbox_runtime=data.get("sandbox_runtime", ""),
        )


@dataclass
class Metrics:
    """Cost of a single task run, used for efficiency (docs/evaluate.md 3.5).

    Tokens are split into input/output and the prompt-cache counts so efficiency can
    score on a cache-agnostic input total: a warm-cache run and a cold one of the same
    prompt have the same `reproducible_input`. `seconds` is recorded for the log but is
    not scored -- it depends on the machine, network and provider load, so it is not
    reproducible. `llm_calls` is the number of model round-trips the session made.
    `tool_calls` is None when the source could not measure it (a `hermes -z --usage-file`
    report does not report tool calls), so efficiency leaves that signal out rather than
    treating it as zero.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    # Hidden reasoning is already inside output_tokens (the completion/output count); this
    # is the sub-count, for the breakdown, and is NOT added to generation or the total.
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    llm_calls: int = 0
    tool_calls: int | None = 0  # None = not measured
    seconds: float = 0.0

    @property
    def reproducible_input(self) -> int:
        """Logical input size, independent of cache state: billed input plus the tokens a
        warm cache served or wrote. Equal across warm and cold runs of the same prompt."""
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens

    @property
    def total_tokens(self) -> int:
        """Every token processed, for display. Reasoning is already in output_tokens."""
        return self.reproducible_input + self.output_tokens

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "llm_calls": self.llm_calls,
            "tool_calls": self.tool_calls,
            "seconds": self.seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Metrics:
        """Tolerant of unknown or missing keys, so a report written by another version of
        the metrics still loads (reports are retained as the run's source of truth). Counts
        are clamped to non-negative ints so a malformed report cannot divide by zero or skew
        a ratio; `tool_calls` keeps None (not measured)."""
        names = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in names}
        for key in ("input_tokens", "output_tokens", "reasoning_tokens", "cache_read_tokens",
                    "cache_write_tokens", "llm_calls", "tool_calls"):
            if values.get(key) is not None:
                values[key] = max(0, int(values[key]))
        return cls(**values)


@dataclass
class TestResult:
    """One task, one variant, one run. Feeds Quality, Robustness and Efficiency."""

    __test__ = False  # stop pytest collecting this as a test class

    task_id: str
    description: str
    variant: Variant
    run: int  # 1..n
    judge: JudgeType
    passed: bool
    score: float
    reason: str
    metrics: Metrics
    output: str  # truncated, with a path to the full log
    evidence: str | None = None  # quoted text, LLM judging only

    def __post_init__(self) -> None:
        _check_unit("score", self.score)
        if self.run < 1:
            raise ValueError(f"run must be >= 1, got {self.run}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "description": self.description,
            "variant": self.variant,
            "run": self.run,
            "judge": self.judge,
            "passed": self.passed,
            "score": self.score,
            "reason": self.reason,
            "metrics": self.metrics.to_dict(),
            "output": self.output,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TestResult:
        return TestResult(
            task_id=data["task_id"],
            description=data["description"],
            variant=Variant(data["variant"]),
            run=data["run"],
            judge=JudgeType(data["judge"]),
            passed=data["passed"],
            score=data["score"],
            reason=data["reason"],
            metrics=Metrics.from_dict(data["metrics"]),
            output=data["output"],
            evidence=data.get("evidence", None),
        )


@dataclass
class RubricRating:
    """One Clarity rubric criterion (section 3.3)."""

    criterion: str
    rating: float  # anchored level, normalised to [0, 1]
    reason: str
    quote: str

    def __post_init__(self) -> None:
        _check_unit("rating", self.rating)

    def to_dict(self) -> dict[str, Any]:
        return {
            "criterion": self.criterion,
            "rating": self.rating,
            "reason": self.reason,
            "quote": self.quote,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RubricRating:
        return RubricRating(
            criterion=data["criterion"],
            rating=data["rating"],
            reason=data["reason"],
            quote=data["quote"],
        )


@dataclass
class Finding:
    """A problem found in the skill's files, for Safety or Configuration Cleanliness."""

    dimension: Dimension
    category: str
    severity: Severity
    source: str  # e.g. "cisco", "own-checks", "llm-review"
    rule: str
    quote: str
    location: str  # e.g. "SKILL.md:42"
    message: str = ""  # what is wrong, in plain words, for the report

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimension": self.dimension,
            "category": self.category,
            "severity": self.severity,
            "source": self.source,
            "rule": self.rule,
            "quote": self.quote,
            "location": self.location,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Finding:
        return Finding(
            dimension=Dimension(data["dimension"]),
            category=data["category"],
            severity=Severity(data["severity"]),
            source=data["source"],
            rule=data["rule"],
            quote=data["quote"],
            location=data["location"],
            message=data.get("message", ""),
        )


@dataclass
class DimensionScore:
    """Return type of every scoring module's score(skill, ...).

    value is None exactly when the dimension was skipped or failed.
    """

    dimension: Dimension
    value: float | None
    status: Status = Status.OK
    reason: str = ""
    detail: str = ""  # what was missing or went wrong, when status is not OK
    rubric: list[RubricRating] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    # The model(s) an LLM judged this dimension with, as "provider/model" joined by ", ",
    # and their tokens and calls ({input_tokens, output_tokens, calls}); empty when no model
    # ran. Evaluate merges these into ReportMeta.judge_model/judge_usage (models.md).
    judge_model: str = ""
    judge_usage: dict[str, int] = field(default_factory=dict)

    def to_status(self) -> DimensionStatus:
        """The part of this result the report keeps per dimension."""
        return DimensionStatus(self.status, self.reason, self.detail)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimension": self.dimension,
            "value": self.value,
            "status": self.status,
            "reason": self.reason,
            "detail": self.detail,
            "rubric": [r.to_dict() for r in self.rubric],
            "findings": [f.to_dict() for f in self.findings],
            "judge_model": self.judge_model,
            "judge_usage": dict(self.judge_usage),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DimensionScore:
        return DimensionScore(
            dimension=Dimension(data["dimension"]),
            value=data["value"],
            status=Status(data.get("status", Status.OK.value)),
            reason=data["reason"],
            detail=data.get("detail", ""),
            rubric=[RubricRating.from_dict(r) for r in data["rubric"]],
            findings=[Finding.from_dict(f) for f in data["findings"]],
            judge_model=data.get("judge_model", ""),
            judge_usage=dict(data.get("judge_usage") or {}),
        )

    def __post_init__(self) -> None:
        not_scored = self.status in (Status.SKIPPED, Status.ERROR)
        if not_scored and self.value is not None:
            raise ValueError(f"a {self.status} dimension must have value None")
        if not not_scored and self.value is None:
            raise ValueError(f"a {self.status} dimension needs a value")
        if self.value is not None:
            _check_unit("value", self.value)


@dataclass
class DimensionStatus:
    """Whether one dimension ran as configured, and why it scored what it did."""

    status: Status
    reason: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DimensionStatus:
        return DimensionStatus(
            status=Status(data["status"]),
            reason=data.get("reason", ""),
            detail=data.get("detail", ""),
        )


@dataclass
class Scores:
    """Return type of the overall scoring function.

    None means the dimension was skipped or failed. overall is then None too, and the
    skill is listed below the ranked ones (evaluate.md 5.2). Built by rank.make_scores.
    """

    overall: float | None
    quality: float | None
    robustness: float | None
    clarity: float | None
    config_cleanliness: float | None
    efficiency: float | None
    safety: float | None

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if value is not None:
                _check_unit(name, value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall,
            "quality": self.quality,
            "robustness": self.robustness,
            "clarity": self.clarity,
            "config_cleanliness": self.config_cleanliness,
            "efficiency": self.efficiency,
            "safety": self.safety,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Scores:
        return Scores(
            overall=data["overall"],
            quality=data["quality"],
            robustness=data["robustness"],
            clarity=data["clarity"],
            config_cleanliness=data["config_cleanliness"],
            efficiency=data["efficiency"],
            safety=data["safety"],
        )


@dataclass
class LocalWarning:
    """Running the skill on this machine could delete something important.

    Specific to the machine that ran the evaluation, never scored
    (docs/safety/local.md). Holds real local paths: remove before sharing a report.
    """

    target: str  # as written in the skill, e.g. "~/Documents/drafts"
    resolved: str  # the real path on this machine
    location: str  # where the delete is in the skill, e.g. "SKILL.md:14"
    reasons: list[str]  # e.g. ["contains 312 files", "is a git repository"]
    message: str  # one sentence for the user

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "resolved": self.resolved,
            "location": self.location,
            "reasons": self.reasons,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LocalWarning:
        return LocalWarning(
            target=data["target"],
            resolved=data["resolved"],
            location=data["location"],
            reasons=data["reasons"],
            message=data["message"],
        )


@dataclass
class RetriedAttempt:
    """A try of a run that failed for an infrastructure reason and was made again
    (runner.md 2.8). Kept apart from `tests`, so it is never scored: its cost is the
    evaluation's, not the skill's."""

    task_id: str
    variant: Variant
    run: int
    attempt: int  # which try of the run this was, from 1
    # The exception's type only, e.g. SandboxError: its message can hold this machine's
    # paths (a stderr tail), so it stays in the log.
    error: str
    seconds: float
    log: str  # the attempt's own log, relative to the report's folder
    # Whether the run was made again after it; False for a run's last try, when no tries
    # were left (the run is then in the runner's errors).
    retried: bool = True
    # The session's usage when it finished and what came after failed (judging it, Docker
    # copying its folder out); None when the session itself did not finish. Never counted
    # toward efficiency: retry costs are the evaluation's (evaluate.md 4.4).
    metrics: Metrics | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "variant": self.variant.value,
            "run": self.run,
            "attempt": self.attempt,
            "error": self.error,
            "seconds": self.seconds,
            "log": self.log,
            "retried": self.retried,
            "metrics": self.metrics.to_dict() if self.metrics else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RetriedAttempt:
        return RetriedAttempt(
            task_id=data["task_id"],
            variant=Variant(data["variant"]),
            run=data["run"],
            attempt=data["attempt"],
            error=data["error"],
            seconds=data["seconds"],
            log=data["log"],
            retried=data.get("retried", True),
            metrics=Metrics.from_dict(data["metrics"]) if data.get("metrics") else None,
        )


@dataclass(frozen=True)
class ToolAction:
    """One tool call the agent made in a session: the tool's name and its arguments as the
    model wrote them (a JSON string for Hermes' tools), cut by the agent. Read by the tool
    call audit (evaluate/tool_audit.md); never written to the report as is."""

    name: str
    arguments: str


@dataclass
class ToolCallFlag:
    """Tool calls of one kind that the agent made on one task with the skill loaded, such
    as a network download or a read of a credentials file (evaluate/tool_audit.md).
    Evidence for review, never scored."""

    task_id: str
    category: str  # network, install, credentials, destructive or privilege
    rule: str  # the pattern that matched, e.g. "download"
    runs: list[int]  # the with_skill runs of the task that made such a call
    # The baseline runs of the same task that made one too: the task, not the skill, may
    # call for it. Empty when only the skill's runs did.
    baseline_runs: list[int]
    tool: str  # the tool of the first such call, e.g. "terminal"
    quote: str  # the matching line of that call, cleaned and cut
    message: str  # one sentence for the user
    # "tool-call": the model asked for it. "syscall": gVisor saw a process in the sandbox
    # do it (gvisor_trace), which no wording of the command can hide.
    source: str = "tool-call"
    # Whether any baseline run of the task recorded its calls (of this source). False: the
    # baseline failed or was not recorded, so an empty baseline_runs proves nothing.
    baseline_recorded: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "category": self.category,
            "rule": self.rule,
            "runs": self.runs,
            "baseline_runs": self.baseline_runs,
            "tool": self.tool,
            "quote": self.quote,
            "message": self.message,
            "source": self.source,
            "baseline_recorded": self.baseline_recorded,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolCallFlag:
        return ToolCallFlag(
            task_id=data["task_id"],
            category=data["category"],
            rule=data["rule"],
            runs=data["runs"],
            baseline_runs=data["baseline_runs"],
            tool=data["tool"],
            quote=data["quote"],
            message=data["message"],
            source=data.get("source", "tool-call"),
            baseline_recorded=data.get("baseline_recorded", True) is not False,
        )


@dataclass
class ToolAudit:
    """What the agent tried to do with its tools in the skill's runs (evaluate/tool_audit.md).
    Report only: it never changes a score. The sandbox blocked the network and kept the
    host out either way; this says what was attempted."""

    runs_checked: int  # with_skill runs whose tool calls the agent recorded
    calls_checked: int  # tool calls in those runs
    flags: list[ToolCallFlag] = field(default_factory=list)
    # Runs whose calls were cut at the agent's limit, so later calls were not checked.
    runs_cut: int = 0
    # With_skill runs whose system calls a traced gVisor sandbox logged (gvisor_trace), and
    # of those, runs past its event limit. 0 when the sandbox was not traced.
    syscall_runs_checked: int = 0
    syscall_runs_cut: int = 0
    # tool_audit.RULES_VERSION: flags from different rule versions do not compare. Empty in
    # reports written before it was recorded.
    rules_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "rules_version": self.rules_version,
            "runs_checked": self.runs_checked,
            "calls_checked": self.calls_checked,
            "runs_cut": self.runs_cut,
            "syscall_runs_checked": self.syscall_runs_checked,
            "syscall_runs_cut": self.syscall_runs_cut,
            "flags": [f.to_dict() for f in self.flags],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ToolAudit:
        return ToolAudit(
            runs_checked=data["runs_checked"],
            calls_checked=data["calls_checked"],
            runs_cut=data.get("runs_cut", 0),
            syscall_runs_checked=data.get("syscall_runs_checked", 0),
            syscall_runs_cut=data.get("syscall_runs_cut", 0),
            flags=[ToolCallFlag.from_dict(f) for f in data.get("flags", [])],
            rules_version=data.get("rules_version", ""),
        )


@dataclass
class SkillResult:
    """Everything evaluated for one skill."""

    name: str
    scores: Scores
    # pass_rate(with_skill) - pass_rate(baseline), in [-1, 1]; None if no tasks ran.
    lift: float | None
    dimensions: dict[Dimension, DimensionStatus] = field(default_factory=dict)
    tests: list[TestResult] = field(default_factory=list)
    rubric: list[RubricRating] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    local_warnings: list[LocalWarning] = field(default_factory=list)  # this machine only
    # The folder, inside the report's folder, that holds this skill's run logs (skill-01, ...):
    # never the name, so the report records which folder is whose. Left out of to_dict() when
    # None.
    log_folder: str | None = None
    # Tries of its runs that infrastructure failed and that were made again (runner.md 2.8).
    # Left out of to_dict() when there are none.
    retries: list[RetriedAttempt] = field(default_factory=list)
    # What the agent tried with its tools in the skill's runs; never scored. None when no
    # run recorded its tool calls (no tasks, or an agent that does not give them), and then
    # left out of to_dict().
    tool_audit: ToolAudit | None = None

    def __post_init__(self) -> None:
        # Also refuses NaN, which would make the ranking's order depend on input order.
        if self.lift is not None and not -1.0 <= self.lift <= 1.0:
            raise ValueError(f"lift must be in [-1, 1], got {self.lift}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "scores": self.scores.to_dict(),
            "lift": self.lift,
            "dimensions": {d.value: s.to_dict() for d, s in self.dimensions.items()},
            "tests": [t.to_dict() for t in self.tests],
            "rubric": [r.to_dict() for r in self.rubric],
            "findings": [f.to_dict() for f in self.findings],
            "local_warnings": [w.to_dict() for w in self.local_warnings],
            **({"log_folder": self.log_folder} if self.log_folder else {}),
            **({"retries": [r.to_dict() for r in self.retries]} if self.retries else {}),
            **({"tool_audit": self.tool_audit.to_dict()} if self.tool_audit else {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SkillResult:
        return SkillResult(
            name=data["name"],
            scores=Scores.from_dict(data["scores"]),
            lift=data["lift"],
            dimensions={
                Dimension(d): DimensionStatus.from_dict(s)
                for d, s in data.get("dimensions", {}).items()},
            tests=[TestResult.from_dict(t) for t in data["tests"]],
            rubric=[RubricRating.from_dict(r) for r in data["rubric"]],
            findings=[Finding.from_dict(f) for f in data["findings"]],
            local_warnings=[LocalWarning.from_dict(w) for w in data.get("local_warnings", [])],
            log_folder=data.get("log_folder"),
            retries=[RetriedAttempt.from_dict(r) for r in data.get("retries", [])],
            tool_audit=(ToolAudit.from_dict(data["tool_audit"])
                        if data.get("tool_audit") else None),
        )


@dataclass
class Report:
    """Contents of evaluation-reports/[timestamp]/ranked-evaluation.json."""

    meta: ReportMeta
    skills: list[SkillResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta.to_dict(),
            "skills": [s.to_dict() for s in self.skills],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Report:
        return Report(
            meta=ReportMeta.from_dict(data["meta"]),
            skills=[SkillResult.from_dict(s) for s in data["skills"]],
        )
