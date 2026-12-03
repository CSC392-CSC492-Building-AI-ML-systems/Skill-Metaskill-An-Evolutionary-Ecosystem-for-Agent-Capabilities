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
    assert check(folder, spec("must_not", values=["April 1"]), {"answer.md": "Due APRIL  1st"})[1] is False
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
