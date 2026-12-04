"""plan_checks.py: the check templates drafted plans are built from."""

import json
import shlex
import subprocess
import sys

import pytest

from metaskill.evaluate import plan_checks

INPUTS = {
    "notes.txt": "Dana reviews the draft by March 5.\n",
    "main.py": "import sys\nprint(sum(int(x) for x in sys.stdin.read().split()))\n",
}


def spec(kind, file="answer.md", values=(), **fields):
    return {"kind": kind, "file": file, "key": "", "values": list(values), "number": 0,
            "input": "", **fields}


def passes(built, folder):
    program, flag, code, *args = shlex.split(built.command)
    assert (program, flag) == ("python3", "-c")
    done = subprocess.run([sys.executable, flag, code, *args], cwd=folder, capture_output=True,
                          text=True, timeout=60)
    return done.returncode == 0


@pytest.fixture
def folder(tmp_path):
    for name, text in INPUTS.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def check(folder, drafted, written=None):
    """Whether the check fails with nothing written and passes once `written` is."""
    built = plan_checks.build(drafted, INPUTS, lambda name: bool(name) and "/" not in name)
    before = passes(built, folder)
    for name, text in (written or {}).items():
        (folder / name).write_text(text, encoding="utf-8")
    return before, passes(built, folder), built


@pytest.mark.parametrize("drafted, written", [
    (spec("facts", values=["Dana", "March 5 | Mar 5"]), {"answer.md": "- **dana** to review, mar 5"}),
    (spec("json_keys", "a.json", ["owner", "due"]), {"a.json": json.dumps([{"Owner": "Dana", "due": 5}])}),
    (spec("json_value", "a.json", ["dana"], key="owner"), {"a.json": json.dumps({"items": [{"owner": "Dana"}]})}),
    (spec("table_columns", values=["Owner", "Due"]), {"answer.md": "| Task | Owner | Due date |\n|---|---|---|\n"}),
    (spec("table_row", values=["Dana", "Mar 5"]), {"answer.md": "| review | Dana | Mar 5 |\n"}),
    (spec("headings", values=["Decisions", "Action items"]), {"answer.md": "## Decisions\n**Action items**\n"}),
    (spec("min_words", number=3), {"answer.md": "one two three"}),
    (spec("file_changed", "notes.txt"), {"notes.txt": "Dana reviews the draft by March 6.\n"}),
    (spec("run_output", "main.py", ["5"], input="2 3"), {"main.py": "print(5)\n"}),
])
def test_each_template_fails_on_nothing_and_passes_on_a_right_answer(folder, drafted, written):
    if drafted["kind"] == "run_output":  # the program exists already, and prints the wrong sum
        (folder / "main.py").write_text("print(0)\n", encoding="utf-8")
    before, after, _ = check(folder, drafted, written)
    assert (before, after) == (False, True)


@pytest.mark.parametrize("drafted, written", [
    (spec("must_not", values=["April 1"]), {"answer.md": "Due March 5."}),
    (spec("file_unchanged", "notes.txt"), {"answer.md": "done"}),
    (spec("max_words", number=5), {"answer.md": "short enough"}),
])
def test_guards_and_limits_pass_on_a_right_answer(folder, drafted, written):
    assert check(folder, drafted, written)[1] is True


def test_wrong_answers_fail(folder):
    assert check(folder, spec("facts", values=["Dana"]), {"answer.md": "Sam reviews"})[1] is False
    assert check(folder, spec("must_not", values=["April 1"]), {"answer.md": "Due APRIL  1, 2026"})[1] is False
    assert check(folder, spec("json_keys", "a.json", ["owner"]), {"a.json": "not json"})[1] is False
    assert check(folder, spec("max_words", number=2), {"answer.md": "three whole words"})[1] is False


def test_layout_checks_say_what_the_prompt_must_ask_for():
    built = plan_checks.build(spec("json_keys", "a.json", ["owner", "due"]), INPUTS, bool)
    assert built.requirement == "answer in JSON with the keys owner, due" and built.reads == "a.json"
    assert plan_checks.build(spec("facts", values=["Dana"]), INPUTS, bool).requirement == ""
    assert plan_checks.requirement_sentence([built.requirement], ["a.json"]) == (
        "Write your answer to a.json; answer in JSON with the keys owner, due.")


@pytest.mark.parametrize("drafted, why", [
    ({"kind": "shell"}, "kind must be one of"),
    (spec("facts", ""), "plain file name"),
    (spec("facts"), "at least one value"),
    (spec("facts", values=["x" * 300]), "1 to 200 characters"),
    (spec("facts", values=["a\x1bb"]), "control character"),
    (spec("file_changed", "answer.md"), "names an input file"),
    (spec("max_words", number=0), "number from 1"),
    (spec("json_value", "a.json", ["x"]), "needs a key"),
])
def test_a_check_filled_in_wrongly_is_refused_with_the_reason(drafted, why):
    with pytest.raises(plan_checks.CheckSpecError, match=why):
        plan_checks.build(drafted, INPUTS, bool)


def test_values_beyond_the_limit_are_dropped_not_the_check():
    built = plan_checks.build(spec("facts", values=[str(i) for i in range(20)]), INPUTS, bool)
    assert built.description.count(";") == plan_checks.MAX_VALUES - 1


def test_a_value_cannot_break_out_of_the_command(folder):
    # The values travel as one JSON argument, quoted for the shell: never as code.
    sneaky = spec("facts", values=["'; touch pwned; '", "$(touch pwned)"])
    before, after, _ = check(folder, sneaky, {"answer.md": "'; touch pwned; ' $(touch pwned)"})
    assert after is True and not (folder / "pwned").exists()


def test_a_fact_of_several_words_matches_in_any_order(folder):
    keep = spec("facts", values=["keep CSV export available"])
    assert check(folder, keep, {"answer.md": "The CSV export stays available; we keep it."})[1]
    assert not check(folder, keep, {"answer.md": "The CSV export is retired."})[1]


# --- matching as whole words (review of #121) ----------------------------------------------

ANSWER = "The meeting was on March 15 with Danaher. Total: 1200. Status: approved, not rejected."


@pytest.mark.parametrize("value", ["Q3", "東京", "Zoë", "120", "5", "Dana", "No"])
def test_a_value_not_in_the_answer_fails_however_short_or_written(folder, value):
    # Short, non-Latin and number values matched any answer, and 120 matched 1200.
    assert check(folder, spec("facts", values=[value]), {"answer.md": ANSWER})[1] is False


@pytest.mark.parametrize("value", ["1200", "March 15", "Danaher", "approved | ok"])
def test_a_value_in_the_answer_passes(folder, value):
    assert check(folder, spec("facts", values=[value]), {"answer.md": ANSWER})[1] is True


def test_text_without_spaces_between_words_matches_as_text(folder):
    assert check(folder, spec("facts", values=["東京"]), {"answer.md": "会議は東京都で"})[1] is True


def test_must_not_looks_for_the_phrase_itself(folder):
    # Its words in another order are not the phrase: "approved, not rejected" is not "not approved".
    assert check(folder, spec("must_not", values=["not approved"]), {"answer.md": ANSWER})[1] is True
    assert check(folder, spec("must_not", values=["not rejected"]), {"answer.md": ANSWER})[1] is False


def test_prose_with_commas_is_not_a_table(folder):
    prose = {"answer.md": "Owner, Due and Task are listed below, in order, for Dana, Mar 5.\n"}
    assert check(folder, spec("table_columns", values=["Owner", "Due"]), prose)[1] is False
    assert check(folder, spec("table_row", values=["Dana", "Mar 5"]), prose)[1] is False


def test_a_csv_file_is_a_table(folder):
    csv = {"tasks.csv": "task,owner,due\nreview,Dana,Mar 5\n"}
    assert check(folder, spec("table_row", "tasks.csv", ["Dana", "Mar 5"]), csv)[1] is True


def test_run_output_names_the_program_the_agent_writes():
    written = plan_checks.build(spec("run_output", "solution.py", ["5"]), INPUTS, bool)
    fixed = plan_checks.build(spec("run_output", "main.py", ["5"]), INPUTS, bool)
    assert written.reads == "solution.py" and fixed.reads == ""  # main.py is an input


# A value of several words: close together in any order, not scattered (review of main, 3 Dec 2026).
@pytest.mark.parametrize("values, text, expected", [
    (["March 5 | Mar 5"], "Due March 15. Covers 5 items.", False),
    (["Dana Smith"], "Dana Lee and Bob Smith", False),
    (["March 5 | Mar 5"], "Due: March 5", True),
    (["Dana Smith"], "Dana  Smith", True),
    (["Dana Smith"], "Smith, Dana", True),
    (["Dana Smith"], "Dana R. Smith owns it", True),
    (["March 5"], "on 5 March", True),
])
def test_a_value_of_several_words_matches_only_when_its_words_are_close(
        folder, values, text, expected):
    _, after, _ = check(folder, spec("facts", values=values), {"answer.md": text})
    assert after is expected
