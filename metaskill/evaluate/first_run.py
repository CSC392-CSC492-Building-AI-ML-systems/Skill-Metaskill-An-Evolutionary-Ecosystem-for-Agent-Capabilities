"""What a first-time user needs to be told (docs/evaluate.md, section 7): the task file a
skill already has beside it, and what a call would run before it runs.

Nothing here runs a task or calls a model.
"""

from __future__ import annotations

import os
from pathlib import Path

from ..links import is_link
from .models import EvaluationConfig, JudgeType, SafetyTier, Task
from .tasks import TaskError, load_tasks

# Where a skill's task file is looked for, from a folder.
TASK_FILES = (Path("tasks.json"), Path("evals") / "tasks.json")


def find_task_file(skill: Path) -> tuple[Path | None, Path | None]:
    """(a task file beside the skill that could be run, a task file inside the skill's
    folder). Either may be None.

    Beside: `tasks.json` or `evals/tasks.json` in the folder that holds the skill, and only
    where it is the one skill there, since beside several skills the file could be any of
    theirs. It must load. Inside: such a file is never run (evaluate refuses it, since the
    skill's copy in the sandbox would hold the answers), so it is returned for the user to
    move. A file in the plans folder runs only through its plan, so it is not offered.
    """
    from . import plans

    try:
        skill = Path(skill).resolve()
        inside = next((skill / name for name in TASK_FILES if (skill / name).is_file()), None)
        parent = skill.parent
        for name in TASK_FILES:
            found = parent / name
            if not found.is_file():
                continue
            resolved = found.resolve()
            if resolved.is_relative_to(skill) or plans.holds(found) or not _only_skill(skill):
                continue
            try:
                tasks = load_tasks(found)
            except TaskError:  # e.g. some other tool's tasks.json
                continue
            if any(f.resolve().is_relative_to(skill) for t in tasks for f in t.fixtures):
                continue
            return found, inside
    except (OSError, RuntimeError, ValueError):  # a folder that cannot be read
        return None, None
    return None, inside


def _only_skill(skill: Path) -> bool:
    """Whether `skill` is the only skill in its folder, and that folder is not one itself.
    A linked folder beside it counts as another skill: it is not looked into (links.py), and
    it may be one. Files are passed over without a further look, so a big folder is quick."""
    parent = skill.parent
    if (parent / "SKILL.md").is_file():
        return False
    own = os.path.normcase(skill.name)
    with os.scandir(parent) as entries:
        for entry in entries:
            if os.path.normcase(entry.name) == own or not entry.is_dir():
                continue
            if is_link(entry.path) or os.path.isfile(os.path.join(entry.path, "SKILL.md")):
                return False
    return True


def preview(skills: list[str], config: EvaluationConfig, tasks: list[Task] | None,
            judge_available: bool) -> list[str]:
    """What evaluate or rank would do with these settings, in lines for the user.
    `skills` are the names of the skills that load; `tasks` is None with no task file;
    `judge_available` is whether Hermes gives model access for the judge."""
    lines = [f"{len(skills)} skill(s): {', '.join(skills)}"]
    if tasks is None:
        lines.append("No task file: no agent sessions, and Quality, Robustness and Efficiency "
                     "would be skipped. Add --tasks <file>, or draft tasks with "
                     "/metaskill evaluate plan <skill>.")
    else:
        # Without a judge, the runner makes no run of a task that has an LLM check.
        unjudged = [] if judge_available else [
            t for t in tasks if any(c.judge is JudgeType.LLM for c in t.checks)]
        tasks = [t for t in tasks if t not in unjudged]
        if unjudged:
            lines.append(f"{len(unjudged)} task(s) with LLM checks would not run: no judge "
                         "model is available here.")
        if tasks:
            lines += _sessions(len(skills), config, tasks)
        else:
            lines.append("No task would run, so there would be no agent sessions.")
    deep = config.safety_tier is SafetyTier.DEEP
    if judge_available:
        judge = _model(config.judge_provider, config.judge_model)
        also = ", and the deep safety tier makes model calls for each skill" if deep else ""
        lines.append(f"Clarity asks the judge ({judge}) about each skill{also}.")
    else:
        also = ", and the deep safety tier would run without its LLM review" if deep else ""
        lines.append(f"No judge model is available here, so Clarity would be skipped{also}.")
    return lines


def _sessions(skills: int, config: EvaluationConfig, tasks: list[Task]) -> list[str]:
    """The lines about the task runs of `tasks`, at least one, for `skills` skills."""
    lines: list[str] = []
    runs = config.runs_per_task
    each = len(tasks) * 2 * runs  # one skill's sessions: with and without it
    sessions = each * skills
    checks = sum(c.judge is JudgeType.LLM for t in tasks for c in t.checks)
    lines.append(f"{sessions} agent sessions: {len(tasks)} task(s) x {runs} run(s) x with "
                 f"and without the skill x {skills} skill(s).")
    lines.append(f"Agent model: {_model(config.agent_provider, config.agent_model)}. Each "
                 f"session may take {config.agent_max_iterations} model turns and "
                 f"{config.agent_timeout:g} s.")
    lines.append(f"Up to {min(config.max_parallel_runs, each)} session(s) at once, fewer if "
                 "this machine has less room. They run in a Docker sandbox, which this "
                 "preview did not check.")
    if checks:
        lines.append(f"About {checks * 2 * runs * skills} judge calls for the tasks' LLM "
                     "checks.")
    lines.append("A session ended by a rate limit or a passing infrastructure failure is "
                 "made again, which adds sessions.")
    return lines


def _model(provider: str, model: str) -> str:
    named = "/".join(part for part in (provider, model) if part)
    return named or "Hermes' default model"
