"""/metaskill evaluate settings: evaluate's saved settings (metaskill/evaluate/settings.py,
docs/evaluate/settings.md). conftest.py gives every test its own, empty saved file."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import metaskill.evaluate as evaluate
import tools
from metaskill.evaluate import settings
from metaskill.evaluate.models import EvaluationConfig, SafetyTier
from test_evaluate import load, make_skill
from test_plans import command, root, saved, skills  # noqa: F401  (fixtures)


@pytest.fixture
def saved_file(_own_saved_settings):
    return _own_saved_settings


def shows(text, name, value, default=None):
    """Whether settings.show() lists name at value: changed (*, with its default) or not."""
    if default is None:
        return re.search(rf"^  {name} +{re.escape(value)}  ", text, re.M) is not None
    return re.search(rf"^\* {name} +{re.escape(value)}  .*\(default: {re.escape(default)}\)$",
                     text, re.M) is not None


def handler(**ctx):
    ctx.setdefault("session_cwd", lambda: "")
    ctx.setdefault("inject_message", lambda text: pytest.fail(f"sent to the agent: {text}"))
    return tools.make_command_handler(SimpleNamespace(**ctx))


class Asker:
    """ctx.ask_choice: the given answers in order, then None (a cancel)."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, question, choices):
        self.asked.append((question, choices))
        return self.answers.pop(0) if self.answers else None


# --- The settings and the saved file --------------------------------------------


def test_the_ticket_lists_the_settings_and_leaves_out_weights_and_tasks():
    names = [s.name for s in settings.SETTINGS]
    assert names[:8] == ["runs_per_task", "max_parallel_runs", "prewarm_agents", "safety_tier",
                         "agent_model", "agent_provider", "agent_max_iterations",
                         "agent_timeout"]
    assert all(s.common for s in settings.SETTINGS[:8])
    assert not any(s.common for s in settings.SETTINGS[8:])
    assert "weights" not in names and "tasks_path" not in names
    # Each is a real EvaluationConfig field, with its default from there.
    assert set(settings.defaults()) <= set(EvaluationConfig().to_dict())


def test_show_lists_every_setting_with_its_default_and_the_file(saved_file):
    text = settings.show()
    assert shows(text, "runs_per_task", "3") and shows(text, "agent_timeout", "600 s")
    assert shows(text, "agent_model", "Hermes' own")
    assert text.index("\nCommon\n") < text.index("\nAdvanced\n") < text.index("sandbox_disk")
    # Under the home folder the path is printed from ~, with /, so a temp dir on Windows
    # (inside the user profile) does not match str(saved_file).
    line = next(line for line in text.splitlines() if line.startswith("Saved in  "))
    shown = line.removeprefix("Saved in  ").removesuffix(" (nothing saved yet)")
    assert line.endswith("(nothing saved yet)")
    assert Path(shown).expanduser() == Path(saved_file)


def test_set_validates_saves_and_shows_the_change(saved_file):
    assert settings.set_value("runs_per_task", "5") == ("3", "5")
    assert settings.set_value("prewarm_agents", "off") == ("on", "off")
    assert settings.set_value("agent_timeout", "300s") == ("600 s", "300 s")
    assert json.loads(saved_file.read_text()) == {
        "agent_timeout": 300, "prewarm_agents": False, "runs_per_task": 5}
    assert shows(settings.show(), "runs_per_task", "5", default="3")


@pytest.mark.parametrize("name, value, why", [
    ("runs_per_task", "0", "runs_per_task must be an integer from 1 to 100"),
    ("runs_per_task", "five", "whole number"),
    ("max_parallel_runs", "40", "from 1 to 16"),
    ("safety_tier", "loud", "one of static, deep"),
    ("prewarm_agents", "maybe", "on or off"),
    ("sandbox_disk", "lots", "a size like 16m"),
    ("agent_model", "a\x1bb", "printable"),
    ("output_max_chars", "0", "output_max_chars must be an integer >= 1"),
    ("output_max_chars", "-5", "output_max_chars must be an integer >= 1"),
    # Caps: a typo with extra zeros must not start days of sessions or fill the disk.
    ("runs_per_task", "101", "runs_per_task must be an integer from 1 to 100"),
    ("judge_retries", "11", "judge_retries must be an integer from 0 to 10"),
    ("judge_max_chars", "0", "judge_max_chars must be an integer >= 1"),
    ("agent_max_iterations", "0", "agent_max_iterations must be an integer >= 1"),
    ("agent_timeout", "86401", "at most 86400"),
    ("max_parallel_runs", "17", "from 1 to 16"),
])
def test_an_invalid_value_is_refused_and_nothing_is_saved(saved_file, name, value, why):
    with pytest.raises(settings.SettingsError, match=why):
        settings.set_value(name, value)
    assert not saved_file.exists()


@pytest.mark.parametrize("name, value", [
    ("runs_per_task", "100"), ("judge_retries", "10"), ("judge_max_chars", "5000000"),
    ("output_max_chars", "1000000"), ("agent_max_iterations", "1000"), ("agent_timeout", "86400"),
])
def test_each_cap_itself_is_allowed(saved_file, name, value):
    settings.set_value(name, value)
    assert name in json.loads(saved_file.read_text())


def test_setting_the_default_saves_nothing(saved_file):
    assert settings.set_value("runs_per_task", "3") == ("3", "3")
    assert not saved_file.exists()  # nothing written for a default
    assert shows(settings.show(), "runs_per_task", "3")
    settings.set_value("runs_per_task", "5")
    settings.set_value("agent_timeout", "300")
    # Back to the default: removed from the file, as reset would; the others stay.
    assert settings.set_value("runs_per_task", "3") == ("5", "3")
    assert settings.set_value("agent_timeout", "600s") == ("300 s", "600 s")
    assert json.loads(saved_file.read_text()) == {}
    assert shows(settings.show(), "runs_per_task", "3")
    assert handler()("evaluate settings set runs_per_task 3") == "runs_per_task is already 3."


@pytest.mark.parametrize("name, why", [
    ("run_per_task", "did you mean runs_per_task?"),
    ("weights", "set only in a --config file"),
    ("weights.safety", "set only in a --config file"),
    ("tasks_path", "--tasks <file>"),
])
def test_an_unknown_name_is_refused_with_a_reason(name, why):
    with pytest.raises(settings.SettingsError, match=why.replace("?", r"\?")):
        settings.set_value(name, "1")


def test_reset_one_or_all(saved_file):
    settings.set_value("runs_per_task", "5")
    settings.set_value("safety_tier", "deep")
    assert settings.reset("runs_per_task") == ["runs_per_task"]
    assert settings.reset("runs_per_task") == []  # already the default
    assert json.loads(saved_file.read_text()) == {"safety_tier": "deep"}
    assert settings.reset() == ["safety_tier"] and not saved_file.exists()


def test_a_corrupt_file_is_named_and_reset_repairs_it(saved_file):
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text("{not json")
    with pytest.raises(settings.SettingsError, match="cannot be read") as e:
        settings.show()
    assert str(saved_file) in str(e.value)
    settings.reset()
    assert "nothing saved yet" in settings.show()


def test_an_invalid_hand_edited_value_is_named(saved_file):
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps({"runs_per_task": 0}))
    with pytest.raises(settings.SettingsError, match="cannot be used: runs_per_task"):
        settings.load_saved()


@pytest.mark.parametrize("value, why", [
    ({"runs_per_task": 2.5}, "runs_per_task must be an integer"),
    ({"runs_per_task": True}, "runs_per_task must be an integer"),
    ({"judge_retries": "1"}, "judge_retries must be an integer"),
    ({"output_max_chars": -1}, "output_max_chars must be an integer >= 1"),
    ({"runs_per_task": 1000}, "runs_per_task must be an integer from 1 to 100"),
    ({"agent_model": 5}, "agent_model must be text"),
    ({"judge_provider": ["x"]}, "judge_provider must be text"),
    ({"agent_model": "a]0;x"}, "agent_model must be text of 1 to 200 printable"),
    ({"output_dir": "x" * 201}, "output_dir must be text of 1 to 200"),
])
def test_a_hand_edited_value_of_the_wrong_type_is_named(saved_file, value, why):
    """set never saves these, so they come from editing the file; they must fail when read,
    naming the file, not during a run."""
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps(value))
    with pytest.raises(settings.SettingsError, match=why) as e:
        settings.load_saved()
    assert str(saved_file) in str(e.value)


def test_a_value_saved_before_the_caps_can_be_fixed_on_its_own(saved_file):
    """A file from before the caps (runs_per_task 500) stops runs and show, naming the file;
    set or reset of that one setting fixes it without losing the others."""
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps({"runs_per_task": 500, "agent_model": "m"}))
    with pytest.raises(settings.SettingsError, match="evaluate settings set <setting> <value>"):
        settings.show()
    # Another setting is saved while the bad one is there, and the reply says which is bad.
    with pytest.raises(settings.SettingsError, match="saved judge_retries: 1 → 2, but .* still "
                                                     "holds .*runs_per_task must be an integer from 1 to 100"):
        settings.set_value("judge_retries", "2")
    assert json.loads(saved_file.read_text())["judge_retries"] == 2
    assert settings.set_value("runs_per_task", "5") == ("500", "5")
    saved_file.write_text(json.dumps({"runs_per_task": 5, "agent_model": "m"}))
    assert json.loads(saved_file.read_text()) == {"agent_model": "m", "runs_per_task": 5}
    saved_file.write_text(json.dumps({"runs_per_task": 500, "agent_model": "m"}))
    assert settings.reset("runs_per_task") == ["runs_per_task"]
    assert json.loads(saved_file.read_text()) == {"agent_model": "m"}


def test_a_wrong_type_old_value_is_shown_as_it_is(saved_file):
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps({"agent_timeout": "abc"}))
    assert settings.set_value("agent_timeout", "300") == ("abc", "300 s")


def test_keys_that_are_not_settings_are_kept_when_saving(saved_file):
    """They are ignored with a warning, not deleted: they may be the user's own."""
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps({"weights": {"safety": 9}, "my_note": "x"}))
    settings.set_value("runs_per_task", "5")
    settings.reset("runs_per_task")
    assert json.loads(saved_file.read_text()) == {"my_note": "x", "weights": {"safety": 9}}


def test_picking_the_current_value_in_the_menu_says_so(saved_file):
    ask = Asker("runs", "runs_per_task", "3", settings.EXIT)
    out = settings.menu(ask)
    assert ask.asked[3][0].startswith("runs_per_task is already 3.")
    assert out == "No settings changed." and not saved_file.exists()


def test_a_setting_name_in_any_case_is_that_setting(saved_file):
    assert settings.set_value("RUNS_PER_TASK", "5") == ("3", "5")
    assert json.loads(saved_file.read_text()) == {"runs_per_task": 5}
    assert handler()("evaluate settings set Runs_Per_Task 2").startswith("runs_per_task: 5 → 2.")
    assert handler()("evaluate settings reset RUNS_PER_TASK") == "runs_per_task is back to its default."


def test_weights_or_an_unknown_key_in_the_saved_file_are_ignored_with_a_warning(saved_file):
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps({"weights": {"safety": 9}, "runz": 1, "runs_per_task": 2}))
    values, warnings = settings.load_saved()
    assert values == {"runs_per_task": 2}
    assert any("weights" in w and "--config" in w for w in warnings)
    assert any("runz" in w for w in warnings)


def test_a_file_that_cannot_be_written_is_a_clear_error(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setattr(settings, "settings_file", lambda: blocker / "evaluate.json")
    with pytest.raises(settings.SettingsError, match="could not be saved"):
        settings.set_value("runs_per_task", "5")


def test_part_of_the_path_being_a_file_reads_as_nothing_saved_on_linux_too(monkeypatch, tmp_path):
    """Linux raises NotADirectoryError where Windows raises FileNotFoundError (MET-70
    review, the Linux CI job): both mean nothing is saved there, so set says it could not
    save, rather than that the file cannot be read, and show and reset work."""
    blocker = tmp_path / "file"
    blocker.write_text("")
    path = blocker / "evaluate.json"
    monkeypatch.setattr(settings, "settings_file", lambda: path)
    real = Path.read_text

    def linux_read_text(self, *args, **kwargs):
        if self == path:
            raise NotADirectoryError(20, "Not a directory", str(self))
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", linux_read_text)
    with pytest.raises(settings.SettingsError, match="could not be saved"):
        settings.set_value("runs_per_task", "5")
    assert "nothing saved yet" in settings.show()
    assert settings.reset() == []


def test_two_bad_saved_values_can_each_be_fixed_with_set(saved_file):
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps({"runs_per_task": 500, "judge_retries": 50}))
    with pytest.raises(settings.SettingsError, match="saved runs_per_task: 500 → 5, but .*"
                                                     "judge_retries must be an integer from 0 to 10"):
        settings.set_value("runs_per_task", "5")
    assert settings.set_value("judge_retries", "2") == ("50", "2")  # now the file is fine
    assert json.loads(saved_file.read_text()) == {"judge_retries": 2, "runs_per_task": 5}
    assert shows(settings.show(), "runs_per_task", "5", default="3")


def test_reset_all_keeps_keys_that_are_not_settings(saved_file):
    """As set does: they may be the user's own. Only the settings are reset."""
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps({"weights": {"safety": 9}, "my_note": "x"}))
    assert settings.reset() == []
    assert json.loads(saved_file.read_text()) == {"my_note": "x", "weights": {"safety": 9}}
    saved_file.write_text(json.dumps({"runs_per_task": 5, "my_note": "x"}))
    assert settings.reset() == ["runs_per_task"]
    assert json.loads(saved_file.read_text()) == {"my_note": "x"}
    assert handler()("evaluate settings reset") == ("Nothing was saved: every setting is already its "
                                           "default.")
    saved_file.write_text(json.dumps({"runs_per_task": 5}))  # only settings: the file goes
    assert settings.reset() == ["runs_per_task"] and not saved_file.exists()


@pytest.mark.parametrize("value", [{"sandbox_disk": "9" * 5000 + "m"},
                                   {"safety_tier": "SECRET" * 1000},
                                   {"agent_timeout": "SECRET" * 1000}])
def test_a_bad_saved_value_is_not_echoed(saved_file, tmp_path, value):
    """The error names the file and the setting, never the value: it may be long, or
    anything at all (MET-70 review)."""
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text(json.dumps(value))
    (name,) = value
    for error in (_error(settings.load_saved),
                  evaluate.evaluate_skill(make_skill(tmp_path, "a"),
                                          output_path=tmp_path / "o")["error"]):
        assert name in error and str(saved_file) in error
        assert "SECRET" not in error and "99999" not in error and len(error) < 600


def _error(call):
    with pytest.raises(settings.SettingsError) as e:
        call()
    return str(e.value)


def test_a_saved_output_dir_with_a_tilde_is_in_the_home_folder(saved_file, tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    settings.set_value("output_dir", "~/reports")
    session = tmp_path / "session"
    session.mkdir()
    ctx = SimpleNamespace(session_cwd=lambda: str(session))
    result = evaluate.evaluate_skill(make_skill(tmp_path, "a"), ctx=ctx)
    assert result.get("status") != "error", result
    assert list((home / "reports").rglob("ranked-evaluation.json"))
    assert not (session / "~").exists()


# --- The menu ------------------------------------------------------------------


def test_the_menu_picks_a_group_a_setting_then_a_value_saves_it_and_comes_back(saved_file):
    ask = Asker("runs", "runs_per_task", "5", settings.BACK, settings.EXIT)
    out = settings.menu(ask)
    assert json.loads(saved_file.read_text()) == {"runs_per_task": 5}
    question, groups = ask.asked[0]
    assert question == "What settings would you like to change?"
    assert [c["value"] for c in groups] == ["runs", "models", "reports", settings.EXIT]
    # The group's settings, then Back.
    choices = ask.asked[1][1]
    assert choices[0]["label"] == "runs_per_task: 3 (default)"
    assert [c["value"] for c in choices[-2:]] == [settings.BACK, settings.EXIT]
    # The value menu: the default, the suggested values, a custom value, back.
    values = [c["value"] for c in ask.asked[2][1]]
    assert values == [settings.DEFAULT, "1", "2", "3", "5", "10", settings.CUSTOM, settings.BACK]
    assert "(current)" in ask.asked[2][1][3]["label"]
    # 5 is marked recommended (MET-74); the default stays 3, and no other value is marked.
    labels = [c["label"] for c in ask.asked[2][1]]
    assert labels[4] == "5 (recommended)" and labels[0] == "Default (3)"
    assert sum("(recommended)" in label for label in labels) == 1
    # Back at the group's settings, which says what was saved.
    assert ask.asked[3][0].startswith("Saved runs_per_task: 3 → 5.")
    assert ask.asked[3][1][0]["label"] == "runs_per_task: 5 (saved; default 3)"
    # Back again: the groups, which count what is saved.
    assert ask.asked[4][1][0]["label"] == "Task runs (1 saved)"
    assert "runs_per_task: 3 → 5" in out


def test_every_setting_is_in_exactly_one_group():
    grouped = [n for _, _, names in settings.MENU_GROUPS for n in names]
    assert sorted(grouped) == sorted(s.name for s in settings.SETTINGS)


def test_no_list_has_more_options_than_hermes_can_number(saved_file):
    """Hermes numbers rows 1 to 9 and adds an "Other" row, so 8 options at most."""
    lists = [[*(g for g, _, _ in settings.MENU_GROUPS), settings.EXIT]]
    for group, _, names in settings.MENU_GROUPS:
        ask = Asker(group, settings.BACK, settings.EXIT)
        settings.menu(ask)
        lists.append(ask.asked[1][1])
        for name in names:
            ask = Asker(group, name)
            settings.menu(ask)
            lists.append(ask.asked[2][1])
    assert max(len(options) for options in lists) <= settings.MAX_MENU_OPTIONS


def test_one_run_per_task_says_robustness_is_skipped(saved_file):
    ask = Asker("runs", "runs_per_task", "1", settings.EXIT)
    settings.menu(ask)
    one = next(c for c in ask.asked[2][1] if c["value"] == "1")
    assert one["label"] == "1 (skips Robustness, which compares at least two runs of a task)"
    assert "skips Robustness" in ask.asked[3][0]  # the note after saving
    assert "runs_per_task: 1 (saved; default 3); skips Robustness" in ask.asked[3][1][0]["label"]
    assert "skips Robustness" in settings.show()
    assert settings.note_for("max_parallel_runs") == ""


def test_default_resets_and_back_changes_nothing(saved_file):
    settings.set_value("safety_tier", "deep")
    out = settings.menu(Asker("reports", "safety_tier", settings.BACK, "safety_tier",
                              settings.DEFAULT, settings.EXIT))
    assert not json.loads(saved_file.read_text())
    assert "safety_tier: deep → static" in out


def test_a_cancel_or_timeout_ends_the_menu_keeping_what_was_saved(saved_file):
    out = settings.menu(Asker("runs", "max_parallel_runs", "4"))  # then None: cancelled
    assert json.loads(saved_file.read_text()) == {"max_parallel_runs": 4}
    assert "max_parallel_runs: 16 → 4" in out


def test_custom_value_ends_with_the_command_to_type(saved_file):
    out = settings.menu(Asker("models", "agent_model", settings.CUSTOM))
    assert "/metaskill evaluate settings set agent_model <value>" in out
    assert "No settings changed." in out


def test_choices_without_free_text_offer_no_custom_value():
    ask = Asker("reports", "safety_tier")
    settings.menu(ask)
    assert [c["value"] for c in ask.asked[2][1]] == [settings.DEFAULT, "static", "deep",
                                                     settings.BACK]


def test_a_refused_value_is_said_and_the_menu_goes_on(saved_file, monkeypatch):
    def refuse(name, text, path=None):
        raise settings.SettingsError("max_parallel_runs must be an integer from 1 to 16")
    monkeypatch.setattr(settings, "set_value", refuse)
    ask = Asker("runs", "max_parallel_runs", "8", settings.EXIT)
    settings.menu(ask)
    assert ask.asked[3][0].startswith("Not saved: max_parallel_runs must be")


def test_no_answer_to_the_first_question_means_nothing_can_ask():
    assert settings.menu(Asker()) is None


# --- The command -----------------------------------------------------------------


def test_the_command_opens_the_menu_where_hermes_can_ask(saved_file):
    out = handler(ask_choice=Asker("runs", "runs_per_task", "2"))("evaluate settings")
    assert "runs_per_task: 3 → 2" in out


@pytest.mark.parametrize("ctx", [{}, {"ask_choice": Asker()}])
def test_without_a_prompt_the_command_prints_the_settings_and_the_usage(ctx):
    out = handler(**ctx)("evaluate settings")
    assert shows(out, "runs_per_task", "3") and out.endswith(settings.USAGE)


@pytest.mark.parametrize("request_", ["evaluate settings set", "evaluate settings set runs_per_task",
                                      "evaluate settings show extra", "evaluate settings frobnicate",
                                      "evaluate settings reset a b"])
def test_an_incomplete_or_unknown_settings_command_gets_the_usage(request_):
    assert handler()(request_) == settings.USAGE


def test_set_through_the_command_says_one_run_skips_robustness(saved_file):
    out = handler()("evaluate settings set runs_per_task 1")
    assert out.splitlines()[-1] == ("Note: skips Robustness, which compares at least two "
                                    "runs of a task.")
    assert "Note:" not in handler()("evaluate settings set runs_per_task 2")


def test_set_show_and_reset_through_the_command(saved_file):
    run = handler()
    assert run("evaluate settings set runs_per_task 4").startswith("runs_per_task: 3 → 4.")
    assert run("evaluate settings set runs_per_task 4") == "runs_per_task is already 4."
    assert shows(run("evaluate settings show"), "runs_per_task", "4", default="3")
    assert run("evaluate settings set run_per_task 4").startswith("metaskill evaluate settings: there is no")
    assert run("evaluate settings reset runs_per_task") == "runs_per_task is back to its default."
    assert run("evaluate settings reset") == "Nothing was saved: every setting is already its default."


def test_a_model_name_with_spaces_is_one_value(saved_file):
    handler()('evaluate settings set agent_model "my model"')
    assert json.loads(saved_file.read_text()) == {"agent_model": "my model"}


def test_the_usage_lists_settings():
    assert "/metaskill evaluate settings " in tools.USAGE
    assert "show | set <setting> <value> | reset [<setting>]" in tools.USAGE
    assert "/metaskill evaluate settings " in handler()("")


def test_the_tool_reads_the_settings_but_cannot_change_them(saved_file):
    settings.set_value("runs_per_task", "5")
    reply = json.loads(tools.metaskill({"operation": "settings"}))
    assert reply["success"] and shows(reply["settings"], "runs_per_task", "5", default="3")
    changed = json.loads(tools.metaskill({"operation": "settings", "skill_path": "set x 1"}))
    assert changed["settings"] == reply["settings"]  # nothing it passes is a change
    assert json.loads(saved_file.read_text()) == {"runs_per_task": 5}


# --- What a run uses -----------------------------------------------------------


def test_a_run_starts_from_the_saved_settings_and_a_config_file_overrides_its_own(tmp_path):
    settings.set_value("runs_per_task", "5")
    settings.set_value("safety_tier", "deep")
    config, sources, warnings = evaluate._config(None, None)
    assert (config.runs_per_task, config.safety_tier.value) == (5, "deep")
    assert sources == {"runs_per_task": "saved", "safety_tier": "saved"}
    file = tmp_path / "c.json"
    file.write_text(json.dumps({"runs_per_task": 2}))
    config, sources, warnings = evaluate._config(file, None)
    # The file's runs_per_task wins; safety_tier, which it leaves out, is still saved.
    assert (config.runs_per_task, config.safety_tier.value) == (2, "deep")
    assert sources == {"runs_per_task": "--config", "safety_tier": "saved"}
    assert warnings == []
    # A misspelled key in a config file is refused, as EvaluationConfig refuses it (MET-67).
    file.write_text(json.dumps({"runs_per_task": 2, "run_per_task": 9}))
    with pytest.raises(ValueError, match="unknown setting\\(s\\): 'run_per_task'"):
        evaluate._config(file, None)


def test_a_plans_own_settings_ignore_the_saved_ones(tmp_path):
    settings.set_value("safety_tier", "deep")
    file = tmp_path / "config.json"
    file.write_text(json.dumps({"runs_per_task": 2}))
    config, sources, _ = evaluate._config(file, None, settings_mode="plan")
    assert (config.runs_per_task, config.safety_tier.value) == (2, "static")
    assert sources == {"runs_per_task": "plan"}


def test_the_report_records_the_settings_and_their_source(tmp_path):
    settings.set_value("safety_tier", "deep")
    settings.set_value("judge_retries", "2")
    default = load(evaluate.evaluate_skill(make_skill(tmp_path, "a"),
                                           output_path=tmp_path / "one",
                                           config_path=_file(tmp_path, {"judge_retries": 1})))
    assert default.meta.settings == {"safety_tier": {"value": "deep", "source": "saved"}}
    result = evaluate.evaluate_skill(make_skill(tmp_path, "b"), output_path=tmp_path / "two")
    report = load(result)
    assert report.meta.settings == {"judge_retries": {"value": 2, "source": "saved"},
                                    "safety_tier": {"value": "deep", "source": "saved"}}
    # The hash is of the merged settings (output_dir is not hashed).
    assert report.meta.config == EvaluationConfig(
        judge_retries=2, safety_tier=SafetyTier.DEEP, output_dir=Path("x")).hash()
    text = next(Path(p).read_text(encoding="utf-8") for p in result["artifacts"]
                if p.endswith(".md"))
    assert "- Settings not at their default: judge_retries 2 (saved), safety_tier deep (saved)" \
        in text


def test_an_unusable_saved_file_stops_the_run_with_its_name(saved_file, tmp_path):
    saved_file.parent.mkdir(parents=True, exist_ok=True)
    saved_file.write_text("[1]")
    result = evaluate.evaluate_skill(make_skill(tmp_path, "a"), output_path=tmp_path / "o")
    assert result["status"] == "error" and str(saved_file) in result["error"]


def _file(folder, data):
    path = folder / "given.json"
    path.write_text(json.dumps(data))
    return path


# --- Plans: their own settings, or --override -------------------------------------


def _report(folder):
    path = max(Path(folder).rglob("ranked-evaluation.json"), key=lambda p: p.stat().st_mtime)
    return json.loads(path.read_text(encoding="utf-8"))


def test_a_plan_runs_with_its_own_settings_unless_overridden(command, skills, tmp_path):
    command("evaluate plan skills/adder, skills/summer --name Sums")
    command("evaluate approve Sums")
    settings.set_value("judge_retries", "3")  # not the plan's
    out = command("evaluate rank Sums")
    assert "(plan Sums)" in out.splitlines()[0] and "--override" not in out.splitlines()[0]
    meta = _report(tmp_path)["meta"]
    assert "settings_override" not in meta and "judge_retries" not in meta.get("settings", {})

    out = command("evaluate rank Sums --override")
    assert "with your settings instead of the plan's (--override)" in out.splitlines()[0]
    meta = _report(tmp_path)["meta"]
    assert meta["settings_override"] is True
    assert meta["settings"]["judge_retries"] == {"value": 3, "source": "saved"}


def test_override_takes_a_config_file_too(command, skills, tmp_path):
    command("evaluate plan skills/adder, skills/summer --name Sums")
    command("evaluate approve Sums")
    (tmp_path / "mine.json").write_text(json.dumps({"judge_retries": 2}))
    command("evaluate rank Sums --override --config mine.json")
    meta = _report(tmp_path)["meta"]
    assert meta["settings"]["judge_retries"] == {"value": 2, "source": "--config"}


def test_override_runs_the_plans_own_tasks_and_records_the_plan(command, skills, tmp_path):
    """Only a plan runs its tasks (plans, da655ab): --override passes the plan, so its
    tasks run, and a tasks_path in the user's --config does not replace them."""
    command("evaluate plan skills/adder, skills/summer --name Sums")
    command("evaluate approve Sums")
    (tmp_path / "mine.json").write_text(json.dumps({"tasks_path": "elsewhere.json"}))
    out = command("evaluate rank Sums --override --config mine.json")
    assert "belongs to an evaluation plan" not in out and "not a usable task file" not in out
    report = _report(tmp_path)
    assert report["meta"]["plan_id"].startswith("plan-")
    assert report["meta"]["settings_override"] is True
    assert any(r["tests"] for r in report["skills"])  # the plan's tasks ran


def test_override_does_not_skip_approval(command, skills, tmp_path):
    """--override changes the settings, never whether the plan may run."""
    command("evaluate plan skills/adder, skills/summer --name Sums")  # a draft
    assert "is a draft, so its tasks are not run" in command("evaluate rank Sums --override")
    command("evaluate approve Sums")
    plan_json = next((tmp_path / "plans").rglob("plan.json"))  # the root fixture's folder
    data = json.loads(plan_json.read_text(encoding="utf-8"))
    data["skills"].pop()  # edited after approval
    plan_json.write_text(json.dumps(data), encoding="utf-8")
    assert "changed after it was approved" in command("evaluate rank Sums --override")


@pytest.mark.parametrize("extra", ["--config c.json", "--tasks t.json", "--override extra"])
def test_a_plan_still_refuses_anything_but_override(command, skills, extra):
    command("evaluate plan skills/adder, skills/summer --name Sums")
    command("evaluate approve Sums")
    assert "takes nothing else, but --override" in command(f"evaluate rank Sums {extra}")


# --- infra_retries (MET-50, #84) ---------------------------------------------------------


def test_infra_retries_is_a_setting_in_the_task_runs_menu(saved_file):
    ask = Asker("runs", "infra_retries", "0", settings.EXIT)
    settings.menu(ask)
    assert "infra_retries" in [c["value"] for c in ask.asked[1][1]]
    assert [c["value"] for c in ask.asked[2][1]] == [
        settings.DEFAULT, "0", "1", "2", "3", "5", settings.CUSTOM, settings.BACK]
    assert json.loads(saved_file.read_text()) == {"infra_retries": 0}
    assert shows(settings.show(), "infra_retries", "0", default="2")
    config, sources, _ = evaluate._config(None, None)
    assert config.infra_retries == 0 and sources == {"infra_retries": "saved"}


@pytest.mark.parametrize("value, why", [("6", "infra_retries must be an integer from 0 to 5"),
                                        ("-1", "infra_retries must be an integer from 0 to 5"),
                                        ("two", "infra_retries must be a whole number")])
def test_a_bad_infra_retries_is_refused(saved_file, value, why):
    with pytest.raises(settings.SettingsError, match=why):
        settings.set_value("infra_retries", value)
    assert not saved_file.exists()


def test_a_bad_infra_retries_in_a_config_file_says_why(tmp_path):
    """It was a plain ValueError, so evaluate gave no reason; now a ConfigError, as the
    other settings' are, naming the setting but not the value."""
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"infra_retries": 99}))
    result = evaluate.evaluate_skill(make_skill(tmp_path, "a"), config_path=path,
                                     output_path=tmp_path / "o")
    assert result["error"] == ("config_path is not a valid evaluation config: infra_retries "
                               "must be an integer from 0 to 5, got a number out of range")
