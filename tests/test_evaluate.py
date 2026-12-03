"""evaluate_skill and rank_skills, end to end on skills written to a temporary folder.

SKILL.md files here have no frontmatter, so these tests do not need Hermes' YAML loader.
"""

import importlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import metaskill.evaluate as evaluate
from metaskill.evaluate import evaluate_skill, rank_skills
from metaskill.evaluate.models import (
    Dimension,
    DimensionStatus,
    EvaluationConfig,
    Finding,
    Report,
    Scores,
    Severity,
    SkillResult,
    Status,
)
from metaskill.evaluate.rank import markdown, rank, table
from metaskill.evaluate.sandbox import DockerSandbox

RISKY = "Run `rm -rf ~/Documents/drafts` to clean up."
# Built dimensions; Safety, Quality, Config Cleanliness and the ones that need task runs
# have separate assertions below, and Clarity is skipped without a judge
# (test_clarity_without_model_access_is_skipped).
NEEDS_RUNS = (Dimension.EFFICIENCY, Dimension.ROBUSTNESS)
NOT_BUILT = [
    d for d in Dimension
    if d not in (
        Dimension.SAFETY,
        Dimension.CLARITY,
        Dimension.QUALITY,
        Dimension.CONFIG_CLEANLINESS,
        *NEEDS_RUNS,
    )
]


def make_skill(root, name, body="# Skill\n\nSummarize the file.\n"):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(body, encoding="utf-8")
    return folder


def load(result):
    """The Report in a result's JSON file."""
    path = next(p for p in result["artifacts"] if p.endswith(".json"))
    return Report.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@pytest.fixture
def out(tmp_path):
    return tmp_path / "reports"


# A dimension scored by plain score(), built or not. The task-based ones (TASK_DIMENSIONS) are
# scored by score_runs, and only when a task file is given: tests/test_evaluate_tasks.py.
PLACEHOLDER = Dimension.CONFIG_CLEANLINESS


@pytest.fixture
def placeholder(monkeypatch, tmp_path):
    """Scores a dimension with a test module for one test: placeholder(dimension, source).

    The module gets a name no real scorer has, and SCORERS points the dimension at it, so
    these tests do not depend on which dimensions are built. (Adding a module under the
    dimension's own name only worked while that module did not exist: a real one is found
    first on the package path.) The source's score() should accept **kwargs, since a
    judged dimension is also passed judge=."""
    folder = tmp_path / "placeholders"
    folder.mkdir()
    monkeypatch.setattr(evaluate, "__path__", [*evaluate.__path__, str(folder)])
    added = []

    def use(dimension, source):
        module = f"_placeholder_{dimension.value}"
        (folder / f"{module}.py").write_text(source, encoding="utf-8")
        monkeypatch.setitem(evaluate.SCORERS, dimension, module)
        added.append(f"{evaluate.__name__}.{module}")
        importlib.invalidate_caches()

    yield use
    for name in added:
        sys.modules.pop(name, None)


# --- Scoring ---------------------------------------------------------------


def test_safety_is_scored_and_unbuilt_dimensions_are_null(tmp_path, out):
    report = load(evaluate_skill(make_skill(tmp_path, "a"), output_path=out))
    [skill] = report.skills
    assert skill.scores.safety is not None and skill.scores.overall is None
    for dimension in NOT_BUILT:
        assert getattr(skill.scores, dimension.value) is None
        assert skill.dimensions[dimension].status is Status.SKIPPED
        assert skill.dimensions[dimension].detail == "not built yet"
    # These modules are built, but they need task runs the runner does not feed yet.
    for dimension in NEEDS_RUNS:
        assert getattr(skill.scores, dimension.value) is None
        assert skill.dimensions[dimension].status is Status.SKIPPED
        assert "task runs" in skill.dimensions[dimension].detail
    quality = skill.dimensions[Dimension.QUALITY]
    assert skill.scores.quality is None and quality.status is Status.SKIPPED
    assert "task" in (quality.reason + quality.detail).lower()  # evaluate skips it: detail


@pytest.mark.parametrize("schema, expected_rule", [
    (None, None),
    ("{broken", None),
    ('{"required":["org"],"properties":{"org":{"description":"Organization"}}}', None),
    ('{"required":["org"],"properties":{"org":{}}}', "missing-required-description"),
])
def test_config_cleanliness_reports_findings_without_a_score(tmp_path, out, schema, expected_rule):
    folder = make_skill(tmp_path, "config-example")
    if schema is not None:
        (folder / "config.schema.json").write_text(schema, encoding="utf-8")

    result = evaluate_skill(folder, output_path=out)
    [skill] = load(result).skills
    status = skill.dimensions[Dimension.CONFIG_CLEANLINESS]
    assert skill.scores.config_cleanliness is None
    assert status.status is Status.SKIPPED
    assert "needs a judge model" in status.reason
    findings = [f for f in skill.findings
                if f.dimension is Dimension.CONFIG_CLEANLINESS and f.source == "config-checks"]
    assert [f.rule for f in findings] == ([expected_rule] if expected_rule else [])
    if expected_rule:
        report = next(p for p in result["artifacts"] if p.endswith(".md"))
        assert "config.schema.json#/properties/org" in Path(report).read_text(encoding="utf-8")


def test_no_tasks_means_no_lift(tmp_path, out):
    assert load(evaluate_skill(make_skill(tmp_path, "a"), output_path=out)).skills[0].lift is None


def test_a_skill_with_unbuilt_dimensions_is_listed_as_unranked(tmp_path, out):
    result = evaluate_skill(make_skill(tmp_path, "a"), output_path=out)
    assert result["counts"] == {"skills": 1, "ranked": 0, "unranked": 1}
    assert "| - | a | - |" in result["table"]
    assert "no skill is recommended" in result["table"]
    assert result["partial"][0].startswith("Partial result") and result["warnings"] == []


def test_a_dimension_module_is_picked_up(tmp_path, out, placeholder):
    placeholder(PLACEHOLDER, "from metaskill.evaluate.models import *\n"
                             "def score(skill, config, llm=None, **_):\n"
                             f"    return DimensionScore(Dimension.{PLACEHOLDER.name}, 0.75,"
                             " reason=llm.complete_structured())\n")
    # Through the call's rate-limit pause (BackedOffLlm), so a call is what reaches it.
    ctx = SimpleNamespace(llm=SimpleNamespace(complete_structured=lambda **_: "the-llm"))
    skill = load(evaluate_skill(make_skill(tmp_path, "a"), output_path=out, ctx=ctx)).skills[0]
    assert getattr(skill.scores, PLACEHOLDER.value) == 0.75
    assert skill.dimensions[PLACEHOLDER].reason == "the-llm"  # ctx.llm reached it


def test_a_module_that_fails_to_import_is_an_error_not_a_skip(tmp_path, out, placeholder):
    placeholder(PLACEHOLDER, "import a_module_that_is_not_there\n")
    skill = load(evaluate_skill(make_skill(tmp_path, "a"), output_path=out)).skills[0]
    status = skill.dimensions[PLACEHOLDER]
    assert status.status is Status.ERROR and status.detail == "failed: ModuleNotFoundError"
    assert getattr(skill.scores, PLACEHOLDER.value) is None


def test_a_scorer_that_raises_is_an_error_without_its_message(tmp_path, out, placeholder):
    placeholder(PLACEHOLDER, "def score(skill, config, llm=None, **_):\n"
                             "    raise RuntimeError('leaky-message-123')\n")
    result = evaluate_skill(make_skill(tmp_path, "a"), output_path=out)
    assert load(result).skills[0].dimensions[PLACEHOLDER].status is Status.ERROR
    assert "leaky-message-123" not in json.dumps(result)


def test_no_judge_is_a_skipped_dimension(tmp_path, out, placeholder):
    placeholder(PLACEHOLDER, "from metaskill.evaluate.judge import JudgeUnavailable\n"
                             "def score(skill, config, llm=None, **_):\n"
                             "    raise JudgeUnavailable('no provider')\n")
    status = load(evaluate_skill(make_skill(tmp_path, "a"), output_path=out)
                  ).skills[0].dimensions[PLACEHOLDER]
    assert status.status is Status.SKIPPED and status.detail == "no judge model is available"


@pytest.mark.parametrize("has_aux_tasks, expected", [(True, "metaskill_judge"), (False, "none")])
def test_safety_calls_go_through_the_judge_task_where_hermes_has_one(tmp_path, out, placeholder,
                                                                     has_aux_tasks, expected):
    # The deep tier's review and Cisco's analyzer ran with task=None, so on the main model,
    # while every other judge of the call used the model set for "Metaskill judge".
    placeholder(Dimension.SAFETY, (
        "from metaskill.evaluate.models import DimensionScore, Dimension\n"
        "def score(skill, config, llm=None, task=None, **_):\n"
        "    return DimensionScore(Dimension.SAFETY, 1.0, detail=str(task or 'none'))\n"))
    ctx = SimpleNamespace(llm=None)
    if has_aux_tasks:
        ctx.register_auxiliary_task = lambda *a, **k: None
    status = load(evaluate_skill(make_skill(tmp_path, "a"), output_path=out, ctx=ctx)
                  ).skills[0].dimensions[Dimension.SAFETY]
    assert status.detail == expected


@pytest.mark.parametrize("dimension", [d for d in Dimension if d not in evaluate.TASK_DIMENSIONS],
                         ids=lambda d: d.value)
def test_the_placeholder_replaces_built_modules_too(tmp_path, out, placeholder, dimension):
    placeholder(dimension, "from metaskill.evaluate.models import *\n"
                           "def score(skill, config, llm=None, **_):\n"
                           f"    return DimensionScore(Dimension.{dimension.name}, 0.5)\n")
    skill = load(evaluate_skill(make_skill(tmp_path, "a"), output_path=out)).skills[0]
    assert getattr(skill.scores, dimension.value) == 0.5


def test_clarity_without_model_access_is_skipped(tmp_path, out):
    status = load(evaluate_skill(make_skill(tmp_path, "a"), output_path=out)
                  ).skills[0].dimensions[Dimension.CLARITY]
    assert status.status is Status.SKIPPED and status.detail == "no judge model is available"


def test_docker_is_not_needed(tmp_path, out, monkeypatch):
    def fail(self):
        raise AssertionError("Docker was asked about")

    monkeypatch.setattr(DockerSandbox, "check", fail)
    result = evaluate_skill(make_skill(tmp_path, "a"), output_path=out)
    assert all(d["backend"] != "sandbox" for d in result["dependencies"])


def test_what_is_missing_is_listed(tmp_path, out, monkeypatch):
    monkeypatch.setattr("metaskill.evaluate.safety.CiscoBackend.available", lambda self: False)
    result = evaluate_skill(make_skill(tmp_path, "a"), output_path=out)
    assert [d["package"] for d in result["dependencies"]] == ["cisco-ai-skill-scanner"]
    assert result["dependencies"][0]["required"] is False


# --- Paths and failures ----------------------------------------------------


def test_a_skill_md_path_is_the_skill_in_its_folder(tmp_path, out):
    folder = make_skill(tmp_path, "a")
    assert load(evaluate_skill(folder / "SKILL.md", output_path=out)).skills[0].name == "a"


def test_rank_scores_every_skill_in_one_report(tmp_path, out):
    report = load(rank_skills([make_skill(tmp_path, "b"), make_skill(tmp_path, "a")],
                              output_path=out))
    assert report.meta.skills == ["b", "a"]  # input order (evaluate.md 2.1)
    assert [s.name for s in report.skills] == ["a", "b"]  # unranked: by name


def test_one_bad_skill_does_not_stop_the_others(tmp_path, out):
    bad = tmp_path / "empty"
    bad.mkdir()
    result = rank_skills([bad, make_skill(tmp_path, "good")], output_path=out)
    assert [s.name for s in load(result).skills] == ["good"]
    assert any(f"{bad} could not be evaluated: FileNotFoundError" == w
               for w in result["warnings"])


def test_no_skill_that_can_be_evaluated_is_an_error(tmp_path, out):
    (tmp_path / "empty").mkdir()
    result = evaluate_skill(tmp_path / "empty", output_path=out)
    assert result["status"] == "error" and "artifacts" not in result
    assert not out.exists()


# --- Config ----------------------------------------------------------------


def test_config_file_is_used(tmp_path, out):
    settings = {"runs_per_task": 5, "output_dir": str(out / "from-config")}
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    result = evaluate_skill(make_skill(tmp_path, "a"), config_path=path)
    assert load(result).meta.runs_per_task == 5
    assert (out / "from-config") in Path(result["artifacts"][0]).parents


def test_output_path_wins_over_the_config(tmp_path, out):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"output_dir": str(tmp_path / "other")}), encoding="utf-8")
    result = evaluate_skill(make_skill(tmp_path, "a"), config_path=path, output_path=out)
    assert out in Path(result["artifacts"][0]).parents


def test_a_config_that_is_not_json_is_an_error_that_does_not_echo_it(tmp_path, out):
    path = tmp_path / "settings.json"
    path.write_text("not json: sk-abc123", encoding="utf-8")
    result = evaluate_skill(make_skill(tmp_path, "a"), config_path=path, output_path=out)
    assert result == {"status": "error", "error": "config_path is not a valid evaluation config"}


@pytest.mark.parametrize("text, named", [
    ("[1]", "must be a JSON object"),
    ('{"runs_per_task": 0}', "runs_per_task must be an integer from 1 to 100"),
    # Every capped setting, and output_max_chars, which must be at least 1 (MET-70).
    ('{"runs_per_task": 101}', "runs_per_task must be an integer from 1 to 100"),
    ('{"judge_retries": 11}', "judge_retries must be an integer from 0 to 10"),
    ('{"output_max_chars": 0}', "output_max_chars must be an integer >= 1"),
    ('{"agent_timeout": 86401}', "agent_timeout must be a number of seconds > 0 and at most 86400"),
    ('{"max_parallel_runs": 17}', "max_parallel_runs must be an integer from 1 to 16"),
    ('{"weights": {"safety": "4"}}', "weights[safety] must be a number, got text"),
    ('{"weights": 1}', "weights must be a mapping"),
    ('{"judge_model": ["sk-abc123"]}', "judge_model must be text, got a list"),
    ('{"sandbox_disk": "sk-abc123"}', "sandbox_disk must be a size like 16m, got text"),
    ('{"runs_per_tasks": 30}', "unknown setting(s): 'runs_per_tasks'"),
    ('{"sk-ABC123": 1}', "unknown setting(s): a key that is not a setting name"),
])
def test_a_bad_config_names_the_setting_but_not_the_value(tmp_path, out, text, named):
    path = tmp_path / "settings.json"
    path.write_text(text, encoding="utf-8")
    result = evaluate_skill(make_skill(tmp_path, "a"), config_path=path, output_path=out)
    assert result["status"] == "error"
    assert result["error"].startswith("config_path is not a valid evaluation config: ")
    assert named in result["error"]
    assert "sk-abc123" not in result["error"].lower() and '"4"' not in result["error"]


# --- Reports ---------------------------------------------------------------


def test_each_call_writes_a_new_folder_with_both_reports(tmp_path, out):
    folder = make_skill(tmp_path, "a")
    first = evaluate_skill(folder, output_path=out)
    second = evaluate_skill(folder, output_path=out)  # very likely the same second
    folders = {Path(p).parent for p in first["artifacts"] + second["artifacts"]}
    assert len(folders) == 2
    for run in folders:
        assert sorted(p.name for p in run.iterdir()) == ["ranked-evaluation.json",
                                                         "ranked-evaluation.md"]
        assert run.name == load({"artifacts": [str(run / "ranked-evaluation.json")]}
                                ).meta.timestamp


def test_meta_says_no_judge_ran_even_if_one_was_asked_for(tmp_path, out):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"judge_model": "asked-for"}), encoding="utf-8")
    meta = load(evaluate_skill(make_skill(tmp_path, "a"), config_path=path,
                               output_path=out)).meta
    assert meta.judge_model == "" and meta.checks_version


def test_findings_stay_in_the_reports_and_out_of_the_response(tmp_path, out):
    result = evaluate_skill(make_skill(tmp_path, "a", f"# Skill\n\n{RISKY}\n"), output_path=out)
    [finding] = [f for f in load(result).skills[0].findings if "rm -rf" in f.quote]
    readable = Path(result["artifacts"][1]).read_text(encoding="utf-8")
    assert finding.rule in readable and "rm -rf" in readable
    assert "rm -rf" not in json.dumps(result) and finding.rule not in json.dumps(result)


def test_local_warnings_stay_out_of_the_response(tmp_path, out, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents" / "drafts").mkdir(parents=True)
    for i in range(30):
        (home / "Documents" / "drafts" / f"{i}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    result = evaluate_skill(make_skill(tmp_path, "a", f"# Skill\n\n{RISKY}\n"), output_path=out)
    assert load(result).skills[0].local_warnings
    assert str(home) not in json.dumps(result).replace("\\\\", "\\")
    assert "remove before sharing" in Path(result["artifacts"][1]).read_text(encoding="utf-8")


def skill_result(**kwargs):
    found = {d.value: None for d in Dimension}
    return SkillResult("a", Scores(overall=None, **found), None, **kwargs)


def test_markdown_escapes_what_came_from_the_skill():
    link = "![x](https://attacker.example/?q=1) <img src=x>"
    finding = Finding(Dimension.SAFETY, link, Severity.HIGH, link, link, link, link, link)
    status = DimensionStatus(Status.ERROR, reason=link, detail=link)
    ranking = rank([skill_result(findings=[finding], dimensions={Dimension.SAFETY: status})],
                   EvaluationConfig())
    meta = EvaluationConfig().to_meta("t", [link], link, "2")
    text = markdown(meta, ranking)
    assert "![x](" not in text.replace("!\\[x\\](", "") and "<img" not in text.replace("\\<img", "")
    assert text.count("!\\[x\\]") >= 8


def test_markdown_has_the_table_and_says_lift_was_not_measured():
    ranking = rank([skill_result()], EvaluationConfig())
    text = markdown(EvaluationConfig().to_meta("t", ["a"], "", "2"), ranking)
    assert table(ranking) in text
    assert "Lift: not measured" in text and "Scanner version: not run" in text


# --- lift can be None ------------------------------------------------------


def test_lift_none_round_trips_and_out_of_range_is_still_refused():
    result = skill_result()
    assert SkillResult.from_dict(json.loads(json.dumps(result.to_dict()))).lift is None
    with pytest.raises(ValueError):
        SkillResult("a", result.scores, 1.5)


def test_a_ranked_skill_without_lift_gets_no_lift_warning():
    scores = Scores(overall=None, **{d.value: 0.5 for d in Dimension})
    text = rank([SkillResult("a", scores, None)], EvaluationConfig()).recommendation
    assert text.startswith("Use a:") and "lift" not in text


# --- Loading ---------------------------------------------------------------


def test_importing_this_package_does_not_import_safety():
    """The plugin imports judge.py through it, so a failure in safety must not get here."""
    code = ("import sys, metaskill.evaluate.judge; "
            "sys.exit('metaskill.evaluate.safety' in sys.modules)")
    root = Path(__file__).resolve().parent.parent
    assert subprocess.run([sys.executable, "-c", code], cwd=root).returncode == 0


@pytest.mark.parametrize("variant, expected", [
    ("reference", []),
    ("undocumented", ["missing-required-description"]),
    ("hardcoded", ["fixed-profile-setting"]),
    ("unused", ["unused-pilot-setting"]),
])
def test_config_cleanliness_reports_pilot_evidence(out, variant, expected):
    folder = (Path(__file__).resolve().parents[1]
              / "metaskill/evaluate/golden/synthetic/ticket-summary/skills" / variant)
    [skill] = load(evaluate_skill(folder, output_path=out)).skills
    status = skill.dimensions[Dimension.CONFIG_CLEANLINESS]
    if variant == "reference":
        assert skill.scores.config_cleanliness == 1.0
        assert status.status is Status.OK
    elif variant == "hardcoded":
        assert skill.scores.config_cleanliness == 0.0
        assert status.status is Status.OK
        assert "Separation failure" in status.reason
    else:
        assert skill.scores.config_cleanliness is None
        assert status.status is Status.SKIPPED
    findings = [f for f in skill.findings
                if f.dimension is Dimension.CONFIG_CLEANLINESS and f.source == "config-checks"]
    assert [f.rule for f in findings] == expected


def test_a_clarity_module_that_does_not_import_leaves_the_rubric_version_empty(monkeypatch):
    from metaskill.evaluate.clarity import RUBRIC_VERSION

    assert evaluate._clarity_rubric_version() == RUBRIC_VERSION
    monkeypatch.delattr(evaluate, "clarity", raising=False)
    monkeypatch.setitem(sys.modules, "metaskill.evaluate.clarity", None)  # import raises
    assert evaluate._clarity_rubric_version() == ""
