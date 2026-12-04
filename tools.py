"""Tool handlers — what runs when the LLM calls each tool.

The handler validates arguments and routes to the generalize, personalize,
evaluate and rank pipelines. Detected values, quotes and finding text must never
be put in a response, because the response goes into the agent's context.

Handlers must return a JSON string on every path and never raise.

Plugins run in the Hermes gateway, whose own folder is the Hermes install, so a relative
path means the folder of the user's session, not os.getcwd().
"""

import difflib
import importlib
import json
import os
import re
import tempfile
import textwrap
import time
import unicodedata
from datetime import datetime
from pathlib import PurePath

DEFAULT_OUTPUT_DIR = "metaskill-output"

SKILL_HELP = (
    "A skill is a name (claude-code), a category/name (autonomous-ai-agents/claude-code) "
    "or a path. /metaskill skills [text] lists the ones you can use."
)
USAGE = (
    "Usage:\n"
    "\n"
    "/metaskill generalize <skill>                      make a shareable copy\n"
    "/metaskill generalize review <skill> [approve all | approve 1,3 skip 2]\n"
    "                                                   decide what it left for review\n"
    "/metaskill personalize <template>                  write a config to fill in\n"
    "/metaskill personalize <template> --config <file>  fill in your values\n"
    "\n"
    "/metaskill evaluate <skill>                        score one skill\n"
    "/metaskill evaluate rank <skill>, <skill>          compare skills\n"
    "/metaskill evaluate plan <skill>, <skill> --name <name>\n"
    "                                                   draft test tasks\n"
    "/metaskill evaluate plans                          list plans\n"
    "/metaskill evaluate view <plan>                    show a plan again\n"
    "/metaskill evaluate approve <plan>                 approve it\n"
    "/metaskill evaluate rank <plan>                    run it (evaluate <plan>: one skill)\n"
    "/metaskill evaluate settings                       evaluate's settings\n"
    "/metaskill evaluate stop                           stop a run (Ctrl-C does not)\n"
    "\n"
    "/metaskill skills [text]                           list skills you can use\n"
    "/metaskill quality-pilot                           bundled synthetic task only\n"
    "\n"
    "Options: evaluate and evaluate rank take --tasks <file>, --config <file> and\n"
    "--preview (says what would run; runs nothing). generalize takes --output <dir> and\n"
    "--decisions <file>; generalize review takes --from <dir>; personalize takes\n"
    "--output <dir>; evaluate plan takes --note <text>. evaluate settings takes\n"
    "show | set <setting> <value> | reset [<setting>]. A skill named like a word after\n"
    "evaluate (rank, plan, plans, view, approve, settings, stop) needs a path: ./plans.\n"
    f"{SKILL_HELP}"
)

# operation -> (module, entry point)
_ENTRY_POINTS = {
    "generalize": ("metaskill.generalize", "generalize_skill"),
    "personalize": ("metaskill.personalize", "personalize_skill"),
    "evaluate": ("metaskill.evaluate", "evaluate_skill"),
    "rank": ("metaskill.evaluate", "rank_skills"),
}
EVALUATION = ("evaluate", "rank")  # these write to evaluation-reports/ and need ctx
# What can follow /metaskill, in any case. A malformed one of these prints its usage.
_COMMANDS = ("generalize", "personalize", "evaluate", "skills", "quality-pilot")
# Words that were commands before they were typed after generalize or evaluate: each is
# answered with the usage lines it is closest to, and never sent to the agent, which would
# only guess at it. They are not aliases: nothing runs.
_EVALUATE_PLAN = "evaluate plan <skill>, <skill> [--name <name>] [--note <text>]"
_MOVED = {
    "rank": ["evaluate rank <skill>, <skill> [--tasks <file>] [--config <file>] [--preview]",
             "evaluate rank <plan>"],
    "review": ["generalize review <skill> [--from <dir>] [approve all | approve 1,3 skip 2]"],
    "approve": ["evaluate approve <plan>"],
    "plans": ["evaluate plans"],
    "view-plan": ["evaluate view <plan>"],
    "plan": [_EVALUATE_PLAN],
    "configure": [_EVALUATE_PLAN],
    "settings": ["evaluate settings [show | set <setting> <value> | reset [<setting>]]"],
    "stop": ["evaluate stop"],
    "evaluate view-plan": ["evaluate view <plan>"],  # its name before view
}


def _unknown_moved(word):
    """What an old command word prints: the usage lines it is closest to."""
    lines = "\n".join(f"  /metaskill {line}" for line in _MOVED[word])
    return f"✗ Unknown command: {word}\n\n{lines}\n\n/metaskill alone lists every command."


def _command_usage(command):
    """The usage lines of one command, for a request of that command that could not be read."""
    typed = _typed(command)
    lines = [line for line in USAGE.splitlines() if line.startswith(f"/metaskill {typed} ")
             or line == f"/metaskill {typed}"]
    return "\n".join([f"✗ /metaskill {typed} could not read that: an option it does not take, "
                      "or one given twice. Nothing was run.", "", *lines,
                      "", "/metaskill alone lists every command and its options."])


def _typed(operation):
    """How the user types an operation: rank is `evaluate rank`."""
    return "evaluate rank" if operation == "rank" else operation


def _error(operation, message):
    return {"operation": operation, "status": "error", "error": message}


def _skill_name(skill_path):
    path = os.path.normpath(skill_path)
    if os.path.basename(path).lower() == "skill.md":
        path = os.path.dirname(path)
    return os.path.basename(path) or "skill"


def default_output_path(operation, skill_path):
    name = _skill_name(skill_path)
    if operation == "generalize":
        return os.path.join(DEFAULT_OUTPUT_DIR, f"{name}-template")
    # personalize reads generalize's output, gcp-template or its generalized-skill folder:
    # either is the gcp skill, so the result is gcp-personalized.
    if name == "generalized-skill":
        parent = os.path.dirname(os.path.normpath(skill_path))
        if parent:
            name = _skill_name(parent)
    # As the config to fill in is named: without -template, -reviewed or -reviewed-N.
    name = re.sub(r"-(template|reviewed(-\d+)?)$", "", name) or name
    return os.path.join(DEFAULT_OUTPUT_DIR, f"{name}-personalized")


def _load_entry_point(operation):
    """Import the pipeline lazily so the plugin loads before it is implemented."""
    module_name, func_name = _ENTRY_POINTS[operation]
    if __package__:
        module_name = f"{__package__}.{module_name}"
    try:
        return getattr(importlib.import_module(module_name), func_name)
    except (ImportError, AttributeError):
        return None


def _session_cwd(ctx):
    """The folder of the user's session, or "" on a Hermes without ctx.session_cwd."""
    session_cwd = getattr(ctx, "session_cwd", None)
    return session_cwd() if callable(session_cwd) else ""


def _in_session(cwd, path):
    """A path the user gave, as they mean it: a leading ~ is their home folder, as in a
    shell, and a relative path is from their session's folder (an absolute one stays).
    Without the ~ first, ~/tasks.json would be a folder named "~" in the session. Only ~
    alone or ~/...: ~name is another user's home (on Windows, the folder beside the user's
    own), and a file called ~name in the session must stay that file."""
    if path == "~" or path.startswith(("~/", "~" + os.sep)):
        try:
            path = os.path.expanduser(path)
        except RuntimeError:  # no home folder can be found (a service without HOME)
            pass
    return os.path.join(cwd, path)


def _skill_names(operation, skill_path, cwd=""):
    """The skills of a request as given. rank takes a comma separated list
    (docs/evaluate.md 2); a path that exists is one skill, even with a comma in it."""
    if operation != "rank" or os.path.exists(_in_session(cwd, skill_path)):
        return [skill_path]
    names = (name.strip().strip("\"'") for name in skill_path.split(","))
    return [name for name in names if name]


def _installed_skills():
    """(folder, category/name, the lowercase names it goes by) of each skill Hermes has
    installed. It goes by its folder name, category/name and frontmatter name. Empty
    outside Hermes."""
    try:
        from agent.skill_utils import (
            get_all_skills_dirs,
            iter_skill_index_files,
            parse_frontmatter,
        )
    except ImportError:
        return []
    skills = []
    for root in get_all_skills_dirs():
        for skill_md in iter_skill_index_files(root, "SKILL.md"):
            folder = skill_md.parent
            relative = folder.relative_to(root).as_posix()
            names = {folder.name, relative}
            try:
                frontmatter, _ = parse_frontmatter(skill_md.read_text(encoding="utf-8-sig"))
                name = frontmatter.get("name")
                if isinstance(name, str) and name:  # str() of a crafted value takes minutes
                    names.add(name)
            except (OSError, UnicodeDecodeError):
                pass  # still found by its folder
            skills.append((str(folder), relative, {name.casefold() for name in names}))
    return skills


# Folders not searched for skills, besides hidden ones such as .git and .venv.
_NOT_SEARCHED = {"node_modules", "__pycache__", "venv", "site-packages"}
_SEARCH_DEPTH = 5  # folders below the session folder
_SEARCH_LIMIT = 5000  # folders looked at, so a session in a large folder stays quick
_LISTED_GROUPS = 12  # lines of skills per section in /metaskill skills


def _local_skills(cwd):
    """The skill folders under cwd, relative and with /, and whether the search stopped
    at _SEARCH_LIMIT folders."""
    found, seen = [], 0
    for folder, subfolders, files in os.walk(cwd):
        seen += 1
        relative = os.path.relpath(folder, cwd)
        if any(name.casefold() == "skill.md" for name in files):
            found.append(relative.replace(os.sep, "/"))
            subfolders[:] = []  # a skill's own folders are not skills
        elif relative != "." and relative.count(os.sep) + 1 >= _SEARCH_DEPTH:
            subfolders[:] = []
        else:
            subfolders[:] = sorted(name for name in subfolders
                                   if not name.startswith(".") and name not in _NOT_SEARCHED)
        if seen >= _SEARCH_LIMIT:
            return sorted(found), True
    return sorted(found), False


def _suggestions(name, installed, local):
    """Up to three skills that a name which was not found may have meant."""
    wanted = name.replace("\\", "/").strip("/").casefold()
    options = sorted({relative for _, relative, _ in installed} | set(local))
    picks = [option for option in options if wanted and wanted in option.casefold()]
    by_name = {}
    for option in options:
        by_name.setdefault(option.rpartition("/")[2].casefold(), []).append(option)
    for close in difflib.get_close_matches(wanted.rpartition("/")[2], list(by_name), n=3):
        picks += by_name[close]
    return list(dict.fromkeys(picks))[:3]


def _find_skills(operation, skills, cwd):
    """The folders of the skills in a command, and what could not be found, with
    suggestions. A path that exists wins over a name."""
    paths, problems, installed, local = [], [], None, None
    for name in _skill_names(operation, skills, cwd):
        path = _in_session(cwd, name)
        if os.path.exists(path):
            paths.append(path)
            continue
        installed = _installed_skills() if installed is None else installed
        wanted = name.replace("\\", "/").strip("/").casefold()
        found = [(folder, relative) for folder, relative, names in installed if wanted in names]
        if len(found) == 1:
            paths.append(found[0][0])
        elif found:
            shown = [relative for _, relative in found]
            if len(set(shown)) < len(shown):  # the same category/name in two skill folders
                shown = [folder for folder, _ in found]
            problems.append(f"{name} matches {len(found)} skills: {', '.join(shown)}")
        else:
            local = _local_skills(cwd or os.getcwd())[0] if local is None else local
            close = _suggestions(name, installed, local)
            problems.append(f"No skill found for {name}."
                            + (f" Did you mean {', '.join(close)}?" if close else ""))
    return paths, problems


def _where(cwd):
    """Which folder relative paths start from: the session's, not Hermes' own."""
    return f"Folder: {cwd} (relative paths start here)"


def _grouped(paths):
    """`  category: name, name` lines for skill paths, at most _LISTED_GROUPS of them."""
    groups = {}
    for path in paths:
        parent, _, name = path.rpartition("/")
        groups.setdefault(parent or ".", []).append("(this folder)" if path == "." else name)
    lines = [f"  {parent}: {', '.join(names)}" for parent, names in groups.items()]
    if len(lines) > _LISTED_GROUPS:
        lines = lines[:_LISTED_GROUPS] + [f"  and {len(lines) - _LISTED_GROUPS} more folders"]
    return lines


def _list_skills(text, cwd):
    """`/metaskill skills [text]`: the skills under the session folder and installed in
    Hermes whose path or name contains text."""
    wanted = text.strip().casefold()
    local, stopped = _local_skills(cwd)
    local = [path for path in local if wanted in path.casefold()]
    installed = sorted(relative for _, relative, names in _installed_skills()
                       if wanted in relative.casefold() or any(wanted in n for n in names))
    total = len(local) + len(installed)
    if not total:
        head = f'No skills match "{text.strip()}".' if wanted else "No skills found."
        return _reply(head, _where(cwd))
    head = (f'{_count(total, "skill")} match "{text.strip()}"' if wanted
            else _count(total, "skill"))
    sections = []
    if local:
        listed = [f"  {p}" for p in local] if len(local) <= _LISTED_ONE_BY_ONE else _grouped(local)
        if stopped:
            listed.append(f"  (only the first {_SEARCH_LIMIT} folders were searched)")
        sections.append("\n".join(["Under this folder", *listed]))
    if installed:
        listed = ([f"  {p}" for p in installed] if len(installed) <= _LISTED_ONE_BY_ONE
                  else _grouped(installed))
        sections.append("\n".join(["Installed in Hermes", *listed]))
    example = min(local or installed, key=len)
    return _reply(head, *sections,
                  f"Use a name or a path: /metaskill evaluate {_arg(None, example)}")


_LISTED_ONE_BY_ONE = 12  # more than this are listed by folder


def run(operation, skill_path, config_path=None, output_path=None, ctx=None, tasks_path=None,
        plan_id=None, settings_mode=None, preview=False, decisions_path=None):
    """Validate arguments, route to the pipeline, and return a response dict."""
    if operation not in _ENTRY_POINTS:
        return _error(operation, f"unknown operation; expected one of {', '.join(_ENTRY_POINTS)}")
    cwd = _session_cwd(ctx)
    config_path = config_path and _in_session(cwd, config_path)
    output_path = output_path and _in_session(cwd, output_path)
    tasks_path = tasks_path and _in_session(cwd, tasks_path)
    decisions_path = decisions_path and _in_session(cwd, decisions_path)
    names = skill_path if isinstance(skill_path, list) else (
        _skill_names(operation, skill_path, cwd) if skill_path else [])
    paths = [_in_session(cwd, name) for name in names]
    if not paths:
        if operation in EVALUATION:  # docs/evaluate.md section 7
            return _error(operation, "skill_path is required; ask the user which skills "
                                     "to use: all installed skills, or a set they list")
        return _error(operation, "skill_path is required")
    if operation == "personalize" and not config_path:
        return _error(operation, "config_path is required for personalize")

    # The model resolves skill names to paths; point it back to that step on a miss.
    unknown = [path for path in paths if not os.path.exists(path)]
    if unknown:
        return _error(
            operation,
            f"skill_path does not exist: {unknown[0]}; find the skill's directory from its "
            "name and retry with that path",
        )
    if operation != "generalize" and config_path and not os.path.exists(config_path):
        return _error(operation, "config_path does not exist")
    if tasks_path and operation not in EVALUATION:
        return _error(operation, "tasks_path is only for evaluate and rank")
    if tasks_path and not os.path.isfile(tasks_path):
        return _error(operation, "tasks_path does not exist or is not a file")
    if decisions_path and operation != "generalize":
        return _error(operation, "decisions_path is only for generalize")
    if decisions_path and not os.path.isfile(decisions_path):
        return _error(operation, "decisions_path does not exist or is not a file")

    entry_point = _load_entry_point(operation)
    if entry_point is None:
        return _error(operation, f"{operation} is not implemented yet")

    target = paths if operation == "rank" else paths[0]
    if operation in EVALUATION:
        # output_path stays None by default: the config says where reports go.
        kwargs = {"config_path": config_path, "output_path": output_path,
                  "tasks_path": tasks_path, "ctx": ctx}
        if plan_id:
            kwargs["plan_id"] = plan_id
        if settings_mode:  # evaluate.SETTINGS_MODES: user, plan, override or fixed
            kwargs["settings_mode"] = settings_mode
        if preview:
            kwargs["preview"] = True
    else:
        # From the resolved path: skill_path can be a list, which has no name to take.
        # The default never collides: a second run writes <skill>-template-2, and so on.
        default = os.path.join(cwd, default_output_path(operation, target))
        kwargs = {"output_path": output_path or _next_free(default)}
        if operation == "personalize":
            kwargs["config_path"] = config_path
        if decisions_path:
            kwargs["decisions_path"] = decisions_path
    started = time.monotonic()
    try:
        result = entry_point(target, **kwargs)
    except Exception as exc:  # report the type only: messages may echo file contents
        failed = _error(operation, f"{operation} failed: {type(exc).__name__}")
        failed["elapsed_seconds"] = round(time.monotonic() - started, 1)
        return failed
    elapsed = round(time.monotonic() - started, 1)  # the whole run, task sessions included
    if (isinstance(result, dict) and result.get("status") == "error" and output_path
            and "already exists" in str(result.get("error", ""))):
        result["error"] = (f"{_shown_path(cwd, output_path)} already exists and is not empty: "
                           "name another folder with --output, or delete that one")

    response = {
        "operation": operation,
        "status": "ok",
        "artifacts": [],
        "counts": {},
        "unresolved": [],
        "warnings": [],
    }
    response.update(result or {})
    response["operation"] = operation
    response["elapsed_seconds"] = elapsed
    # One skill evaluated with no tasks, which a task file beside it could have given. For
    # rank, every skill must run the same tasks, so none is picked for the user.
    if (operation == "evaluate" and not tasks_path and not preview
            and response["status"] == "ok" and "task_runs" not in response):
        response["hints"] = _task_file_hints(paths[0], config_path)
        if not response["hints"]:
            del response["hints"]
    return response


def _task_file_hints(skill, config_path):
    """What to tell the user about a task file beside or inside `skill` (a folder or its
    SKILL.md). Nothing runs it: task runs are paid model calls, and the file holds check
    commands, so the user reads it and chooses."""
    try:
        module = "metaskill.evaluate.first_run"
        if __package__:
            module = f"{__package__}.{module}"
        folder, name = os.path.split(skill.rstrip("/" + os.sep))
        if name.lower() != "skill.md":
            folder = skill
        found, inside = importlib.import_module(module).find_task_file(folder)
    except Exception:  # a hint must not cost the result
        return []
    # With / on every system, as the reply prints paths: _tidy then takes the session
    # folder out of them on Windows too, and the command still runs there as printed.
    folder, found, inside = (None if p is None else PurePath(p).as_posix()
                             for p in (folder, found, inside))
    hints = []
    if found is not None:
        config = f' --config "{config_path}"' if config_path else ""
        hints.append(
            f"There is a task file beside this skill, which was not run: {found}. Read it, "
            "then see what running it would do with: /metaskill evaluate "
            f'"{folder}" --tasks "{found}"{config} --preview')
    if inside is not None:
        hints.append(
            f"There is a task file inside this skill's folder, which cannot be used: {inside}. "
            "The agent would read the checks there. Move it outside the folder, then pass it "
            "with --tasks <file>.")
    return [_printable(hint).replace("\n", " ") for hint in hints]


def metaskill(args, ctx=None, **kwargs):
    try:
        args = args if isinstance(args, dict) else {}
        if args.get("operation") == "settings":  # read only: the user changes them by command
            settings = _settings_module()
            try:
                shown = settings.show()
            except settings.SettingsError as e:
                return json.dumps({"success": False, "status": "error", "error": str(e)})
            return json.dumps({"success": True, "status": "ok", "operation": "settings",
                               "settings": shown,
                               "note": "Only the user can change these: /metaskill evaluate settings"})
        result = run(
            args.get("operation"),
            args.get("skill_path"),
            config_path=args.get("config_path"),
            output_path=args.get("output_path"),
            ctx=ctx,
            tasks_path=args.get("tasks_path"),
            decisions_path=args.get("decisions_path"),
        )
        result["success"] = result["status"] == "ok"
        return json.dumps(result)
    except Exception as exc:  # last resort: handlers must not raise
        return json.dumps(
            {"success": False, "status": "error",
                "error": f"metaskill failed: {type(exc).__name__}"}
        )


_COMMAND = re.compile(r"(\S+)\s+(.+?)")
# A trailing `--config FILE`, `--tasks FILE`, `--decisions FILE` or `--output DIR`; FILE is
# quoted, or runs to the end of the request or to another option.
_OPTION = re.compile(r"\s+--(config|tasks|decisions|output)\s+(\"[^\"]*\"|'[^']*'|"
                     r"(?:(?!\s+--(?:config|tasks|decisions|output)\s).)+?)\s*$")


def _parse_command(request):
    """(operation, skills, config file, task file[, decisions file[, output dir]]) of
    `<operation> <skills> [--config FILE] [--tasks FILE] [--decisions FILE] [--output DIR]`,
    options in any order, or None if the request has another shape."""
    options = {}
    while (option := _OPTION.search(request)) is not None:
        if option[1] in options:
            return None
        options[option[1]] = option[2].strip("\"'")
        request = request[:option.start()]
    match = _COMMAND.fullmatch(request)
    if match is None or match[1] not in _ENTRY_POINTS:
        return None
    operation, skills = match.groups()
    if "decisions" in options and operation != "generalize":
        return None
    if "output" in options and operation not in ("generalize", "personalize"):
        return None
    if operation == "generalize" and ("config" in options or "tasks" in options):
        return None
    if "output" in options:
        return (operation, skills.strip("\"'"), options.get("config"), options.get("tasks"),
                options.get("decisions"), options["output"])
    if "decisions" in options:  # generalize takes no config or tasks
        return operation, skills.strip("\"'"), None, None, options["decisions"]
    return operation, skills.strip("\"'"), options.get("config"), options.get("tasks")


_PREVIEW = re.compile(r"\s+--preview(?=\s|$)")
# Anything that was meant as the flag, whether or not it was read as one: `--preview=yes`,
# or the dash a phone writes for two hyphens.
_PREVIEW_MEANT = re.compile(r"(?:^|\s)(?:--|[\u2013\u2014])preview", re.IGNORECASE)
_PREVIEW_USAGE = ("Nothing was run. To preview: /metaskill evaluate <skill> [--tasks <file>] "
                  "[--config <file>] --preview, or evaluate rank <skill>, <skill> with the same "
                  "options "
                  "(each once).")


def _take_preview(request):
    """(request without `--preview`, whether it was there)."""
    rest, found = _PREVIEW.subn("", request)
    return rest, bool(found)


def _parse_evaluate_command(request):
    """Parse evaluation options while preserving quoted Windows paths."""
    import argparse
    import shlex

    parser = argparse.ArgumentParser(add_help=False, exit_on_error=False, allow_abbrev=False)
    parser.add_argument("skill", nargs="+")
    parser.add_argument("--config")
    parser.add_argument("--tasks")
    parser.add_argument("--quality-pilot", action="store_true")
    try:
        tokens = shlex.split(request, posix=False)[1:]
        if "--quality-pilot" not in tokens:
            return _parse_command(request), False
        args, unknown = parser.parse_known_args(tokens)
        if unknown:
            raise ValueError("Unknown evaluation option or extra argument.")
    except (ValueError, argparse.ArgumentError, SystemExit):
        raise ValueError(
            "Usage: /metaskill evaluate <skill> [--config <file>] [--tasks <file>] [--preview] "
            "[--quality-pilot]"
        ) from None
    return (
        ("evaluate", " ".join(part.strip("\"'") for part in args.skill),
         args.config.strip("\"'") if args.config else None,
         args.tasks.strip("\"'") if args.tasks else None),
        args.quality_pilot,
    )

# A plan ID (metaskill/evaluate/plans.py PLAN_ID).
_PLAN_ID = re.compile(r"plan-[0-9a-f]{6}")
# A trailing `--name LABEL` or `--note TEXT`; quoted, or up to the other option.
_PLAN_OPTION = re.compile(
    r"\s+--(name|note)\s+(\"[^\"]*\"|'[^']*'|(?:(?!\s+--(?:name|note)\s).)+?)\s*$", re.DOTALL)
_PLAN_USAGE = ("Usage: /metaskill evaluate plan <skill>, <skill> [--name <name>] "
                    "[--note \"<what the tasks should test>\"]")


def _settings_module():
    module = "metaskill.evaluate.settings"
    if __package__:
        module = f"{__package__}.{module}"
    return importlib.import_module(module)


def _settings(rest, ctx):
    """`/metaskill evaluate settings [show | set <setting> <value> | reset [<setting>]]`: evaluate's
    saved settings. With nothing after it, the menu, where Hermes can ask (ctx.ask_choice);
    elsewhere the settings and the usage."""
    settings = _settings_module()
    words = rest.split(None, 2)
    action = words[0].lower() if words else ""
    try:
        if not action:
            ask = getattr(ctx, "ask_choice", None)
            shown = settings.menu(ask) if callable(ask) else None
            return shown if shown is not None else f"{settings.show()}\n\n{settings.USAGE}"
        if action == "show" and len(words) == 1:
            return settings.show()
        if action == "set" and len(words) == 3:
            old, new = settings.set_value(words[1], words[2])
            name = settings.setting(words[1]).name  # as defined, whatever case was typed
            text = (f"{name}: {old} \u2192 {new}. Saved in {settings.settings_file()}"
                    if old != new else f"{name} is already {new}.")
            cost = settings.note_for(name)  # e.g. runs_per_task 1 skips Robustness
            return f"{text}\nNote: {cost}." if cost else text
        if action == "reset" and len(words) <= 2:
            name = settings.setting(words[1]).name if len(words) == 2 else None
            done = settings.reset(name)
            if name is None:
                return ("Every setting is back to its default." if done
                        else "Nothing was saved: every setting is already its default.")
            return (f"{name} is back to its default." if done
                    else f"{name} was not saved: it is already its default.")
    except settings.SettingsError as e:
        return f"metaskill evaluate settings: {e}"
    return settings.USAGE


def _plans_module():
    module = "metaskill.evaluate.plans"
    if __package__:
        module = f"{__package__}.{module}"
    return importlib.import_module(module)


_REVIEW_USAGE = ("Usage: /metaskill generalize review <skill> [--from <generalize output>] "
                 "[approve all | skip all | approve 1,3 skip 2]")
_REVIEW_FROM = re.compile(r"\s+--from\s+(\"[^\"]*\"|'[^']*'|\S+)")
_REVIEW_VERBS = ("approve", "skip")


def _review(rest, ctx, cwd, where):
    """`/metaskill generalize review <skill> [--from <dir>] [approve all | skip all | approve 1,3 skip 2]`:
    decide the findings generalize left for review, then generalize again with those
    decisions. Each item is shown by number, file, line and kind, never its value: the text
    may reach the agent. With no decisions typed, Hermes asks about each item when it can
    (ctx.ask_choice); otherwise the items are listed with how to decide them."""
    request = f" {rest}"
    source = None
    found = _REVIEW_FROM.search(request)
    if found:
        source = found[1].strip("\"'")
        request = request[:found.start()] + request[found.end():]
    words = request.split()
    first = next((i for i, w in enumerate(words) if w.lower() in _REVIEW_VERBS), len(words))
    skill, typed = " ".join(words[:first]).strip("\"'"), words[first:]
    if not skill or any(w.startswith("--") for w in words):
        return f"{_REVIEW_USAGE}\n{where}"
    paths, problems = _find_skills("generalize", skill, cwd)
    if problems or not paths:
        return "\n".join([*problems, SKILL_HELP, where])
    skill_path = paths[0]
    folder = _in_session(cwd, source) if source else _in_session(
        cwd, default_output_path("generalize", skill_path))
    try:
        with open(os.path.join(folder, "findings.json"), encoding="utf-8") as f:
            rows = json.load(f)["findings"]
        items = [r for r in rows if isinstance(r, dict) and r.get("status") == "review"]
        # Decisions this output already applied (a -reviewed output, or one generalized with
        # --decisions): kept, since generalize starts again from the original skill.
        earlier = {r["id"]: r["decision"] for r in rows
                   if isinstance(r, dict) and isinstance(r.get("id"), str)
                   and r.get("decision") in _REVIEW_VERBS}
    except (OSError, ValueError, KeyError, TypeError):
        return (f"No generalize output at {folder}. Run /metaskill generalize {skill} first, "
                f"or name its output with --from.")
    if not items:
        return f"Nothing in {_short(cwd, folder)} is left for review."
    listed = [f"  {n}. {_printable(str(r.get('file', '')))}:{r.get('line', '?')}  "
              f"{_printable(str(r.get('category', '')))} ({_printable(str(r.get('rule', '')))})"
              for n, r in enumerate(items, 1)]
    if typed:
        decided = _typed_decisions(typed, len(items))
        if isinstance(decided, str):
            return f"{decided}\n{_REVIEW_USAGE}"
    else:
        decided = _asked_decisions(items, listed, ctx)
        if decided is None:  # nothing can ask here: list them and how to decide
            return _review_list(items, skill, source, folder, cwd)
        if not decided:
            return "Nothing decided; nothing changed."
    new = {items[n - 1]["id"]: verb for n, verb in decided.items()}
    decisions = {**earlier, **new}
    output = _next_free(os.path.join(os.path.dirname(os.path.normpath(folder)),
                                     f"{_skill_name(skill_path)}-reviewed"))
    # Written beside the run, then kept in the new output: generalize never writes into an
    # output that exists, and each output keeps the decisions that made it.
    try:
        handle, decisions_path = tempfile.mkstemp(prefix="metaskill-decisions-", suffix=".json")
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(decisions, f, indent=2)
    except OSError as exc:
        return f"metaskill generalize review failed: could not write its decisions ({type(exc).__name__})"
    saved = os.path.join(output, "decisions.json")
    try:
        result = run("generalize", skill_path, output_path=output, ctx=ctx,
                     decisions_path=decisions_path)
        if result["status"] != "error" and os.path.isdir(output):
            os.replace(decisions_path, saved)
    except OSError:
        pass  # the output is made; only its record of the decisions is missing
    finally:
        if os.path.exists(decisions_path):
            os.remove(decisions_path)
    approved = sum(v == "approve" for v in new.values())
    undecided = len(items) - len(new)
    if result["status"] == "error":
        text = _summary(result, paths, cwd=cwd)
        if "decisions file" in str(result.get("error", "")):
            text += (f"\nThe skill may have changed since {_short(cwd, folder)} was made: "
                     f"run /metaskill generalize {skill} again, then review its output.")
        return text
    left = f"{undecided} left to decide" if undecided else "nothing left to decide"
    head = (f"✓ Reviewed {_skill_name(skill_path)}: {approved} approved, "
            f"{len(new) - approved} skipped, {left}")
    where = [_label("Saved to", _short(cwd, output) + "/", 11)]
    if os.path.isfile(saved):
        where.append(_label("Decisions", _short(cwd, saved), 11))
    notes = []
    if earlier:
        notes.append(f"Kept {_count(len(earlier), 'earlier decision')} from "
                     f"{_short(cwd, folder)}.")
    notes += [_warning_note(w, cwd) for w in result.get("warnings", [])
              if "findings left for review are unchanged" not in str(w)]
    after = (_next(f"/metaskill generalize review {skill} --from {_arg(cwd, output)}")
             if undecided else _next(f"/metaskill personalize {_arg(cwd, output)}"))
    return _reply(head, "\n".join(where), _notes(notes), after)


def _review_list(items, skill, source, folder, cwd):
    """The items left for review, without their values, and how to decide them."""
    width = max(len(_where_in(r)) for r in items)
    kinds = [_kind(r) for r in items]
    kind_width = max(len(k) for k in kinds)
    lines = []
    for n, (r, kind) in enumerate(zip(items, kinds), 1):
        # Generalize's own name for it (pipeline.py), never a guess from the category.
        placeholder = str(r.get("would_become", ""))
        becomes = (f"   → would become {placeholder}"
                   if re.fullmatch(r"\{\{config\.[a-z][a-z0-9_]{0,63}\}\}", placeholder) else "")
        lines.append(f"  {n}. {_where_in(r):<{width}}   {kind:<{kind_width}}{becomes}".rstrip())
    base = f"/metaskill generalize review {skill}" + (f" --from {_arg(cwd, source)}"
                                                       if source else "")
    examples = [f"{base} approve all"]
    if len(items) == 2:
        examples.append(f"{base} approve 1 skip 2")
    elif len(items) > 2:
        examples.append(f"{base} approve 1,3 skip 2")
    head = (f"{_count(len(items), 'item')} left for review in "
            f"{os.path.basename(os.path.normpath(folder))}")
    how = "\n".join(["approve replaces the value with the placeholder; skip keeps it as it is.",
                     "Look at those lines in the skill, then decide:",
                     *(f"  {e}" for e in examples)])
    return _reply(head, "\n".join(lines), how)


def _starter_config(template, cwd):
    """`/metaskill personalize <template>` without --config: write a config to fill in, with
    every field the template needs left empty, and say what each is and what to run next.
    Never overwrites a file, and never shows a value (they are all empty)."""
    folder = os.path.normpath(template)
    if os.path.basename(folder) == "generalized-skill":
        folder = os.path.dirname(folder)
    try:
        with open(os.path.join(folder, "config.example.json"), encoding="utf-8") as f:
            fields = json.load(f)
        if not isinstance(fields, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        return (f"{_shown_path(cwd, folder)} is not a generalize output (it has no "
                "config.example.json). Run /metaskill generalize <skill> first, then personalize "
                "its output.")
    try:
        with open(os.path.join(folder, "config.schema.json"), encoding="utf-8") as f:
            described = json.load(f).get("properties", {})
    except (OSError, ValueError, AttributeError):
        described = {}
    name = re.sub(r"-(template|reviewed(-\d+)?)$", "", os.path.basename(folder)) or "skill"
    target = os.path.join(cwd or os.getcwd(), f"{name}-config.json")
    shown, run_next = _shown_path(cwd, target), (
        f"/metaskill personalize {_arg(cwd, folder)} --config {_arg(cwd, target)}")
    if os.path.lexists(target):
        try:
            with open(target, encoding="utf-8") as f:
                have = json.load(f)
            missing = [key for key in fields if key not in have]
        except (OSError, ValueError, TypeError):
            missing = []
        if missing:  # e.g. more items were approved since it was written
            return _reply(
                f"{shown} already exists, but this template also needs: "
                f"{', '.join(_printable(str(k)) for k in missing)}",
                f"Add each with your value (or delete {shown} to get a new one), then:\n"
                f"  {run_next}")
        return _reply(f"{shown} already exists.", f"Fill it in, then:\n  {run_next}")
    if not fields:
        return f"{_shown_path(cwd, folder)} has no placeholders: there is nothing to personalize."
    try:
        # Only the user can read it: it will hold their values, secrets among them.
        handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump({key: "" for key in fields}, f, indent=2)
            f.write("\n")
    except OSError as exc:
        return f"metaskill personalize: could not write {shown} ({type(exc).__name__})"
    width = max(len(_printable(str(key))) for key in fields)
    lines = []
    for key in fields:
        info = described.get(key) if isinstance(described, dict) else None
        info = info if isinstance(info, dict) else {}
        if info.get("sensitive"):
            what = "a secret (kept out of every report)"
        else:
            what = _printable(str(info.get("description", ""))).rstrip(".")
            what = what[:1].lower() + what[1:]
        lines.append(f"  {_printable(str(key)):<{width}}   {what}".rstrip())
    return _reply(f"✓ Wrote {shown}: {_count(len(fields), 'field')} to fill in",
                  "\n".join(lines),
                  f"Put each value between its quotes, then:\n  {run_next}")


def _typed_decisions(words, count):
    """{item number: verb} from words like "approve all" or "approve 1,3 skip 2", applied in
    order, so "approve all skip 2" approves all but item 2; or why they cannot be read."""
    decided, verb = {}, None
    for word in words:
        low = word.lower()
        if low in _REVIEW_VERBS:
            verb = low
            continue
        if verb is None:
            return f"Say approve or skip before {word!r}."
        if low == "all":
            decided.update({n: verb for n in range(1, count + 1)})
            continue
        for part in filter(None, low.split(",")):
            if not part.isdigit() or not 1 <= int(part) <= count:
                return f"{part!r} is not an item number (1 to {count})."
            decided[int(part)] = verb
    if not decided:
        return "Name the items: all, or numbers such as 1,3."
    return decided


def _asked_decisions(items, listed, ctx):
    """{item number: verb} asked one by one through Hermes, or None if nothing can ask."""
    ask = getattr(ctx, "ask_choice", None)
    if not callable(ask):
        return None
    choices = [{"value": "approve", "label": "Approve: replace it with a placeholder"},
               {"value": "skip", "label": "Skip: keep it as written"},
               {"value": "rest", "label": "Approve this and all the rest"},
               {"value": "stop", "label": "Stop here"}]
    decided = {}
    for n, line in enumerate(listed, 1):
        picked = ask(f"Item {n} of {len(items)}:{line.split('.', 1)[1]}. Look at that line "
                     "in the skill. Replace the value with a placeholder?", choices)
        if picked is None and n == 1:
            return None
        if picked in (None, "stop"):
            break
        if picked == "rest":
            decided.update({m: "approve" for m in range(n, len(items) + 1)})
            break
        decided[n] = picked
    return decided


def _next_free(path):
    """path, or path-2, path-3...: generalize never writes into an output that exists."""
    candidate, n = path, 2
    while os.path.exists(candidate):
        candidate, n = f"{path}-{n}", n + 1
    return candidate


def _shown_path(cwd, path):
    """A path as the user would type it: relative to their session folder when inside it,
    with / on every system (Windows reads it too)."""
    try:
        relative = os.path.relpath(path, cwd) if cwd else path
    except ValueError:  # another drive on Windows
        relative = path
    return PurePath(path if relative.startswith("..") else relative).as_posix()


def _arg(cwd, path):
    """_shown_path, quoted when it has a space, so a printed command pastes back whole."""
    shown = _shown_path(cwd, path)
    return f'"{shown}"' if any(c.isspace() for c in shown) else shown


def _draft_plan(request, ctx, cwd, where):
    """`/metaskill evaluate plan <skills> [--name <name>] [--note <text>]`: draft a plan and
    show it."""
    options = {}
    while (option := _PLAN_OPTION.search(request)) is not None:
        if option[1] in options:
            return f"{_PLAN_USAGE}\n{where}"
        options[option[1]] = option[2].strip().strip("\"'")
        request = request[:option.start()]
    skills = request.strip().strip("\"'")
    if not skills or re.search(r"(?:^|\s)--", skills):  # an option left over
        return f"{_PLAN_USAGE}\n{where}"
    paths, problems = _find_skills("rank", skills, cwd)
    if problems or not paths:
        return "\n".join([*problems, SKILL_HELP, where])
    plans = _plans_module()
    try:
        plan = plans.configure(paths, ctx=ctx, label=options.get("name", ""),
                               note=options.get("note", ""))
        shown = plans.summary(plan)
    except plans.PlanError as e:
        return f"metaskill evaluate plan failed: {e}"
    tasks = plans.task_count(plan)
    head = (f"✓ Drafted plan {_plan_label(plan)}: {_count(tasks, 'task')} for "
            f"{_count(len(paths), 'skill')}, not approved yet\n"
            "  A model wrote these tasks. Check each one before you approve it.")
    return _reply(head, _tidy(shown, cwd), _next(f"/metaskill evaluate approve {_called(plan)}"))


def _plan_label(plan):
    """`actions (plan-41c90f)` for a named plan, else its ID."""
    called = _called(plan)
    return f"{called} ({plan.id})" if called != plan.id else plan.id


def _run_next(plan, operation):
    called = _called(plan)
    return _next(f"/metaskill {operation} {called} --preview   see what it would run",
                 f"/metaskill {operation} {called}")


def _called(plan):
    """What to type for a plan: its name if it has one that commands accept, else its ID."""
    plans = _plans_module()
    name = plan.data.get("label", "")
    usable = (isinstance(name, str) and plans.PLAN_NAME.fullmatch(name)
              and name.casefold() not in plans.RESERVED_NAMES)
    return name if usable else plan.id


def _approve(request):
    plans = _plans_module()
    reference = request.strip()
    try:
        plan_id = plans.resolve(reference)
        if plan_id is None:
            return (f"metaskill evaluate approve failed: there is no plan {reference}; "
                    "/metaskill evaluate plans lists them")
        plan = plans.approve(plan_id)
    except plans.PlanError as e:
        return f"metaskill evaluate approve failed: {e}"
    operation = "evaluate rank" if len(plan.data["skills"]) > 1 else "evaluate"
    return _reply(f"✓ Approved plan {_plan_label(plan)}", _run_next(plan, operation))


def _view_plan(request):
    """`/metaskill evaluate view <plan>`: the plan as plan showed it (its tasks, prompts and
    checks), whether it can run, and the command to type next."""
    plans = _plans_module()
    reference = request.strip()
    if not reference or len(reference.split()) != 1:
        return "Usage: /metaskill evaluate view <plan> (/metaskill evaluate plans lists them)"
    try:
        plan_id = plans.resolve(reference)
        if plan_id is None:
            return f"There is no plan {reference}; /metaskill evaluate plans lists them."
        plan = plans.load(plan_id)
        shown = plans.summary(plan)
    except plans.PlanError as e:
        return f"metaskill evaluate view failed: {e}"
    operation = "evaluate rank" if len(plan.data["skills"]) > 1 else "evaluate"
    checked = "rank" if len(plan.data["skills"]) > 1 else "evaluate"  # as plans.ready names it
    called = _called(plan)
    label = _plan_label(plan)
    if plan.status != plans.APPROVED:
        return _reply(f"Plan {label}: a draft, not approved yet. Check every task and command.",
                      shown, _next(f"/metaskill evaluate approve {called}"))
    try:
        _, warnings = plans.ready(plan.id, checked)
    except plans.PlanError as e:  # edited since approval, or a skill is gone
        return _reply(f"✗ Plan {label}: approved, but it cannot run now: {e}", shown)
    return _reply(f"Plan {label}: approved, ready to run", shown, _notes(warnings),
                  _run_next(plan, operation))


def _list_plans():
    plans = _plans_module()
    found = plans.all_plans()
    folder = _label("Folder", _short(None, str(plans.plans_root())))
    if not found:
        return _reply("No evaluation plans yet.", folder,
                      _next("/metaskill evaluate plan <skill>, <skill>"))
    rows = []
    for plan in found:
        name = plan.data.get("label") if isinstance(plan.data.get("label"), str) else ""
        rows.append([_printable(name) or "-", plan.id, plan.status,
                     _when(plan.data.get("created", "")),
                     ", ".join(_printable(str(s["name"])) for s in plan.data["skills"])])
    return _reply(_count(len(found), "evaluation plan"),
                  _grid(["Name", "ID", "State", "Created", "Skills"], rows), folder,
                  _next("/metaskill evaluate view <name or ID>"))


def _when(created):
    """`Dec 3, 04:50` in local time, from an ISO time; as it is when it is not one."""
    try:
        moment = datetime.fromisoformat(str(created)).astimezone()
    except ValueError:
        return _printable(str(created))
    return f"{moment:%b} {moment.day}, {moment:%H:%M}"


def _plan_request(rest, cwd):
    """(reference, plan ID, what follows) when evaluate or rank is given a plan, by ID or by
    name, else None. A list of skills, or a word no plan is named, is not a plan."""
    words = rest.split(None, 1)
    if not words or (len(words) > 1 and not words[1].startswith("--")
                     and not _PLAN_ID.fullmatch(words[0])):
        return None
    reference, extra = words[0], words[1] if len(words) > 1 else ""
    plans = _plans_module()
    plan_id = plans.resolve(reference)
    return None if plan_id is None else (reference, plan_id, extra)


def _run_plan(operation, reference, plan_id, extra, ctx, cwd, preview=False):
    """`/metaskill evaluate|rank <plan>`: run an approved plan."""
    if os.path.exists(_in_session(cwd, reference)) or any(
            reference.casefold() in names for _, _, names in _installed_skills()):
        hint = "" if reference == plan_id else f" For the plan, use its ID: {plan_id}."
        return (f"{reference} is both a skill and a plan, so nothing was run.{hint} For the "
                f"skill, give a path such as ./{reference}.")
    override, user_config = _plan_options(extra)
    if override is None:
        return (f"A plan brings its own tasks and settings: /metaskill {_typed(operation)} {reference} "
                "takes nothing else, but --override to run it with your settings "
                "(/metaskill evaluate settings), with --config <file> if you like, and --preview to "
                "see what it would run.")
    plans = _plans_module()
    try:
        plan, warnings = plans.ready(plan_id, operation)
    except plans.PlanError as e:
        return f"metaskill {_typed(operation)} failed: {e}"
    paths = plan.skill_paths
    # Its own config.json by default, so an approved plan runs as it was approved.
    result = run(operation, paths if operation == "rank" else paths[0],
                 config_path=user_config if override else str(plan.folder / "config.json"),
                 ctx=ctx, tasks_path=str(plan.folder / "tasks.json"), plan_id=plan.id,
                 settings_mode="override" if override else "plan", preview=preview)
    result["warnings"] = [*warnings, *result.get("warnings", [])]
    typed = f"{_typed(operation)} {reference} {extra}".strip()
    called = _called(plan)
    if override:
        called += ", with your settings instead of the plan's (--override)"
    return _summary(result, paths, cwd=cwd, typed=typed, plan=called)


_PLAN_CONFIG = re.compile(r"--config\s+(\"[^\"]*\"|'[^']*'|\S+)")


def _plan_options(extra):
    """(override, config file) from what follows a plan: nothing, `--override`, or
    `--override --config FILE` in either order. (None, None) for anything else."""
    rest = extra.strip()
    if not rest:
        return False, None
    config = None
    if (found := _PLAN_CONFIG.search(rest)) is not None:
        config = found[1].strip("\"'")
        rest = (rest[:found.start()] + rest[found.end():]).strip()
    if rest != "--override":
        return None, None
    return True, config


_CELL = re.compile(r"(?<!\\)\|")  # a column border, not an escaped | in a name
_ESCAPED = re.compile(r"\\([\\`\[\]<>|])")  # what rank.py escapes for Markdown


def _printable(text):
    """text without control characters other than line breaks, so that nothing read from
    disk or from a skill can send the terminal an escape sequence."""
    return "".join(c if c == "\n" or unicodedata.category(c) != "Cc" else " " for c in text)


def _plain(text):
    """A Markdown table and the lines after it as plain text: columns lined up and the
    Markdown escapes removed, since Hermes prints a command's output as it is."""
    text = _printable(text)
    out, rows = [], []

    def flush():
        if not rows:
            return
        width = max(len(row) for row in rows)
        rows[:] = [row + [""] * (width - len(row)) for row in rows]
        sizes = [max(len(row[i]) for row in rows) for i in range(width)]

        def line(cells):
            return "  ".join(cell.ljust(size) for cell, size in zip(cells, sizes)).rstrip()

        out.extend([line(rows[0]), "  ".join("-" * size for size in sizes),
                    *(line(row) for row in rows[1:])])
        rows.clear()

    for row in text.split("\n"):
        if row.startswith("|"):
            cells = [_ESCAPED.sub(r"\1", cell.strip()) for cell in _CELL.split(row.strip())[1:-1]]
            if not (cells and all(cell and set(cell) <= {"-", ":"} for cell in cells)):
                rows.append(cells)  # the separator row is left out
        else:
            flush()
            out.append(_ESCAPED.sub(r"\1", row))
    flush()
    return "\n".join(out)


def _by_folder(paths):
    """{folder: [names in it]}, in order."""
    by_folder = {}
    for path in paths:
        folder, name = os.path.split(path)
        by_folder.setdefault(folder, []).append(name)
    return by_folder


def _scanned(paths):
    """Which skills ran and where, so the user sees where a name or relative path led:
    a line per folder, or one line when they come from more than three folders."""
    by_folder = _by_folder([os.path.abspath(path) for path in paths])
    if len(by_folder) <= 3:
        return "\n".join(f"Scanned {', '.join(names)} in {folder}"
                         for folder, names in by_folder.items())
    try:
        return f"Scanned {len(paths)} skills in {os.path.commonpath(list(by_folder))}"
    except ValueError:  # on different drives
        return f"Scanned {len(paths)} skills"


def _saved(artifacts):
    """One line per folder written to, rather than one per file."""
    return [f"Saved {', '.join(names)} to {folder or '.'}"
            for folder, names in _by_folder(artifacts).items()]


# --- Replies: what the user reads ------------------------------------------------------
#
# Each reply starts with a headline saying what happened (✓ done, ⚠ done but with problems
# the notes name, ✗ failed, no mark for a list or a preview), then the results, then where they were saved, then notes, then the
# exact command to type next. Paths are relative to the session folder, or start with ~.
# The agent gets the tool's JSON instead, so nothing here is written for it.

_SHORT_HEADINGS = {"Config Cleanliness": "Config"}
_SECRET_FILES = "files holding a sensitive value were made readable by you only: "


def _short(cwd, path):
    """A path to print: relative to the session folder when inside it, else from ~."""
    shown = _shown_path(cwd, path)
    home = PurePath(os.path.expanduser("~")).as_posix()
    if shown == home or shown.startswith(home + "/"):
        return "~" + shown[len(home):]
    return shown


def _tidy(text, cwd, home=None):
    """text with the session folder and the home folder taken out of the paths in it,
    written with / or \\ (Windows messages use either). A folder that is a drive's or the
    system's root is left alone: taking out `/` would take every slash out of the text."""
    text = _printable(str(text))
    for folder, replacement in ((cwd, ""), (home or os.path.expanduser("~"), "~")):
        base = str(folder or "").rstrip("/\\")
        if not base or re.fullmatch(r"[A-Za-z]:", base):
            continue
        for written in {base.replace("\\", "/"), base.replace("/", "\\")}:
            for sep in ("/", "\\"):
                text = text.replace(written + sep, replacement + sep if replacement else "")
    return text


def _count(number, word):
    return f"{number} {word}" + ("" if number == 1 else "s")


def _grid(head, rows):
    """A plain-text table: columns lined up, with a rule of dashes under the heading."""
    widths = [max(len(str(row[i])) for row in [head, *rows]) for i in range(len(head))]
    lines = []
    for row in [head, ["-" * w for w in widths], *rows]:
        lines.append("  ".join(str(c).ljust(w) for c, w in zip(row, widths)).rstrip())
    return "\n".join(lines)


def _label(label, text, width=10):
    """`Label     text`, with further lines of the text lined up under its first."""
    first, *rest = str(text).split("\n")
    return "\n".join([f"{label:<{width}}{first}".rstrip(), *(" " * width + r for r in rest)])


def _wrapped(label, text, width=16, total=100):
    return _label(label, "\n".join(textwrap.wrap(text, total - width)) or "", width)


def _section(title, items, bullet="  "):
    items = [i for i in dict.fromkeys(items) if i]
    return "\n".join([title, *(f"{bullet}{i}" for i in items)]) if items else ""


def _notes(items):
    return _section("Notes", items, "  • ")


def _next(*commands):
    return _section("Next", commands)


def _reply(headline, *sections):
    """The headline, then each section that has text, a blank line between them."""
    return "\n\n".join([headline, *(s for s in sections if s)])


def _took(result):
    seconds = result.get("elapsed_seconds")
    return f"Took {_duration(seconds)}" if isinstance(seconds, (int, float)) else ""


def _missing_lines(result):
    lines = []
    for missing in result.get("dependencies", []):
        how = missing["install_command"] or missing["install_url"] or missing.get("reason")
        # Installed but not usable (Docker not started): installing it again would not help.
        label = "Not running or not reachable" if missing.get("installed") else "Not installed"
        lines.append(f"  {label}: {missing['package']}" + (f" ({how})" if how else ""))
    return lines


def _warning_note(warning, cwd):
    warning = str(warning)
    if warning.startswith(_SECRET_FILES):
        files = warning[len(_SECRET_FILES):]
        one = "," not in files
        return _tidy(f"{files} {'holds' if one else 'hold'} a secret, so only you can read "
                     f"{'it' if one else 'them'}.", cwd)
    return _tidy(warning, cwd)


def _summary(result, paths=(), cwd=None, typed=None, skill=None, plan=None):
    """A response as text for the user. Like the response, it holds no detected values.
    paths are the skills that ran; typed is the command as typed, without /metaskill and
    --preview; skill is the skill as typed; plan is the plan's name or ID."""
    if result["status"] == "error":
        return _failed_reply(result, cwd)
    if result.get("preview"):
        return _preview_reply(result, cwd, typed)
    if isinstance(result.get("ranking"), dict) and result["ranking"].get("rows"):
        return _evaluate_reply(result, cwd, plan, skill)
    if result.get("operation") == "generalize":
        return _generalize_reply(result, paths, cwd, skill)
    if result.get("operation") == "personalize":
        return _personalize_reply(result, paths, cwd)
    head = (_plain(result["table"]) if result.get("table")
            else result.get("message") or f"metaskill {_typed(result['operation'])} finished.")
    head = "\n".join([f"✓ {head}" if "\n" not in head else head, *_missing_lines(result)])
    saved = "\n".join([*(_tidy(line, cwd) for line in _saved(result.get("artifacts", []))),
                       _took(result)]).strip()
    return _reply(head, saved,
                  _notes([*(_warning_note(w, cwd) for w in result.get("warnings", [])),
                          *result.get("hints", [])]))


def _failed_reply(result, cwd):
    error = _tidy(result.get("error", ""), cwd)
    warnings = [_warning_note(w, cwd) for w in result.get("warnings", [])]
    if error == "no skill could be evaluated":
        found = [re.match(r"(.+) could not be evaluated: (\S+)$", w) for w in warnings]
        if found and all(found):
            head = "\n".join([*(f"✗ Could not evaluate {m[1].rstrip('/').rpartition('/')[2]} "
                                f"({m[2]})" for m in found), *_missing_lines(result)])
            return _reply(head, _took(result))
    head = "\n".join([f"✗ metaskill {_typed(result.get('operation', ''))} failed: {error}",
                      *_missing_lines(result)])
    return _reply(head, _notes(warnings), _took(result))


def _preview_reply(result, cwd, typed):
    head = f"Preview of {typed}: nothing was run" if typed else "Preview: nothing was run"
    return _reply(head, "\n".join(_tidy(line, cwd) for line in result["preview"]),
                  _notes([_warning_note(w, cwd) for w in result.get("warnings", [])]),
                  _next(f"/metaskill {typed}") if typed else "")


def _score(value):
    return "-" if value is None else f"{value:.2f}"


def _evaluate_reply(result, cwd, plan, skill=None):
    data = result["ranking"]
    rows, tasks_ran = data["rows"], data.get("tasks_ran")
    columns = [h for h in rows[0]["scores"] if any(r["scores"][h] is not None for r in rows)]
    headings = [_SHORT_HEADINGS.get(h, h) for h in columns]
    names = ", ".join(r["name"] for r in rows)
    of_plan = f" (plan {plan})" if plan else ""
    single = len(rows) == 1
    # The skills as typed (a path, say) where the reply says what to run: a name may not find
    # a skill that was given by its path.
    typed = skill if skill and not plan else names
    if single and " " in typed and "," not in typed and not typed.startswith('"'):
        typed = f'"{typed}"'  # a path with a space, pasted back whole
    first = rows[0]
    if single:
        what = f"Evaluated {first['name']}{of_plan}"
        if first["overall"] is not None:
            head = f"✓ {what}: {first['overall']:.2f} overall"
        elif not tasks_ran:
            head = f"✓ {what} without tasks: no overall score without tasks"
        else:
            head = f"✓ {what}: no overall score, as a dimension has none"
        table = _grid(headings, [[_score(first["scores"][h]) for h in columns]]) if columns else ""
    else:
        ranked = any(r["rank"] is not None for r in rows)
        what = f"Ranked {len(rows)} skills{of_plan}" if ranked else (
            f"Scored {len(rows)} skills{of_plan}" + ("" if tasks_ran else " without tasks"))
        head = f"✓ {what}" + ("" if ranked or tasks_ran else ": no ranking without tasks")
        if ranked:
            table = _grid(["Rank", "Skill", "Overall", *headings],
                          [["-" if r["rank"] is None else r["rank"], r["name"],
                            _score(r["overall"]), *(_score(r["scores"][h]) for h in columns)]
                           for r in rows])
        else:
            table = _grid(["Skill", *headings],
                          [[r["name"], *(_score(r["scores"][h]) for h in columns)] for r in rows])
    if not columns:
        table = "No dimension has a score: the notes say why."
    if data.get("every_run_failed"):
        head = (f"✗ {what}, but no task run passed, with "
                f"{'the skill' if single else 'any skill'} or without one")
    head = "\n".join([head, *_missing_lines(result)])
    after = ""
    if single and tasks_ran and first["lift"] is not None:
        after = _label("Lift", f"passes {first['passed']} of {first['runs']} task runs; with "
                               f"no skill, {first['baseline_passed']} of "
                               f"{first['baseline_runs']} ({first['lift']:+.2f})")
    elif single and not tasks_ran:
        after = _label("Not scored", "Quality, Robustness and Efficiency need tasks.\n"
                                     f"Draft some with /metaskill evaluate plan {typed}", 12)
    elif not single and data.get("recommendation"):
        recommendation = _printable(data["recommendation"])
        drafted = f"/metaskill evaluate plan {names}"
        if recommendation.endswith(drafted):  # the skills as typed, so a path is found
            recommendation = recommendation[:-len(drafted)] + f"/metaskill evaluate plan {typed}"
        after = _wrapped("Recommendation", recommendation)
    report = next((a for a in result.get("artifacts", []) if str(a).endswith(".md")), None)
    saved = "\n".join(filter(None, [report and _label("Report", _short(cwd, report)),
                                    _took(result)]))
    notes = [*data.get("notes", []),
             *(n if single else f"{r['name']}: {n}" for r in rows for n in r.get("notes", [])),
             *(_warning_note(w, cwd) for w in result.get("warnings", [])),
             *result.get("hints", [])]
    if not tasks_ran:  # the headline says tasks are missing; keep any other reason
        notes = [kept for n in notes if (kept := _without_task_reasons(n))]
    return _reply(head, table, after, saved, _notes([_tidy(n, cwd) for n in notes]))


_TASK_DIMENSIONS = frozenset({"quality", "robustness", "efficiency"})
_UNRANKED = re.compile(r"(?P<lead>(?:.*: )?(?:Not ranked|No skill is ranked): no score for )"
                       r"(?P<why>.*?)\.?$", re.DOTALL)


def _without_task_reasons(note):
    """A `Not ranked: no score for ...` note without the dimensions that need tasks, which
    the headline already covers; None if nothing else is in it. Other notes as they are.
    Its groups, `quality, robustness (skipped: ...)`, are split at `; ` outside brackets,
    since a reason may hold one."""
    match = _UNRANKED.fullmatch(note)
    if match is None:
        return note
    groups, depth, start, why = [], 0, 0, match["why"]
    for i, ch in enumerate(why):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth == 0 and why.startswith("; ", i):
            groups.append(why[start:i])
            start = i + 2
    groups.append(why[start:])
    kept = [g for g in groups
            if not set(map(str.strip, g.split(" (", 1)[0].split(","))) <= _TASK_DIMENSIONS]
    return f"{match['lead']}{'; '.join(kept)}." if kept else None


def _kind(row):
    """What a finding is, in words: `an internal host` for the rule internal_host."""
    words = _printable(str(row.get("rule") or row.get("category") or "value")).replace("_", " ")
    return f"{'an' if words[:1].lower() in 'aeiou' else 'a'} {words}"


def _where_in(row):
    return f"{_printable(str(row.get('file', '')))}:{row.get('line', '?')}"


def _skill_arg(cwd, skill, paths):
    return skill if skill else (_arg(cwd, paths[0]) if paths else "<skill>")


def _generalize_reply(result, paths, cwd, skill):
    name = os.path.basename(os.path.normpath(paths[0])) if paths else "the skill"
    left = [r for r in result.get("unresolved", []) if isinstance(r, dict)]
    replaced = result.get("counts", {}).get("replacements", 0)
    other = [w for w in result.get("warnings", [])
             if "findings left for review are unchanged" not in str(w)]
    status = f"{len(left)} left for review" if left else "nothing left for review"
    mark = "⚠" if result.get("status") == "partial" and other else "✓"
    head = f"{mark} Generalized {name}: {_count(replaced, 'value')} replaced, {status}"
    review = ""
    if left:
        width = max(len(_where_in(r)) for r in left)
        review = "\n".join(["Left for review (still unchanged in the template)",
                            *(f"  {n}. {_where_in(r):<{width}}   {_kind(r)}"
                              for n, r in enumerate(left, 1))])
    output = os.path.dirname(str(result["artifacts"][0])) if result.get("artifacts") else None
    saved = _label("Saved to", _short(cwd, output) + "/") if output else ""
    after = ""
    if output and left:
        default = os.path.join(cwd or os.getcwd(), default_output_path("generalize", paths[0]))
        same = os.path.normpath(default) == os.path.normpath(output)
        after = _next(f"/metaskill generalize review {_skill_arg(cwd, skill, paths)}"
                      + ("" if same else f" --from {_arg(cwd, output)}"))
    elif output:
        after = _next(f"/metaskill personalize {_arg(cwd, output)}")
    # result["note"] (an add-on to suggest) is written for the agent, which decides when to
    # mention it, so it is not shown here.
    notes = [_warning_note(w, cwd) for w in other]
    return _reply(head, review, saved, _notes(notes), after)


def _personalize_reply(result, paths, cwd):
    template = os.path.basename(os.path.normpath(paths[0])) if paths else "skill"
    if template == "generalized-skill" and paths:
        template = os.path.basename(os.path.dirname(os.path.normpath(paths[0])))
    name = re.sub(r"-(template|reviewed(-\d+)?)$", "", template) or "the skill"
    filled = result.get("counts", {}).get("placeholders_resolved", 0)
    head = f"✓ Personalized {name}: {_count(filled, 'field')} filled in"
    unfilled = _section("Not filled in (left as placeholders)",
                        [_printable(str(u)) for u in result.get("unresolved", [])])
    skill_dir = next((a for a in result.get("artifacts", [])
                      if os.path.basename(str(a)) == "personalized-skill"), None)
    saved = _label("Saved to", _short(cwd, skill_dir) + "/") if skill_dir else ""
    return _reply(head, unfilled, saved,
                  _notes([_warning_note(w, cwd) for w in result.get("warnings", [])]))



def _one_word(word, where):
    """What to say to a single word that is no operation: for a plan, how to use it, else
    the usage. The agent cannot run a plan and would only ask what the word means."""
    plans = _plans_module()
    try:
        plan_id = plans.resolve(word.strip("\"'"))
        if plan_id is not None:
            plan = plans.load(plan_id)
            if plan.status != plans.APPROVED:
                return (f"{_called(plan)} is a plan that is not approved yet. Check its files "
                        f"in {plan.folder}, then run: /metaskill evaluate approve {_called(plan)}")
            operation = "evaluate rank" if len(plan.data["skills"]) > 1 else "evaluate"
            return f"{_called(plan)} is a plan. Run it with: /metaskill {operation} {_called(plan)}"
    except plans.PlanError as e:
        return f"metaskill: {e}"
    return f"metaskill: unknown command {word}\n{USAGE}\n{where}"


def _duration(seconds):
    """A run's time as people read it: 42.3s, 3m 07s, 1h 02m 05s."""
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, secs = divmod(int(round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m {secs:02d}s" if hours else f"{minutes}m {secs:02d}s"


def _stop_evaluations():
    """/metaskill evaluate stop: Ctrl-C does not reach an evaluation, which Hermes runs in its gateway
    (metaskill/evaluate/cancel.py). This stops the ones this Hermes profile is running."""
    module = "metaskill.evaluate.cancel"
    if __package__:
        module = f"{__package__}.{module}"
    stopped = importlib.import_module(module).stop_all()
    if not stopped:
        return "Nothing to stop: no evaluation is running."
    return (f"✓ Stopping {_count(stopped, 'evaluation')}: no new runs start, and the ones under "
            "way end now.\n  Each ends without a report.")


def make_command_handler(ctx):
    """Build the /metaskill handler.

    An operation runs here and prints its result, or says how to name the skill.
    `skills` lists the skills it can find. Any other single word is answered here.
    Anything else goes to the agent as a user message. Hermes only allows that for a
    plugin with allow_gateway_injection, and a classic CLI session does not show the
    agent's reply. Every path returns text: Hermes prints nothing for a handler that
    returns None.
    """

    def handle_command(raw_args):
        # Hermes prints this as ANSI text. Folder names and paths come from disk, and on
        # Linux or macOS a folder name can hold an escape sequence.
        return _printable(respond(raw_args))

    def respond(raw_args):
        request = (raw_args or "").strip()
        try:
            cwd = _session_cwd(ctx)
            where = _where(cwd or os.getcwd())
            if not request:
                return f"{USAGE}\n{where}"
            command, _, rest = request.partition(" ")
            if command.casefold() in _MOVED:
                return _unknown_moved(command.casefold())
            if command.casefold() in _COMMANDS and command != command.casefold():
                command = command.casefold()  # Evaluate, as a phone keyboard may type it
                request = f"{command} {rest}".strip()
            words = rest.split()
            if (command == "evaluate" and len(words) > 1 and words[0].casefold() == "--preview"
                    and words[1].casefold() == "rank"):  # --preview may come before rank too
                rest = " ".join([*words[1:], "--preview"])
                request = f"{command} {rest}"
            sub, _, after = rest.strip().partition(" ")
            sub = sub.casefold() if command in ("generalize", "evaluate") else sub
            if command == "generalize" and sub == "review":
                return _review(after, ctx, cwd, where)
            if command == "evaluate" and sub == "settings":
                return _settings(after, ctx)
            if command == "evaluate" and sub == "stop":
                if after.strip():
                    return "Usage: /metaskill evaluate stop (stops this profile's running evaluations)"
                return _stop_evaluations()
            if command == "evaluate" and sub == "plan":
                return _draft_plan(f" {after}", ctx, cwd, where)
            if command == "evaluate" and sub == "approve":
                if not after.strip():
                    return ("Usage: /metaskill evaluate approve <plan> "
                            "(/metaskill evaluate plans lists them)")
                return _approve(after)
            if command == "evaluate" and sub == "plans":
                if after.strip():
                    return "Usage: /metaskill evaluate plans"
                return _list_plans()
            if command == "evaluate" and sub == "view-plan":
                return _unknown_moved("evaluate view-plan")
            if command == "evaluate" and sub == "view":
                return _view_plan(after)
            if command == "evaluate" and sub == "rank":  # rank is evaluate's, as typed
                command, rest = "rank", after
                request = f"rank {after}".strip()
            if command == "skills":
                return _list_skills(rest, cwd or os.getcwd())
            if command == "quality-pilot":
                if rest.strip():
                    return "Usage: /metaskill quality-pilot (bundled synthetic task only)"
                module = "metaskill.evaluate.golden.hermes_pilot"
                if __package__:
                    module = f"{__package__}.{module}"
                pilot = importlib.import_module(module)
                result = {"status": "ok", **pilot.run_quality_pilot(ctx),
                          "operation": "quality-pilot"}
                return "Text-only Quality pilot (no agent tools).\n" + _summary(result)
            # Taken out first, wherever it is, so that it never hides a skill or a plan.
            preview, preview_meant = False, False
            if command in EVALUATION:
                preview_meant = _PREVIEW_MEANT.search(rest) is not None
                rest, preview = _take_preview(f" {rest}")
                rest = rest.strip()
                request = f"{command} {rest}".strip()
                if preview_meant and not preview:  # e.g. --preview=yes: run nothing
                    return _PREVIEW_USAGE
                try:
                    planned = _plan_request(rest, cwd)
                except _plans_module().PlanError as e:
                    return f"metaskill {_typed(command)} failed: {e}"
                if planned:
                    return _run_plan(command, *planned, ctx, cwd, preview)
            if request in _ENTRY_POINTS:
                return f"metaskill {_typed(request)}: which skill?\n{SKILL_HELP}\n{where}"
            quality_pilot = False
            if command == "evaluate":
                try:
                    parsed, quality_pilot = _parse_evaluate_command(request)
                except ValueError as exc:
                    return str(exc)
            else:
                parsed = _parse_command(request)
            if parsed:
                operation, skills, config_path, tasks_path, *rest = parsed
                decisions_path = rest[0] if rest else None
                output_path = rest[1] if len(rest) > 1 else None
                paths, problems = _find_skills(operation, skills, cwd)
                if problems or not paths:
                    return "\n".join([*problems, SKILL_HELP, where])
                target = paths if operation == "rank" else paths[0]
                if operation == "personalize" and not config_path:
                    return _starter_config(target, cwd)
                if quality_pilot:
                    if config_path or tasks_path:
                        return "The Quality pilot uses fixed settings; omit --config and --tasks."
                    if preview:
                        return "The Quality pilot has no preview; omit --preview."
                    module = "metaskill.evaluate.golden.hermes_pilot"
                    if __package__:
                        module = f"{__package__}.{module}"
                    pilot = importlib.import_module(module)
                    result = {"status": "ok", **pilot.run_quality_pilot(ctx, target),
                              "operation": "evaluate"}
                    return "Text-only Quality pilot (no agent tools).\n" + _summary(result, paths)
                result = run(operation, target, config_path=config_path, output_path=output_path,
                             ctx=ctx, tasks_path=tasks_path, preview=preview,
                             decisions_path=decisions_path)
                typed = f"{_typed(operation)} {request.partition(' ')[2]}".strip()
                return _summary(result, paths, cwd=cwd, typed=typed, skill=skills)
            # A preview is free; the agent, asked instead, could start paid task runs.
            if preview_meant:
                return _PREVIEW_USAGE
            # An option it does not take, or one given twice: the agent, asked instead, would
            # guess, and could start paid task runs.
            if command in _ENTRY_POINTS:
                return _command_usage(command)
            if len(request.split()) == 1:
                return _one_word(request, where)
            if not ctx.inject_message(f"Use the metaskill tool to: {request}"):
                return ("metaskill: could not send the request to the agent. Set "
                        "plugins.entries.metaskill.allow_gateway_injection: true in "
                        f"config.yaml to allow that, or use a command.\n{USAGE}")
            return ("metaskill: sent to the agent. A classic CLI session (hermes chat) does "
                    "not show its reply.")
        except Exception as exc:  # report the type only: messages may echo file contents
            return f"metaskill failed: {type(exc).__name__}"

    return handle_command
