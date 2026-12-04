"""The user's saved evaluate settings: `/metaskill evaluate settings` (docs/evaluate/settings.md).

The user sets them once, from a menu or with one-line commands, instead of writing a JSON
file for `--config`. They are saved per Hermes profile in
`metaskill/settings/evaluate.json` under the Hermes home, in the same format `--config`
reads, and every evaluate or rank call starts from them:

    defaults  <  saved settings  <  --config <file>  <  command options

A `--config` file overrides only the settings it holds. An approved plan runs with its own
config.json and ignores the saved settings, unless it is run with `--override`.

`weights` is not a setting: the weights of `overall` are a team decision (evaluate.md,
open question 3), so they are set only in a `--config` file. `tasks_path` is not one
either: tasks belong to the skills being compared, so they are given per call.
"""

from __future__ import annotations

import difflib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .models import (
    MAX_AGENT_TIMEOUT, MAX_INFRA_RETRIES, MAX_JUDGE_RETRIES,
    MAX_PARALLEL_RUNS, MAX_RUNS_PER_TASK, EvaluationConfig)

USAGE = ("Usage: /metaskill evaluate settings [show | set <setting> <value> | reset [<setting>]]\n"
         "  /metaskill evaluate settings            the settings menu\n"
         "  /metaskill evaluate settings show       every setting, its value and its default\n"
         "  /metaskill evaluate settings set <setting> <value>\n"
         "  /metaskill evaluate settings reset [<setting>]   one setting, or all, back to the default")
MAX_TEXT_CHARS = 200  # of a text setting such as a model name or a folder


class SettingsError(ValueError):
    """Why a settings command could not be done, or the saved settings cannot be used."""


@dataclass(frozen=True)
class Setting:
    name: str
    kind: str  # "int", "seconds", "bool", "choice", "text" or "size"
    description: str
    common: bool = False
    suggestions: tuple[Any, ...] = ()  # offered in the menu; also the only choices for "choice"


SETTINGS: tuple[Setting, ...] = (
    Setting("runs_per_task", "int", f"times each task runs per variant, 1 to {MAX_RUNS_PER_TASK}",
            True, (1, 2, 3, 5, 10)),
    Setting("max_parallel_runs", "int", f"task sessions at once, 1 to {MAX_PARALLEL_RUNS}",
            True, (1, 2, 4, 8, 16)),
    Setting("prewarm_agents", "bool", "start Hermes ahead of each session", True,
            (True, False)),
    Setting("safety_tier", "choice", "static, or deep with an LLM review", True,
            ("static", "deep")),
    Setting("agent_model", "text", "model the task sessions use", True),
    Setting("agent_provider", "text", "provider the task sessions use", True),
    Setting("agent_max_iterations", "int",
            "model turns per task session, 1 or more", True, (15, 30, 60)),
    Setting("agent_timeout", "seconds",
            f"seconds per task session, at most {MAX_AGENT_TIMEOUT:,.0f}", True, (300, 600, 1200)),
    Setting("judge_model", "text", "model of the LLM judge"),
    Setting("judge_provider", "text", "provider of the LLM judge"),
    Setting("judge_retries", "int",
            f"times a judge reply is asked again (unusable, or an LLM check's quote not "
            f"in the output), shared per call, 0 to {MAX_JUDGE_RETRIES}", False,
            (0, 1, 2, 3)),
    Setting("judge_max_chars", "int",
            "characters of a skill the judge is sent, 1 or more"),
    Setting("output_max_chars", "int",
            "characters of a run's output kept in the report, 1 or more"),
    Setting("output_dir", "text", "folder the reports go in, from the session's folder"),
    Setting("sandbox_disk", "size", "size of each run's folder, e.g. 16m"),
    # MET-50 (#84). Each further try is another paid session, made only when Docker or the
    # agent's provider failed it in a way that can pass (runner.md 2.8).
    Setting("infra_retries", "int",
            f"times a run Docker or the provider broke is made again, 0 to {MAX_INFRA_RETRIES}",
            False, (0, 1, 2, 3, 5)),
)
BY_NAME = {s.name: s for s in SETTINGS}
# What a value costs, shown next to it in the menu and in `show`.
VALUE_NOTES: dict[tuple[str, Any], str] = {
    ("runs_per_task", 1): "skips Robustness, which compares at least two runs of a task",
}
# A value the menu marks "(recommended)" though it is not the default. 5 runs per task cut
# Robustness's spread between identical evaluations by 33% (SD 0.006 to 0.004 with Opus,
# robustness_version 3; MET-74), at 67% more task runs, so 3 stays the default and 5 is the
# choice for skills that rank close.
RECOMMENDED: dict[str, Any] = {"runs_per_task": 5}
# The menu's groups (value, label, settings). Hermes numbers a picker's rows 1 to 9 only, and
# adds an "Other" row of its own, so no list the menu shows may hold more than
# MAX_MENU_OPTIONS; the settings are split so that every one fits.
MAX_MENU_OPTIONS = 8
MENU_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("runs", "Task runs", ("runs_per_task", "max_parallel_runs", "prewarm_agents",
                           "agent_max_iterations", "agent_timeout", "infra_retries")),
    ("models", "Models and judge", ("agent_model", "agent_provider", "judge_model",
                                    "judge_provider", "judge_retries", "judge_max_chars")),
    ("reports", "Sandbox, safety and reports", ("sandbox_disk", "safety_tier",
                                                "output_max_chars", "output_dir")),
)
NOT_SETTINGS = {
    "weights": ("the weights of overall are a team decision (docs/evaluate.md, open question "
                "3), so they are set only in a --config file"),
    "tasks_path": "tasks are given per call, with --tasks <file>",
}
# Every key a --config file may hold; others are reported, as a typo would otherwise be
# silently ignored (EvaluationConfig.from_dict reads only these).
CONFIG_KEYS = frozenset(EvaluationConfig().to_dict())


# --- The saved file ------------------------------------------------------------


def settings_file() -> Path:
    """metaskill/settings/evaluate.json in the Hermes home of the current profile."""
    try:
        from hermes_constants import get_hermes_home

        home = Path(get_hermes_home())
    except Exception:  # not inside Hermes
        home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
    return home / "metaskill" / "settings" / "evaluate.json"


def load_saved(path: Path | None = None) -> tuple[dict[str, Any], list[str]]:
    """The saved settings, and warnings for what in the file is ignored. Raises
    SettingsError, naming the file, if it cannot be read or holds an invalid value."""
    path = path or settings_file()
    data = _read(path)
    values, warnings = {}, []
    for key, value in data.items():
        if key in BY_NAME:
            values[key] = value
        elif key in NOT_SETTINGS:
            warnings.append(f"{key} in {path} is ignored: {NOT_SETTINGS[key]}")
        else:
            warnings.append(f"{_shown_key(key)} in {path} is not a setting and is ignored")
    try:
        _validate(values)
    except SettingsError as e:
        # set and reset of one setting work on such a file (they read it with _read), so
        # the user can fix the one value rather than lose every setting.
        raise SettingsError(f"the saved settings in {path} cannot be used: {e}; fix it with "
                            "/metaskill evaluate settings set <setting> <value>, or "
                            "/metaskill evaluate settings reset <setting>") from None
    return values, warnings


def _read(path: Path) -> dict[str, Any]:
    """The saved file as it is, every key kept, or {} if there is none. Raises
    SettingsError, naming the file, if it is not a readable JSON object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, NotADirectoryError):
        # Nothing saved there. Where part of the path is a file, Windows says the file is
        # not found and Linux that a folder is not one: the same either way, and a save
        # there then fails and says so.
        return {}
    except (OSError, ValueError) as e:
        raise SettingsError(f"the saved settings in {path} cannot be read "
                            f"({type(e).__name__}); fix the file, or remove it with "
                            "/metaskill evaluate settings reset") from None
    if not isinstance(data, dict):
        raise SettingsError(f"the saved settings in {path} are not a JSON object; fix the "
                            "file, or remove it with /metaskill evaluate settings reset")
    return data


def _validate(values: dict[str, Any]) -> None:
    """SettingsError if these settings (names from SETTINGS, from the saved file) are not
    usable. The message names the setting and its rule but never the value, which comes
    from the file and may be long or anything at all."""
    for key, value in values.items():
        if BY_NAME[key].kind == "text" and value != "" and (  # text as `set` would take it
                not isinstance(value, str) or parse(BY_NAME[key], value) != value):
            raise SettingsError(f"{key} must be text of 1 to {MAX_TEXT_CHARS} printable "
                                "characters")
        try:
            _check({key: value})
        except SettingsError as e:
            raise SettingsError(rule(str(e)) or f"{key} has a value that cannot be used") from None
    try:
        _check(values)  # together, in case one setting ever limits another
    except SettingsError as e:
        raise SettingsError(rule(str(e)) or "the settings cannot be used together") from None


# EvaluationConfig's messages: "<setting> must be <rule>, got <value>" (or weights[<dim>]).
# The rule may hold commas of its own ("at most 86,400"), so it ends at ", got ".
_RULE = re.compile(r"(?P<name>[a-z_]+)(?:\[[a-z_]+\])? must be (?P<rule>[^\n]{1,160}?)"
                   r"(?:, got |\s*$)")


def rule(message: str) -> str:
    """'<setting> must be <rule>' from one of EvaluationConfig's messages, without the value
    it ends with; "" if the message is not one of them (it may then echo a value)."""
    match = _RULE.match(message)
    if not match or match["name"] not in CONFIG_KEYS:
        return ""
    return match[0].removesuffix(", got ").strip()


def _known(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key in BY_NAME}


def _save(values: dict[str, Any], path: Path) -> None:
    """Write the settings atomically: a crash leaves the old file or the new one."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(dict(sorted(values.items())), indent=2) + "\n",
                             encoding="utf-8", newline="\n")
        temporary.replace(path)
    except OSError as e:
        raise SettingsError(f"the settings could not be saved in {path} "
                            f"({type(e).__name__})") from None


# --- Values --------------------------------------------------------------------


def defaults() -> dict[str, Any]:
    config = EvaluationConfig().to_dict()
    return {s.name: config[s.name] for s in SETTINGS}


def setting(name: str) -> Setting:
    """The setting called `name` (any case), or SettingsError saying why there is none."""
    name = name.strip().lower()
    if name in BY_NAME:
        return BY_NAME[name]
    if name in NOT_SETTINGS:
        raise SettingsError(f"{name} is not a setting: {NOT_SETTINGS[name]}")
    if name.split(".", 1)[0] == "weights":
        raise SettingsError(f"weights is not a setting: {NOT_SETTINGS['weights']}")
    close = difflib.get_close_matches(name, list(BY_NAME), n=1)
    hint = f"; did you mean {close[0]}?" if close else "; /metaskill evaluate settings show lists them"
    raise SettingsError(f"there is no setting {_shown_key(name)}{hint}")


def parse(item: Setting, text: str) -> Any:
    """The value `text` gives `item`, as saved, or SettingsError."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    if item.kind == "int":
        try:
            return int(text)
        except ValueError:
            raise SettingsError(f"{item.name} must be a whole number") from None
    if item.kind == "seconds":
        try:
            value = float(text.removesuffix("s").strip())
        except ValueError:
            raise SettingsError(f"{item.name} must be a number of seconds") from None
        return int(value) if value.is_integer() else value
    if item.kind == "bool":
        word = text.lower()
        if word in ("on", "true", "yes", "1"):
            return True
        if word in ("off", "false", "no", "0"):
            return False
        raise SettingsError(f"{item.name} must be on or off")
    if item.kind == "choice":
        if text.lower() not in item.suggestions:
            raise SettingsError(f"{item.name} must be one of {', '.join(item.suggestions)}")
        return text.lower()
    if not text or len(text) > MAX_TEXT_CHARS or not text.isprintable():
        raise SettingsError(f"{item.name} must be text of 1 to {MAX_TEXT_CHARS} printable "
                            "characters")
    return text


def _check(values: dict[str, Any]) -> None:
    """SettingsError if these settings do not make a valid EvaluationConfig."""
    try:
        EvaluationConfig.from_dict(values)
    except (ValueError, TypeError) as e:
        raise SettingsError(str(e)) from None


def shown(item: Setting, value: Any) -> str:
    """A value as the user reads it. A hand-edited value of the wrong type is shown as it
    is, rather than failing: `set` shows the old value it replaces."""
    if item.kind == "bool":
        return "on" if value else "off"
    if item.kind == "seconds":
        try:
            return f"{float(value):g} s"
        except (TypeError, ValueError):
            return _shown_key(value)
    if value == "":
        return "Hermes' own" if item.name.endswith(("_model", "_provider")) else "(empty)"
    return str(value)


def _shown_key(key: object) -> str:
    """A key from a file or a command, safe to print: it may be anything."""
    text = str(key)
    return repr(text[:40]) if not text.isprintable() or len(text) > 40 else text


# --- Commands ------------------------------------------------------------------


def set_value(name: str, text: str, path: Path | None = None) -> tuple[str, str]:
    """Validate and save one setting; (old value, new value) as shown. The default value is
    not saved: setting it removes the setting from the file, as reset does, so `show` says
    "(default)" rather than "(saved; default ...)" and the file is not created for it."""
    path = path or settings_file()
    item = setting(name)
    value = parse(item, text)
    _check({item.name: value})  # what was typed, on its own: its message may show it
    # The file as it is: an invalid setting in it must not stop the user fixing this one,
    # and keys that are not settings (a hand-written note, weights) are kept, not dropped.
    data = _read(path)
    default = defaults()[item.name]
    old = data.get(item.name, default)
    changed = dict(data)
    if value == default:  # parse gives each kind its own type, so 600 == 600.0 is the point
        changed.pop(item.name, None)  # the default is not saved, as reset would leave it
    else:
        changed[item.name] = value
    if changed != data:
        _save(changed, path)
    try:
        _validate(_known(changed))
    except SettingsError as e:  # another saved setting is still invalid: say which
        raise SettingsError(f"saved {item.name}: {shown(item, old)} → "
                            f"{shown(item, value)}, but {path} still holds a setting that "
                            f"cannot be used ({e}); fix it with /metaskill evaluate settings set "
                            "<setting> <value>, or reset <setting>") from None
    return shown(item, old), shown(item, value)


def reset(name: str | None = None, path: Path | None = None) -> list[str]:
    """Remove one saved setting, or all of them; the names reset. Keys in the file that are
    not settings (a hand-written note, weights) are kept, as `set` keeps them. Resetting
    all works even when the saved file cannot be read, as that is how it is repaired: the
    unreadable file is removed."""
    path = path or settings_file()
    if name is None:
        try:
            data = _read(path)
        except SettingsError:  # unreadable: nothing in it can be kept
            data = None
        if data is not None:
            kept = {k: v for k, v in data.items() if k not in BY_NAME}
            if kept:
                if kept != data:
                    _save(kept, path)
                return [k for k in data if k in BY_NAME]
        try:
            path.unlink(missing_ok=True)
        except NotADirectoryError:  # part of the path is a file: nothing is saved there
            pass
        except OSError as e:
            raise SettingsError(f"the settings in {path} could not be removed "
                                f"({type(e).__name__})") from None
        return ["(an unreadable file)"] if data is None else [k for k in data if k in BY_NAME]
    item = setting(name)
    data = _read(path)  # not validated: resetting the one bad setting is how it is fixed
    if item.name not in data:
        return []
    del data[item.name]
    _save(data, path)
    return [item.name]


def show(path: Path | None = None) -> str:
    """Every setting: its value, what it does, and its default when it was changed (`*`)."""
    path = path or settings_file()
    saved, warnings = load_saved(path)
    base = defaults()
    values = {s.name: shown(s, saved.get(s.name, base[s.name])) for s in SETTINGS}
    name_width = max(len(s.name) for s in SETTINGS)
    value_width = min(24, max(len(v) for v in values.values()))
    lines = ["Evaluate settings"]
    for group, title in ((True, "Common"), (False, "Advanced")):
        lines += ["", title]
        for item in (s for s in SETTINGS if s.common is group):
            changed = item.name in saved
            note = VALUE_NOTES.get((item.name, saved.get(item.name, base[item.name])))
            what = item.description + (f"; {note}" if note else "")
            if changed:
                what += f"  (default: {shown(item, base[item.name])})"
            lines.append(f"{'*' if changed else ' '} {item.name:<{name_width}}  "
                         f"{values[item.name]:<{value_width}}  {what}")
    if saved:
        lines += ["", "* changed from its default"]
    if warnings:
        lines += ["", "Notes", *(f"  • {w}" for w in warnings)]
    where = _home(path)
    lines += ["", f"Saved in  {where}" if path.exists() else f"Saved in  {where} (nothing saved yet)",
              "", "Change one with: /metaskill evaluate settings set <setting> <value>"]
    return "\n".join(lines)


def _home(path: Path) -> str:
    """path, starting with ~ when it is under the home folder."""
    try:
        return "~/" + Path(path).relative_to(Path.home()).as_posix()
    except ValueError:
        return str(path)


def _line(item: Setting, saved: dict[str, Any], base: dict[str, Any]) -> str:
    if item.name in saved:
        line = (f"{item.name}: {shown(item, saved[item.name])} "
                f"(saved; default {shown(item, base[item.name])})")
    else:
        line = f"{item.name}: {shown(item, base[item.name])} (default)"
    note = VALUE_NOTES.get((item.name, saved.get(item.name, base[item.name])))
    return f"{line}; {note}" if note else line


def note_for(name: str, path: Path | None = None) -> str:
    """What the setting's current value costs (VALUE_NOTES), or ""."""
    item = setting(name)
    saved, _ = load_saved(path or settings_file())
    return VALUE_NOTES.get((item.name, saved.get(item.name, defaults()[item.name])), "")


def _value_label(item: Setting, value: Any) -> str:
    note = VALUE_NOTES.get((item.name, value))
    return f"{shown(item, value)} ({note})" if note else shown(item, value)


# --- The menu ------------------------------------------------------------------

EXIT, BACK, DEFAULT, CUSTOM = "__exit__", "__back__", "__default__", "__custom__"
Ask = Callable[[str, list], Any]


def menu(ask: Ask, path: Path | None = None) -> str | None:
    """The settings menu: pick a group, then a setting in it, then its new value, which is
    saved at once; then that group's settings again. Back goes up one list, and Exit (in
    the group list), a cancel or a timeout ends it. Returns what to print, or None if the
    very first question got no answer (nothing can ask here): the caller then prints the
    settings and the usage instead."""
    path = path or settings_file()
    changes: list[str] = []
    note, first, group = "", True, None
    while True:
        saved, _ = load_saved(path)
        base = defaults()
        if group is None:
            choices = [{"value": value, "label": _group_label(label, names, saved),
                        "description": ", ".join(names)}
                       for value, label, names in MENU_GROUPS]
            choices.append({"value": EXIT, "label": "Exit"})
            picked = ask(f"{note}What settings would you like to change?".strip(), choices)
            if picked is None and first:
                return None
            first, note = False, ""
            if picked in (None, EXIT):
                break
            group = picked
            continue
        label, names = next((g[1], g[2]) for g in MENU_GROUPS if g[0] == group)
        choices = [{"value": n, "label": _line(BY_NAME[n], saved, base),
                    "description": BY_NAME[n].description} for n in names]
        choices += [{"value": BACK, "label": "Back"}, {"value": EXIT, "label": "Exit"}]
        picked = ask(f"{note}{label}: which setting would you like to change?".strip(), choices)
        note = ""
        if picked in (None, EXIT):  # None: cancelled or timed out
            break
        if picked == BACK:
            group = None
            continue
        item = BY_NAME[picked]
        current = saved.get(item.name, base[item.name])
        options = [{"value": DEFAULT,
                    "label": f"Default ({_value_label(item, base[item.name])})"}]
        options += [{"value": str(v), "label": _value_label(item, v)
                     + (" (recommended)" if RECOMMENDED.get(item.name) == v else "")
                     + (" (current)" if v == current else "")}
                    for v in item.suggestions]
        if item.kind != "choice" and item.kind != "bool":
            options.append({"value": CUSTOM, "label": "Custom value"})
        options.append({"value": BACK, "label": "Back"})
        answer = ask(f"{item.name}: {shown(item, current)}. Pick its new value.", options)
        if answer is None:  # cancelled or timed out
            break
        if answer == BACK:
            continue
        if answer == CUSTOM:
            changes.append(f"For a custom {item.name}, type: /metaskill evaluate settings set "
                           f"{item.name} <value>")
            break
        old = shown(item, current)
        try:
            if answer == DEFAULT:
                reset(item.name, path)
                new = shown(item, base[item.name])
            else:
                old, new = set_value(item.name, str(answer), path)
        except SettingsError as e:
            note = f"Not saved: {e}. "
            continue
        if old != new:
            changes.append(f"{item.name}: {old} → {new}")
        cost = note_for(item.name, path)
        note = (f"Saved {item.name}: {old} → {new}" if old != new
                else f"{item.name} is already {new}") + (f" ({cost})" if cost else "") + ". "
    edits = [c for c in changes if not c.startswith("For a custom")]
    lines = (["Settings changed:", *(f"  {c}" for c in edits), f"Saved in {path}"]
             if edits else ["No settings changed."])
    lines += [c for c in changes if c.startswith("For a custom")]
    return "\n".join(lines)


def _group_label(label: str, names: tuple[str, ...], saved: dict[str, Any]) -> str:
    count = sum(n in saved for n in names)
    return f"{label} ({count} saved)" if count else label


# --- What a run uses -----------------------------------------------------------


def effective(file_data: Any = None, *, use_saved: bool = True, file_source: str = "--config",
              path: Path | None = None) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    """(the settings for EvaluationConfig.from_dict, where each one came from, warnings).
    The saved settings (unless use_saved is False), then a config file's, setting by
    setting. A config file's keys all go on as they are: EvaluationConfig.from_dict refuses
    one that is not a setting (MET-67), naming it if it looks like a setting's name. Only
    the saved file's other keys are ignored, with a warning (load_saved)."""
    merged: dict[str, Any] = {}
    sources: dict[str, str] = {}
    warnings: list[str] = []
    if use_saved:
        saved, warnings = load_saved(path)
        merged.update(saved)
        sources.update(dict.fromkeys(saved, "saved"))
    if file_data is not None:
        if not isinstance(file_data, dict):
            EvaluationConfig.from_dict(file_data)  # raises its ConfigError: not a JSON object
        merged.update(file_data)
        sources.update(dict.fromkeys(file_data, file_source))
    return merged, sources, warnings


def differences(config: EvaluationConfig, sources: dict[str, str]) -> dict[str, dict[str, Any]]:
    """{setting: {value, source}} for each setting that is not its default, for the report.
    tasks_path and output_dir are left out: they say where things are, not how scored."""
    now, base = config.to_dict(), EvaluationConfig().to_dict()
    return {key: {"value": now[key], "source": sources[key]}
            for key in sorted(sources)
            if key not in ("tasks_path", "output_dir") and now.get(key) != base.get(key)}
