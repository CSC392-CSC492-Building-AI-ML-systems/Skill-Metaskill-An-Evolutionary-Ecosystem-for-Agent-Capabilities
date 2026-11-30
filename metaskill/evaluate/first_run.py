"""What a first-time user needs to be told (docs/evaluate.md, section 7): the task file a
skill already has beside it, and what a call would run before it runs.

Nothing here runs a task or calls a model.
"""

from __future__ import annotations

from pathlib import Path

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
    """Whether `skill` is the only skill in its folder, and that folder is not one itself."""
    parent = skill.parent
    if (parent / "SKILL.md").is_file():
        return False
    return not any(child != skill and (child / "SKILL.md").is_file()
                   for child in (p.resolve() for p in parent.iterdir()))


def preview(skills: list[str], config: EvaluationConfig, tasks: list[Task] | None) -> list[str]:
    """What evaluate or rank would do with these settings, in lines for the user.
    `skills` are the names of the skills that load; `tasks` is None with no task file."""
    lines = [f"{len(skills)} skill(s): {', '.join(skills)}"]
    if tasks is None:
        lines.append("No task file: no agent sessions, and Quality, Robustness and Efficiency "
                     "would be skipped. Add --tasks <file>, or draft tasks with "
                     "/metaskill configure <skill>.")
    else:
        runs = config.runs_per_task
        each = len(tasks) * 2 * runs  # one skill's sessions: with and without it
        sessions = each * len(skills)
        checks = sum(c.judge is JudgeType.LLM for t in tasks for c in t.checks)
        lines.append(f"{sessions} agent sessions: {len(tasks)} task(s) x {runs} run(s) x with "
                     f"and without the skill x {len(skills)} skill(s).")
        lines.append(f"Agent model: {_model(config.agent_provider, config.agent_model)}. Each "
                     f"session may take {config.agent_max_iterations} model turns and "
                     f"{config.agent_timeout:g} s.")
        lines.append(f"Up to {min(config.max_parallel_runs, each)} session(s) at once, fewer if "
                     "this machine has less room. They run in a Docker sandbox, which this "
                     "preview did not check.")
        if checks:
            lines.append(f"About {checks * 2 * runs * len(skills)} judge calls for the tasks' LLM "
                         "checks.")
        lines.append("A session ended by a rate limit or a passing infrastructure failure is "
                     "made again, which adds sessions.")
    judge = _model(config.judge_provider, config.judge_model)
    deep = (", and the deep safety tier makes model calls for each skill"
            if config.safety_tier is SafetyTier.DEEP else "")
    lines.append(f"Clarity asks the judge ({judge}) about each skill{deep}.")
    return lines


def _model(provider: str, model: str) -> str:
    named = "/".join(part for part in (provider, model) if part)
    return named or "Hermes' default model"
