import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import schemas  # noqa: E402
import tools  # noqa: E402


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    """A cwd containing the paths the tests refer to, since run() checks they exist."""
    for directory in ("skills/gcp", "out/t", "x"):
        (tmp_path / directory).mkdir(parents=True)
    (tmp_path / "c.json").write_text("{}")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def fake_pipelines(monkeypatch):
    """Install stand-in pipelines so routing can be tested before they exist."""
    calls = {}

    def generalize_skill(skill_path, output_path):
        calls["generalize"] = (skill_path, output_path)
        return {"artifacts": [output_path], "counts": {"findings": 2}}

    def personalize_skill(skill_path, config_path, output_path):
        calls["personalize"] = (skill_path, config_path, output_path)
        return {"artifacts": [output_path], "counts": {"substitutions": 3}}

    for name, func in (("generalize", generalize_skill), ("personalize", personalize_skill)):
        module = types.ModuleType(f"metaskill.{name}")
        setattr(module, f"{name}_skill", func)
        monkeypatch.setitem(sys.modules, f"metaskill.{name}", module)
    return calls


def test_schema_requires_the_operation():
    # Only the operation: settings takes no skill, and run() still refuses the others
    # without one (test_missing_skill_path_rejected).
    params = schemas.METASKILL["parameters"]
    assert params["required"] == ["operation"]
    assert params["properties"]["operation"]["enum"] == [
        "generalize", "personalize", "evaluate", "rank", "settings"]


def test_schema_stays_small():
    # Sent to the model every turn; guard against it growing unnoticed.
    # Guidance belongs in skills/guide/SKILL.md, not here.
    assert len(json.dumps(schemas.METASKILL)) < 700


def test_generalize_routes_with_default_output(fake_pipelines):
    result = json.loads(tools.metaskill({"operation": "generalize", "skill_path": "skills/gcp"}))
    expected_output = os.path.join("metaskill-output", "gcp-template")
    assert fake_pipelines["generalize"] == ("skills/gcp", expected_output)
    assert result["success"] is True
    assert result["status"] == "ok"
    assert result["counts"] == {"findings": 2}
    assert result["unresolved"] == [] and result["warnings"] == []


def test_a_list_of_one_skill_gets_the_default_output(fake_pipelines):
    result = json.loads(tools.metaskill({"operation": "generalize", "skill_path": ["skills/gcp"]}))
    assert result["success"] is True
    assert fake_pipelines["generalize"] == ("skills/gcp", os.path.join("metaskill-output", "gcp-template"))


def test_default_output_uses_directory_name_for_skill_md():
    path = tools.default_output_path("generalize", os.path.join("skills", "gcp", "SKILL.md"))
    assert path == os.path.join("metaskill-output", "gcp-template")


def test_personalize_routes_config(fake_pipelines):
    args = {"operation": "personalize", "skill_path": "out/t", "config_path": "c.json", "output_path": "o"}
    result = json.loads(tools.metaskill(args))
    assert fake_pipelines["personalize"] == ("out/t", "c.json", "o")
    assert result["operation"] == "personalize"


def test_personalize_requires_config(fake_pipelines):
    result = json.loads(tools.metaskill({"operation": "personalize", "skill_path": "out/t"}))
    assert result["success"] is False
    assert "config_path" in result["error"]
    assert "personalize" not in fake_pipelines


def test_unknown_operation_rejected():
    result = json.loads(tools.metaskill({"operation": "merge", "skill_path": "x"}))
    assert result["success"] is False


def test_skill_name_instead_of_path_tells_model_to_resolve(fake_pipelines):
    result = json.loads(tools.metaskill({"operation": "generalize", "skill_path": "gcp-file-transfer"}))
    assert result["success"] is False
    assert "find the skill's directory" in result["error"]
    assert "generalize" not in fake_pipelines


def test_missing_config_file_rejected(fake_pipelines):
    args = {"operation": "personalize", "skill_path": "out/t", "config_path": "nope.json"}
    result = json.loads(tools.metaskill(args))
    assert result["success"] is False
    assert "config_path" in result["error"]


def test_schema_points_to_guide_skill():
    assert "metaskill:guide" in schemas.METASKILL["description"]
    # The guide is loaded only if the model chooses it, so this rule stays in the schema.
    assert "never detected values" in schemas.METASKILL["description"]
    description = schemas.METASKILL["parameters"]["properties"]["skill_path"]["description"]
    assert "not a name" in description


def test_missing_skill_path_rejected():
    result = json.loads(tools.metaskill({"operation": "generalize"}))
    assert result["success"] is False


def test_not_implemented_pipeline_reports_error(monkeypatch):
    monkeypatch.delitem(sys.modules, "metaskill.generalize", raising=False)
    monkeypatch.setattr(tools, "_load_entry_point", lambda operation: None)
    result = json.loads(tools.metaskill({"operation": "generalize", "skill_path": "x"}))
    assert result["success"] is False
    assert "not implemented" in result["error"]


def test_pipeline_exception_does_not_leak_message(monkeypatch):
    def boom(skill_path, output_path):
        raise ValueError("secret-value-123")

    monkeypatch.setattr(tools, "_load_entry_point", lambda operation: boom)
    raw = tools.metaskill({"operation": "generalize", "skill_path": "x"})
    assert "secret-value-123" not in raw
    assert json.loads(raw)["success"] is False


def test_pipeline_cannot_override_operation(monkeypatch):
    monkeypatch.setattr(
        tools, "_load_entry_point", lambda operation: lambda skill_path, output_path: {"operation": "other"}
    )
    result = json.loads(tools.metaskill({"operation": "generalize", "skill_path": "x"}))
    assert result["operation"] == "generalize"


@pytest.mark.parametrize("bad_args", [None, "not a dict", ["generalize"], 42])
def test_handler_never_raises_on_malformed_args(bad_args):
    result = json.loads(tools.metaskill(bad_args))
    assert result["success"] is False


def test_handler_never_raises_on_unexpected_failure(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("leaky-message-123")

    monkeypatch.setattr(tools, "run", boom)
    raw = tools.metaskill({"operation": "generalize", "skill_path": "x"})
    assert "leaky-message-123" not in raw
    assert json.loads(raw)["success"] is False


@pytest.fixture
def fake_evaluate(monkeypatch):
    """Stand-ins for evaluate_skill and rank_skills, recording how they were called."""
    import metaskill.evaluate as evaluate_pkg

    calls = {}

    def pipeline(operation):
        def run(target, **kwargs):
            calls[operation] = (target, kwargs)
            return {"artifacts": ["report.json"], "counts": {"skills": 1}}
        return run

    monkeypatch.setattr(evaluate_pkg, "evaluate_skill", pipeline("evaluate"))
    monkeypatch.setattr(evaluate_pkg, "rank_skills", pipeline("rank"))
    return calls


def test_evaluate_routes_with_ctx_and_no_default_output(fake_evaluate):
    ctx = object()
    result = json.loads(tools.metaskill({"operation": "evaluate", "skill_path": "skills/gcp"},
                                        ctx=ctx))
    assert fake_evaluate["evaluate"] == (
        "skills/gcp", {"config_path": None, "output_path": None, "tasks_path": None, "ctx": ctx})
    assert result["success"] is True and result["operation"] == "evaluate"


def test_rank_splits_a_comma_separated_list(fake_evaluate):
    tools.metaskill({"operation": "rank", "skill_path": "skills/gcp, x"})
    assert fake_evaluate["rank"][0] == ["skills/gcp", "x"]


def test_rank_keeps_a_path_with_a_comma_whole(fake_evaluate, workspace):
    (workspace / "a,b").mkdir()
    tools.metaskill({"operation": "rank", "skill_path": "a,b"})
    assert fake_evaluate["rank"][0] == ["a,b"]


def test_evaluate_does_not_split_a_list(fake_evaluate):
    result = json.loads(tools.metaskill({"operation": "evaluate", "skill_path": "x,skills/gcp"}))
    assert result["success"] is False and "evaluate" not in fake_evaluate


def test_rank_names_the_skill_it_cannot_find(fake_evaluate):
    result = json.loads(tools.metaskill({"operation": "rank", "skill_path": "x, gcp"}))
    assert result["success"] is False and "rank" not in fake_evaluate
    assert "gcp" in result["error"] and "find the skill's directory" in result["error"]


@pytest.mark.parametrize("operation", ["evaluate", "rank"])
@pytest.mark.parametrize("skill_path", [None, ""])
def test_evaluation_without_skills_tells_the_agent_to_ask(fake_evaluate, operation, skill_path):
    result = json.loads(tools.metaskill({"operation": operation, "skill_path": skill_path}))
    assert result["success"] is False and "ask the user" in result["error"]


def test_rank_with_only_commas_has_no_skills(fake_evaluate):
    result = json.loads(tools.metaskill({"operation": "rank", "skill_path": " , "}))
    assert result["success"] is False and "ask the user" in result["error"]


def test_evaluate_takes_an_optional_config(fake_evaluate):
    tools.metaskill({"operation": "evaluate", "skill_path": "x", "config_path": "c.json"})
    assert fake_evaluate["evaluate"][1]["config_path"] == "c.json"
    result = json.loads(tools.metaskill(
        {"operation": "evaluate", "skill_path": "x", "config_path": "nope.json"}))
    assert result["success"] is False and "config_path" in result["error"]


def test_a_failed_evaluation_is_not_a_success(monkeypatch):
    import metaskill.evaluate as evaluate_pkg

    module = types.ModuleType("metaskill.evaluate")
    module.evaluate_skill = lambda target, **kwargs: {"status": "error", "error": "no skill"}
    monkeypatch.setattr(evaluate_pkg, "evaluate_skill", module.evaluate_skill)
    result = json.loads(tools.metaskill({"operation": "evaluate", "skill_path": "x"}))
    assert result["success"] is False and result["error"] == "no skill"


def test_evaluate_and_rank_end_to_end(workspace):
    (workspace / "x" / "SKILL.md").write_text("# Skill\n", encoding="utf-8")
    args = {"operation": "rank", "skill_path": "x", "output_path": "out/reports"}
    result = json.loads(tools.metaskill(args, ctx=object(), task_id="ignored"))
    assert result["success"] is True and result["counts"]["unranked"] == 1
    assert all(os.path.exists(path) for path in result["artifacts"])


class FakeCtx:
    def __init__(self, accepts=True):
        self.injected = []
        self.accepts = accepts

    def inject_message(self, content, role="user", **kwargs):
        self.injected.append(content)
        return self.accepts


def test_command_forwards_other_requests_and_says_so():
    ctx = FakeCtx()
    out = tools.make_command_handler(ctx)("compare my skills")
    assert ctx.injected == ["Use the metaskill tool to: compare my skills"]
    assert "sent to the agent" in out


def test_command_without_args_shows_usage():
    ctx = FakeCtx()
    out = tools.make_command_handler(ctx)("   ")
    assert "Usage:" in out
    assert ctx.injected == []


def test_command_reports_when_message_not_accepted():
    out = tools.make_command_handler(FakeCtx(accepts=False))("compare my skills")
    assert "could not send" in out and "allow_gateway_injection" in out and "Usage:" in out


def test_command_runs_a_path_itself_and_prints_the_result(fake_evaluate):
    ctx = FakeCtx()
    out = tools.make_command_handler(ctx)("evaluate skills/gcp")
    assert ctx.injected == []
    assert fake_evaluate["evaluate"] == (
        "skills/gcp", {"config_path": None, "output_path": None, "tasks_path": None, "ctx": ctx})
    assert "report.json" in out


def test_command_splits_a_rank_list_and_reads_config(fake_evaluate):
    tools.make_command_handler(FakeCtx())('evaluate rank x, "skills/gcp" --config c.json')
    target, kwargs = fake_evaluate["rank"]
    assert target == ["x", "skills/gcp"] and kwargs["config_path"] == "c.json"


@pytest.mark.parametrize("request_text", ["evaluate my skills", 'evaluate "my skills"'])
def test_command_takes_a_path_with_spaces(fake_evaluate, workspace, request_text):
    (workspace / "my skills").mkdir()
    tools.make_command_handler(FakeCtx())(request_text)
    assert fake_evaluate["evaluate"][0] == "my skills"


@pytest.fixture
def installed(monkeypatch, workspace):
    """Two installed skills in different categories, and one name they share."""
    folders = {}
    for category, name, also in (("devops", "deploy", "ship"), ("web", "crawl", "ship")):
        folder = workspace / "home" / category / name
        folder.mkdir(parents=True)
        folders[name] = str(folder)
        names = {name, f"{category}/{name}", also}
        folders.setdefault("all", []).append((str(folder), f"{category}/{name}", names))
    monkeypatch.setattr(tools, "_installed_skills", lambda: folders["all"])
    return folders


@pytest.mark.parametrize("name", ["deploy", "DEPLOY", "devops/deploy", "devops\\deploy"])
def test_command_finds_an_installed_skill_by_name(fake_evaluate, installed, name):
    ctx = FakeCtx()
    out = tools.make_command_handler(ctx)(f"evaluate {name}")
    assert fake_evaluate["evaluate"][0] == installed["deploy"]
    assert ctx.injected == [] and "report.json" in out


def test_command_ranks_a_mix_of_names_and_paths(fake_evaluate, installed):
    tools.make_command_handler(FakeCtx())("evaluate rank deploy, skills/gcp, web/crawl")
    assert fake_evaluate["rank"][0] == [installed["deploy"], "skills/gcp", installed["crawl"]]


def test_a_path_wins_over_a_name(fake_evaluate, installed, workspace):
    (workspace / "deploy").mkdir()
    tools.make_command_handler(FakeCtx())("evaluate deploy")
    assert fake_evaluate["evaluate"][0] == "deploy"


def test_a_name_with_several_skills_lists_them_and_runs_nothing(fake_evaluate, installed):
    ctx = FakeCtx()
    out = tools.make_command_handler(ctx)("evaluate ship")
    assert "ship matches 2 skills: devops/deploy, web/crawl" in out
    assert tools.SKILL_HELP in out
    assert fake_evaluate == {} and ctx.injected == []


@pytest.mark.parametrize("request_text", ["evaluate nothing-here", "evaluate rank my skills",
                                          "evaluate rank deploy, nothing-here"])
def test_an_unknown_skill_says_how_to_name_one_and_runs_nothing(fake_evaluate, installed,
                                                                request_text):
    ctx = FakeCtx()
    out = tools.make_command_handler(ctx)(request_text)
    assert "No skill found for" in out and tools.SKILL_HELP in out
    assert fake_evaluate == {} and ctx.injected == []


@pytest.mark.parametrize("request_text", ["evaluate", "evaluate rank", "evaluate rank ,"])
def test_an_operation_without_skills_says_how_to_name_one(fake_evaluate, request_text):
    ctx = FakeCtx()
    assert tools.SKILL_HELP in tools.make_command_handler(ctx)(request_text)
    assert fake_evaluate == {} and ctx.injected == []


def test_usage_says_how_to_name_a_skill():
    assert tools.SKILL_HELP in tools.make_command_handler(FakeCtx())("")


@pytest.fixture
def hermes_skills(monkeypatch, workspace):
    """A stand-in for Hermes' agent.skill_utils over one skills folder."""
    root = workspace / "home"
    utils = types.ModuleType("agent.skill_utils")
    utils.get_all_skills_dirs = lambda: [root]
    utils.iter_skill_index_files = lambda folder, name: sorted(folder.rglob(name))
    utils.parse_frontmatter = lambda text: ({"name": text.strip()} if text.strip() else {}, text)
    monkeypatch.setitem(sys.modules, "agent", types.ModuleType("agent"))
    monkeypatch.setitem(sys.modules, "agent.skill_utils", utils)
    return root


def test_installed_skills_go_by_folder_category_and_frontmatter_name(hermes_skills):
    folder = hermes_skills / "devops" / "deploy"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("Ship-It", encoding="utf-8")
    assert tools._installed_skills() == [
        (str(folder), "devops/deploy", {"deploy", "devops/deploy", "ship-it"})]


def test_an_installed_name_that_is_not_text_is_ignored(hermes_skills, monkeypatch):
    class CannotPrint:
        def __str__(self):
            raise AssertionError("str() was called on a frontmatter value")

    folder = hermes_skills / "devops" / "deploy"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("x", encoding="utf-8")
    utils = sys.modules["agent.skill_utils"]
    monkeypatch.setattr(utils, "parse_frontmatter", lambda text: ({"name": CannotPrint()}, text))
    assert tools._installed_skills() == [(str(folder), "devops/deploy", {"deploy", "devops/deploy"})]


def test_command_output_has_no_terminal_escapes(workspace, monkeypatch):
    evil = "evil\x1b]0;owned\x07\x1b[2J"
    monkeypatch.setattr(tools, "_local_skills", lambda cwd: ([f"{evil}/skill"], False))
    monkeypatch.setattr(tools, "_installed_skills", lambda: [])
    for request in ("skills", f"evaluate {evil}x"):
        out = tools.make_command_handler(SessionCtx(workspace))(request)
        assert not any(c in out for c in "\x1b\x07") and "evil" in out


def test_a_dependency_without_a_command_shows_what_to_do(monkeypatch):
    import metaskill.evaluate as evaluate_pkg

    module = types.ModuleType("metaskill.evaluate")
    module.evaluate_skill = lambda target, **kwargs: {"dependencies": [
        {"package": "scanner", "install_command": "", "install_url": "",
         "reason": "run `hermes plugins enable x` in a terminal"}]}
    monkeypatch.setattr(evaluate_pkg, "evaluate_skill", module.evaluate_skill)
    out = tools.make_command_handler(FakeCtx())("evaluate x")
    assert "Not installed: scanner (run `hermes plugins enable x` in a terminal)" in out


def test_docker_that_is_installed_but_stopped_is_not_called_not_installed(monkeypatch):
    import metaskill.evaluate as evaluate_pkg

    module = types.ModuleType("metaskill.evaluate")
    module.evaluate_skill = lambda target, **kwargs: {"dependencies": [
        {"package": "Docker", "install_command": "", "install_url": "", "installed": True,
         "reason": "Docker is not usable: error during connect"}]}
    monkeypatch.setattr(evaluate_pkg, "evaluate_skill", module.evaluate_skill)
    out = tools.make_command_handler(FakeCtx())("evaluate x")
    assert "Not running or not reachable: Docker (Docker is not usable: error during connect)" in out
    assert "Not installed" not in out


def test_an_unreadable_skill_is_still_found_by_its_folder(hermes_skills):
    folder = hermes_skills / "devops" / "deploy"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_bytes(b"\xff\xfe not utf-8")
    assert tools._installed_skills() == [(str(folder), "devops/deploy", {"deploy", "devops/deploy"})]


def test_there_are_no_names_outside_hermes(monkeypatch):
    monkeypatch.setitem(sys.modules, "agent.skill_utils", None)
    assert tools._installed_skills() == []
    assert "No skill found" in tools.make_command_handler(FakeCtx())("evaluate deploy")


def test_command_prints_a_failure(monkeypatch):
    import metaskill.evaluate as evaluate_pkg

    module = types.ModuleType("metaskill.evaluate")
    module.evaluate_skill = lambda target, **kwargs: {
        "status": "error", "error": "no skill could be evaluated",
        "warnings": ["x could not be evaluated: ImportError"]}
    monkeypatch.setattr(evaluate_pkg, "evaluate_skill", module.evaluate_skill)
    out = tools.make_command_handler(FakeCtx())("evaluate x")
    assert out.startswith("✗ Could not evaluate x (ImportError)\n\nTook ")


def test_command_prints_the_table_and_what_is_missing(monkeypatch):
    import metaskill.evaluate as evaluate_pkg

    module = types.ModuleType("metaskill.evaluate")
    module.evaluate_skill = lambda target, **kwargs: {
        "table": "| Rank |", "warnings": ["x could not be evaluated"],
        "partial": ["Partial result"], "dependencies": [
            {"package": "scanner", "install_command": "pip install scanner", "install_url": ""}]}
    monkeypatch.setattr(evaluate_pkg, "evaluate_skill", module.evaluate_skill)
    out = tools.make_command_handler(FakeCtx())("evaluate x").split("\n")
    assert out[:4] == ["Rank", "----", "  Not installed: scanner (pip install scanner)", ""]
    assert out[4].startswith("Took ")
    assert out[5:] == ["", "Notes", "  • x could not be evaluated"]  # notes come last


TABLE = (
    "| Rank | Skill | Overall | Safety |\n"
    "|---|---|---|---|\n"
    "| - | claude-code | - | 0.30 |\n"
    "| 1 | a\\|b \\<x\\> | 0.90 | 1.00 |\n"
    "\n"
    "Notes:\n"
    "- No skill is ranked: no score for clarity.\n"
)


def test_the_table_is_printed_as_lined_up_columns():
    assert tools._plain(TABLE).split("\n") == [
        "Rank  Skill        Overall  Safety",
        "----  -----------  -------  ------",
        "-     claude-code  -        0.30",
        "1     a|b <x>      0.90     1.00",
        "",
        "Notes:",
        "- No skill is ranked: no score for clarity.",
        "",
    ]


def test_control_characters_in_the_table_are_not_printed():
    assert "\x1b" not in tools._plain("| a\x1b[31m |\n|---|\n| b |")


def test_files_written_to_one_folder_are_one_line():
    artifacts = [os.path.join("out", "run", "ranked-evaluation.json"),
                 os.path.join("out", "run", "ranked-evaluation.md")]
    assert tools._saved(artifacts) == [
        f"Saved ranked-evaluation.json, ranked-evaluation.md to {os.path.join('out', 'run')}"]


def test_the_summary_says_which_skills_ran_and_where(workspace):
    assert tools._scanned([str(workspace / "x")]) == f"Scanned x in {workspace}"
    two_folders = [str(workspace / "x"), str(workspace / "y"), str(workspace / "skills" / "gcp")]
    assert tools._scanned(two_folders).split("\n") == [
        f"Scanned x, y in {workspace}", f"Scanned gcp in {workspace / 'skills'}"]
    many = [str(workspace / f"c{i}" / "s") for i in range(4)]
    assert tools._scanned(many) == f"Scanned 4 skills in {workspace}"


def test_a_failure_does_not_say_what_was_scanned(monkeypatch):
    import metaskill.evaluate as evaluate_pkg

    module = types.ModuleType("metaskill.evaluate")
    module.evaluate_skill = lambda target, **kwargs: {"status": "error", "error": "bad config"}
    monkeypatch.setattr(evaluate_pkg, "evaluate_skill", module.evaluate_skill)
    first, _, took = tools.make_command_handler(FakeCtx())("evaluate x").split("\n")
    assert first == "✗ metaskill evaluate failed: bad config" and took.startswith("Took ")


def test_command_does_not_leak_or_raise_on_failure(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("leaky-message-123")

    monkeypatch.setattr(tools, "run", boom)
    assert tools.make_command_handler(FakeCtx())("evaluate x") == "metaskill failed: RuntimeError"


class SessionCtx(FakeCtx):
    """A session whose folder is not the process's own, as in the Hermes gateway."""

    def __init__(self, cwd):
        super().__init__()
        self.cwd = cwd

    def session_cwd(self):
        return str(self.cwd)


@pytest.fixture
def gateway_cwd(tmp_path_factory, monkeypatch):
    """The process runs somewhere else, so a path only resolves through the session."""
    folder = tmp_path_factory.mktemp("gateway")
    monkeypatch.chdir(folder)
    return folder


def in_session(workspace, *parts):
    return os.path.join(str(workspace), *parts)


def test_relative_paths_mean_the_session_folder(fake_evaluate, workspace, gateway_cwd):
    args = {"operation": "evaluate", "skill_path": "skills/gcp", "config_path": "c.json",
            "output_path": "out/t"}
    result = json.loads(tools.metaskill(args, ctx=SessionCtx(workspace)))
    assert result["success"] is True
    target, kwargs = fake_evaluate["evaluate"]
    assert target == in_session(workspace, "skills/gcp")
    assert kwargs["config_path"] == in_session(workspace, "c.json")
    assert kwargs["output_path"] == in_session(workspace, "out/t")


def test_an_absolute_path_is_left_alone(fake_evaluate, workspace, gateway_cwd):
    path = in_session(workspace, "skills", "gcp")
    tools.metaskill({"operation": "evaluate", "skill_path": path}, ctx=SessionCtx(gateway_cwd))
    assert fake_evaluate["evaluate"][0] == path


def test_rank_list_means_the_session_folder(fake_evaluate, workspace, gateway_cwd):
    tools.metaskill({"operation": "rank", "skill_path": "x, skills/gcp"},
                    ctx=SessionCtx(workspace))
    assert fake_evaluate["rank"][0] == [in_session(workspace, "x"),
                                        in_session(workspace, "skills/gcp")]


def test_default_generalize_output_is_in_the_session_folder(fake_pipelines, workspace, gateway_cwd):
    tools.metaskill({"operation": "generalize", "skill_path": "skills/gcp"},
                    ctx=SessionCtx(workspace))
    assert fake_pipelines["generalize"][1] == in_session(
        workspace, "metaskill-output", "gcp-template")


def test_command_finds_a_relative_path_in_the_session_folder(fake_evaluate, workspace, gateway_cwd):
    ctx = SessionCtx(workspace)
    tools.make_command_handler(ctx)("evaluate ./skills/gcp")
    assert ctx.injected == []
    assert fake_evaluate["evaluate"][0] == in_session(workspace, "./skills/gcp")


def test_reports_land_in_the_session_folder(workspace, gateway_cwd):
    (workspace / "x" / "SKILL.md").write_text("# Skill\n", encoding="utf-8")
    out = tools.make_command_handler(SessionCtx(workspace))("evaluate x")
    reports = list((workspace / "evaluation-reports").rglob("ranked-evaluation.json"))
    assert len(reports) == 1
    report = reports[0].with_suffix(".md").relative_to(workspace).as_posix()
    assert f"Report    {report}" in out  # relative to the session folder
    assert "|" not in out  # the table is printed as columns
    assert list(gateway_cwd.iterdir()) == []


def load_plugin():
    import importlib.util

    root = os.path.join(os.path.dirname(__file__), "..")
    spec = importlib.util.spec_from_file_location(
        "metaskill_plugin", os.path.join(root, "__init__.py"), submodule_search_locations=[root]
    )
    plugin = importlib.util.module_from_spec(spec)
    sys.modules["metaskill_plugin"] = plugin
    spec.loader.exec_module(plugin)
    return plugin


class RegisteringCtx(FakeCtx):
    def __init__(self):
        super().__init__()
        self.tools, self.commands = [], []

    def register_tool(self, **kwargs):
        self.tools.append(kwargs)

    def register_command(self, name, handler, description="", args_hint=""):
        self.commands.append((name, handler, description, args_hint))


class SkillCtx(RegisteringCtx):
    def __init__(self):
        super().__init__()
        self.skills = []

    def register_skill(self, name, path, description="", frontmatter=None):
        self.skills.append((name, path, description, frontmatter))


def test_register_bundles_guide_skill():
    ctx = SkillCtx()
    load_plugin().register(ctx)
    [(name, path, description, frontmatter)] = ctx.skills
    assert name == "guide" and description
    # Hermes expects the SKILL.md file itself and raises if it is missing.
    assert path.name == "SKILL.md" and path.is_file()
    assert path.read_text(encoding="utf-8").startswith("---\nname: guide\n")
    assert frontmatter == {"metadata": {"hermes": {"requires_tools": ["metaskill"]}}}


def test_register_skill_falls_back_to_name_and_path():
    class OldSkillCtx(RegisteringCtx):
        def __init__(self):
            super().__init__()
            self.skills = []

        def register_skill(self, name, path):
            self.skills.append((name, path))

    ctx = OldSkillCtx()
    load_plugin().register(ctx)
    assert [name for name, _ in ctx.skills] == ["guide"]


def test_register_skill_keeps_the_description_without_frontmatter():
    class MiddleSkillCtx(RegisteringCtx):
        def __init__(self):
            super().__init__()
            self.skills = []

        def register_skill(self, name, path, description=""):
            self.skills.append((name, description))

    ctx = MiddleSkillCtx()
    plugin = load_plugin()
    plugin.register(ctx)
    assert ctx.skills == [("guide", plugin.GUIDE_DESCRIPTION)]


def test_guide_frontmatter_matches_registration():
    # Hermes gates the index on the registered frontmatter; keep SKILL.md saying the same.
    text = load_plugin().GUIDE_SKILL.read_text(encoding="utf-8")
    header = text.split("---")[1]
    assert "requires_tools: [metaskill]" in header
    # Hermes shows the registered description in <available_skills>, not the file's.
    assert f"\ndescription: {load_plugin().GUIDE_DESCRIPTION}\n" in header
    assert ": " not in load_plugin().GUIDE_DESCRIPTION  # would break the YAML line


def test_guide_skill_covers_the_steps_removed_from_the_schema():
    text = load_plugin().GUIDE_SKILL.read_text(encoding="utf-8")
    for step in ("skill name", "skill_view", "skill_dir", "generalize", "personalize",
                 "config_path", "metaskill(", "`partial`"):
        assert step in text


def test_register_works_without_plugin_skills():
    ctx = RegisteringCtx()  # an older Hermes: no register_skill
    load_plugin().register(ctx)
    assert [t["name"] for t in ctx.tools] == ["metaskill"]


def test_register_works_without_auxiliary_tasks():
    ctx = RegisteringCtx()  # an older Hermes: no register_auxiliary_task
    load_plugin().register(ctx)
    assert [t["name"] for t in ctx.tools] == ["metaskill"]
    assert ctx.commands


def test_register_wires_tool_and_command():
    plugin = load_plugin()

    class Ctx(RegisteringCtx):
        def __init__(self):
            super().__init__()
            self.tasks = []

        def register_auxiliary_task(self, key, **kwargs):
            self.tasks.append(key)

    ctx = Ctx()
    plugin.register(ctx)
    assert [t["name"] for t in ctx.tools] == ["metaskill"]
    assert ctx.tasks == ["metaskill_judge"]
    name, handler, _, hint = ctx.commands[0]
    assert name == "metaskill" and hint
    handler("compare my-skill")
    assert ctx.injected == ["Use the metaskill tool to: compare my-skill"]


# --- /metaskill skills, suggestions and the folder -------------------------------------


def skill_at(root, *parts):
    folder = root.joinpath(*parts)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text("# Skill\n", encoding="utf-8")
    return folder


def test_local_skills_are_found_below_the_folder_but_not_inside_a_skill(workspace):
    skill_at(workspace, "fixtures", "clean")
    skill_at(workspace, "fixtures", "clean", "examples", "nested")  # part of clean
    skill_at(workspace, ".hidden", "secret")
    skill_at(workspace, "node_modules", "pkg")
    skill_at(workspace, "a", "b", "c", "d", "e", "too-deep")
    assert tools._local_skills(str(workspace)) == (["fixtures/clean"], False)


def test_local_search_stops_in_a_large_folder(workspace, monkeypatch):
    monkeypatch.setattr(tools, "_SEARCH_LIMIT", 3)
    for name in "abcdef":
        skill_at(workspace, "many", name)
    found, stopped = tools._local_skills(str(workspace))
    assert stopped and len(found) < 6


def test_skills_lists_the_folder_and_what_is_under_it_and_installed(workspace, installed):
    skill_at(workspace, "fixtures", "clean")
    skill_at(workspace, "fixtures", "destructive")
    out = tools.make_command_handler(SessionCtx(workspace))("skills").split("\n")
    assert out[0] == "4 skills"
    assert "Under this folder" in out
    assert "  fixtures/clean" in out and "  fixtures/destructive" in out
    assert "Installed in Hermes" in out
    assert "  devops/deploy" in out and "  web/crawl" in out


def test_skills_narrows_the_list(workspace, installed):
    skill_at(workspace, "fixtures", "clean")
    out = tools.make_command_handler(SessionCtx(workspace))("skills dep")
    assert "  devops/deploy" in out and "crawl" not in out and "clean" not in out
    nothing = tools.make_command_handler(SessionCtx(workspace))("skills zzz")
    assert 'No skills match "zzz".' in nothing


def test_a_long_list_is_cut(workspace, monkeypatch):
    monkeypatch.setattr(tools, "_installed_skills", lambda: [])
    for i in range(tools._LISTED_GROUPS + 2):
        skill_at(workspace, f"group{i:02}", "s")
    out = tools.make_command_handler(SessionCtx(workspace))("skills")
    assert "  and 2 more folders" in out


def test_a_missing_name_gets_suggestions(fake_evaluate, installed, workspace):
    skill_at(workspace, "fixtures", "clean")
    ctx = SessionCtx(workspace)
    out = tools.make_command_handler(ctx)("evaluate deplyo")
    assert "No skill found for deplyo. Did you mean devops/deploy?" in out
    assert "fixtures/clean" in tools.make_command_handler(ctx)("evaluate claen")
    assert fake_evaluate == {}


def test_suggestions_take_a_part_of_the_name():
    installed = [("f", "autonomous-ai-agents/claude-code", {"claude-code"})]
    assert tools._suggestions("claude", installed, []) == ["autonomous-ai-agents/claude-code"]
    assert tools._suggestions("zzz", installed, []) == []


@pytest.mark.parametrize("request_text", ["", "evaluate", "evaluate nothing-here"])
def test_help_says_which_folder_paths_start_from(workspace, installed, request_text):
    out = tools.make_command_handler(SessionCtx(workspace))(request_text)
    assert f"Folder: {workspace} (relative paths start here)" in out


# --- tasks_path (evaluate.md section 7) -----------------------------------------------------


def test_tasks_path_goes_to_evaluate_resolved_from_the_session(fake_evaluate, workspace):
    (workspace / "evals").mkdir()
    (workspace / "evals" / "tasks.json").write_text("{}")
    result = json.loads(tools.metaskill(
        {"operation": "rank", "skill_path": "skills/gcp", "tasks_path": "evals/tasks.json"}))
    assert result["status"] == "ok"
    _, kwargs = fake_evaluate["rank"]
    assert os.path.samefile(kwargs["tasks_path"], workspace / "evals" / "tasks.json")


@pytest.mark.parametrize("operation, tasks, error", [
    ("evaluate", "missing.json", "tasks_path does not exist"),
    ("evaluate", "x", "tasks_path does not exist"),  # a folder, not a file
    ("generalize", "c.json", "only for evaluate and rank"),
])
def test_tasks_path_is_checked_before_anything_runs(fake_evaluate, fake_pipelines, operation,
                                                    tasks, error):
    result = json.loads(tools.metaskill(
        {"operation": operation, "skill_path": "skills/gcp", "tasks_path": tasks}))
    assert result["status"] == "error" and error in result["error"]
    assert operation not in fake_evaluate and operation not in fake_pipelines


def test_command_passes_tasks_on_with_or_without_config(fake_evaluate, workspace):
    (workspace / "t.json").write_text("{}")
    (workspace / "my tasks.json").write_text("{}")
    handler = tools.make_command_handler(FakeCtx())
    handler("evaluate skills/gcp --tasks t.json")
    assert fake_evaluate["evaluate"][1]["tasks_path"].endswith("t.json")
    assert fake_evaluate["evaluate"][1]["config_path"] is None
    handler('evaluate rank x, skills/gcp --tasks "my tasks.json" --config c.json')
    _, kwargs = fake_evaluate["rank"]
    assert kwargs["tasks_path"].endswith("my tasks.json") and kwargs["config_path"].endswith("c.json")


@pytest.mark.parametrize("seconds, shown", [
    (4.25, "4.2s"), (59.94, "59.9s"), (187, "3m 07s"), (3725, "1h 02m 05s")])
def test_the_run_time_reads_as_people_read_it(seconds, shown):
    assert tools._duration(seconds) == shown


def test_the_summary_ends_with_how_long_the_run_took(fake_evaluate):
    out = tools.make_command_handler(FakeCtx())("evaluate skills/gcp")
    assert any(line.startswith("Took ") for line in out.splitlines()) and "s." not in out


def test_the_response_has_the_run_time_even_when_it_fails(monkeypatch, workspace):
    def broken(target, **kwargs):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(tools, "_load_entry_point", lambda operation: broken)
    (workspace / "s").mkdir()
    result = tools.run("evaluate", "s", ctx=FakeCtx())
    assert result["status"] == "error" and isinstance(result["elapsed_seconds"], float)
    assert "Took " in tools._summary(result)


# --- ~ in the paths a command gives (MET-70 review) -------------------------------------


@pytest.fixture
def home_and_session(tmp_path, monkeypatch):
    home, session = tmp_path / "home", tmp_path / "session"
    (session / "skill").mkdir(parents=True)
    (session / "skill" / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    home.mkdir()
    for name in ("tasks.json", "c.json"):
        (home / name).write_text("{}", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    seen = {}
    import metaskill.evaluate as evaluate  # the real package: the command also reads plans
    monkeypatch.setattr(evaluate, "evaluate_skill",
                        lambda target, **kwargs: seen.update(kwargs) or {"status": "ok"})
    return home, session, seen


@pytest.mark.parametrize("tilde", ["~/", "~" + os.sep])
def test_a_leading_tilde_is_the_home_folder_not_a_folder_in_the_session(home_and_session, tilde):
    home, session, seen = home_and_session
    result = tools.run("evaluate", "skill", ctx=SessionCtx(session),
                       tasks_path=tilde + "tasks.json", config_path=tilde + "c.json",
                       output_path=tilde + "reports")
    assert result.get("status") != "error", result
    assert os.path.samefile(seen["tasks_path"], home / "tasks.json")
    assert os.path.samefile(seen["config_path"], home / "c.json")
    assert os.path.normpath(seen["output_path"]) == os.path.normpath(home / "reports")


def test_the_command_takes_a_tilde_in_tasks_and_config(home_and_session):
    home, session, seen = home_and_session
    out = tools.make_command_handler(SessionCtx(session))(
        "evaluate skill --tasks ~/tasks.json --config ~/c.json")
    assert "does not exist" not in out, out
    assert os.path.samefile(seen["tasks_path"], home / "tasks.json")
    assert os.path.samefile(seen["config_path"], home / "c.json")


def test_a_file_named_tilde_something_in_the_session_stays_that_file(home_and_session):
    """~name is another user's home (on Windows, the folder beside the user's own): only ~
    alone or ~/... is expanded, so a session file called ~tasks.json is used as it is."""
    home, session, seen = home_and_session
    (session / "~tasks.json").write_text("{}", encoding="utf-8")
    result = tools.run("evaluate", "skill", ctx=SessionCtx(session), tasks_path="~tasks.json")
    assert result.get("status") != "error", result
    assert os.path.samefile(seen["tasks_path"], session / "~tasks.json")


@pytest.mark.parametrize("note, kept", [
    ("Not ranked: no score for quality, robustness, efficiency (skipped: no tasks).", None),
    ("Not ranked: no score for quality, robustness, efficiency (skipped: no tasks); clarity "
     "(skipped: no judge model is available).",
     "Not ranked: no score for clarity (skipped: no judge model is available)."),
    ("demo: Not ranked: no score for quality (skipped: x); config_cleanliness (skipped: a; b).",
     "demo: Not ranked: no score for config_cleanliness (skipped: a; b)."),
    ("No skill is ranked: no score for efficiency (skipped: x); safety (error: Cisco failed).",
     "No skill is ranked: no score for safety (error: Cisco failed)."),
    ("Safety is partial for every skill.", "Safety is partial for every skill."),
])
def test_without_tasks_only_the_task_reasons_leave_a_not_ranked_note(note, kept):
    assert tools._without_task_reasons(note) == kept


@pytest.mark.parametrize("text, cwd, home, shown", [
    # A root session folder: taking out "/" would take out every slash.
    ("Saved to evaluation-reports/2026/x.md", "/", "/home/u", "Saved to evaluation-reports/2026/x.md"),
    ("Saved to /work/p/evaluation-reports/x.md", "/work/p", "/home/u", "Saved to evaluation-reports/x.md"),
    ("At /home/u/notes, not /home/user2/x", "/tmp/s", "/home/u", "At ~/notes, not /home/user2/x"),
    # Windows messages write paths with \ or /.
    (r"See C:\Users\dana\my demo\tasks.json and C:/Users/dana/my demo/out.md",
     r"C:\Users\dana\my demo", r"C:\Users\dana", "See tasks.json and out.md"),
    (r"Settings in C:\Users\dana\AppData\x.json", r"D:\work", r"C:\Users\dana",
     r"Settings in ~\AppData\x.json"),
    (r"At C:\x\y.md", "C:\\", r"C:\Users\dana", r"At C:\x\y.md"),  # a drive's root
])
def test_tidy_takes_out_the_session_and_home_folders(text, cwd, home, shown):
    assert tools._tidy(text, cwd, home) == shown
