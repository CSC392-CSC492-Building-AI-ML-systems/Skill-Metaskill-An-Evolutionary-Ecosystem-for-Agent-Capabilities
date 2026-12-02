"""benchmarks/config_separation/separation.py, the evidence-free Separation prototype (issue #68): which values
can count, which code finds, what generalize's replacements add, and that a masked value never reaches the
judge. A fake judge stands in for the model; skills have no frontmatter, so Hermes' YAML is not needed."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks" / "config_separation"))

import separation  # noqa: E402
from metaskill.evaluate.judge import fit, _read_sources  # noqa: E402
from metaskill.evaluate.models import Skill  # noqa: E402


def skill_at(tmp_path, body, files=None):
    folder = tmp_path / "skill"
    folder.mkdir()
    (folder / "SKILL.md").write_text(body, encoding="utf-8")
    for name, text in (files or {}).items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return Skill.load(folder)


class FakeJudge:
    """Answers the flag question with `flags`, and the final question with "own" for every candidate whose
    line or value contains one of `own`. Records everything it was sent."""

    def __init__(self, flags=(), own=()):
        self.flags, self.own, self.sent = list(flags), list(own), []

    def _material(self, skill):
        sources, left = _read_sources(skill, keep_hidden=False, max_bytes=400_003)
        kept, skipped = fit(sources, 100_000)
        return kept, left + skipped

    def ask(self, instructions, material, schema, purpose):
        self.sent.append(instructions + material)
        if "items" in schema["properties"]:
            lines = material.split("<candidates>\n", 1)[1].split("\n</candidates>", 1)[0].splitlines()
            return {"items": [{"item": i, "label": "own" if any(o in line for o in self.own) else "other",
                               "reason": ""} for i, line in enumerate(lines, 1)]}
        return {"fixed": self.flags, "settings": []}


# --- Which values can count ------------------------------------------------------------------------------

@pytest.mark.parametrize("value, kind, quote, expected", [
    ("northwind.atlassian.net", "host_or_account", "", "tenant"),
    ("northwind-eng.slack.com", "host_or_account", "", "tenant"),
    ("acme-eng.slack.com", "host_or_account", "", None),           # "acme" reads as an example
    ("yourcompany.atlassian.net", "host_or_account", "", None),   # an example tenant
    ("api.slack.com", "host_or_account", "", None),               # the service's own address
    ("ci-runner-07.quillon.internal", "host_or_account", "", "internal host"),
    ("env.local", "host_or_account", "", None),                   # a file name, not a host
    ("10.2.3.4", "host_or_account", "", "internal host"),
    ("10.0.0.0", "host_or_account", "", None),                    # a network, not a host
    ("s3://quillon-prod-exports", "host_or_account", "", "bucket"),
    ("priya@quillonbio.com", "contact_or_channel", "", "email"),
    ("user@example.com", "contact_or_channel", "", None),
    ("/Users/tbrennan/work", "personal_path", "", "personal path"),
    ("/Users/me/Downloads", "personal_path", "", None),
    ("#release-ops", "contact_or_channel", "", "channel"),
    ("PET", "host_or_account", "Jira project key PET", "project key"),
    ("PROJ", "host_or_account", "Jira project key PROJ", None),   # a stock example key
    ("FXA Jira project", "host_or_account", "", "project key"),
    ("CLAUDE.md §Key Contexts", "host_or_account", "", None),
    ("NOK", "currency_or_locale", "", "currency or time zone"),
    ("Europe/Oslo", "currency_or_locale", "", "currency or time zone"),
    ("$$", "currency_or_locale", "", None),
    ("Quillon Bio", "organization_or_person", "", None),           # names are shown for review only
    ("https://docs.border0.com", "host_or_account", "", None),     # a public site
])
def test_only_values_of_a_recognisable_shape_count(value, kind, quote, expected):
    assert separation.counts(value, kind, quote) == expected


def test_code_finds_shapes_but_not_on_example_lines_or_in_tests():
    sources = {
        "SKILL.md": ("File tickets at quillon.atlassian.net.\n"
                     "For example, acme-other.atlassian.net works too.\n"
                     "Post the summary to #qb-release-ops.\n"
                     "Upload to s3://quillon-prod-exports every night.\n"
                     "Callers come from 192.168.1.20.\n"),
        "tests/test_x.py": "HOST = 'other.atlassian.net'\n",
    }
    found = separation.code_candidates(sources)
    assert found["quillon.atlassian.net"][0] == "tenant"
    assert found["s3://quillon-prod-exports"][0] == "bucket"
    assert found["#qb-release-ops"][0] == "channel"
    assert found["192.168.1.20"][0] == "private ip"
    assert "acme-other.atlassian.net" not in found and "other.atlassian.net" not in found


@pytest.mark.parametrize("token, secret", [
    ("secret123", False), ("password1", False), ("excludeCredentials", False),
    ("sk-live-9f8a7b6c5d4e3f2a", True), ("ghp_a1B2c3D4e5F6g7H8i9J0", True),
])
def test_only_literals_that_could_be_real_secrets_are_counted(token, secret):
    assert separation.looks_like_secret(token) is secret


def test_bands():
    assert [separation.band(n) for n in (0, 1, 2, 3, 5, 6, 10, 11)] == [1.0, .75, .75, .5, .5, .25, .25, 0.0]


# --- Scoring a skill -------------------------------------------------------------------------------------

def test_a_clean_skill_scores_one_and_sends_one_question(tmp_path):
    skill = skill_at(tmp_path, "# Word count\n\nCount the words in the file the user names.\n")
    judge = FakeJudge()
    result = separation.score(skill, judge)
    assert result["count"] == 0 and result["separation"] == 1.0
    assert len(judge.sent) == 1  # no candidates, so no final question


def test_tenant_bucket_and_email_count_and_names_are_only_reviewed(tmp_path):
    skill = skill_at(tmp_path, (
        "# Weekly report\n\n"
        "Write the report for Quillon Bio.\n"
        "File follow-ups in Jira at quillon.atlassian.net.\n"
        "Upload the result to s3://quillon-prod-exports every night.\n"
        "Send questions to priya.raman@quillonbio.com any time.\n"))
    judge = FakeJudge(
        flags=[{"value": "Quillon Bio", "kind": "organization_or_person", "quote": "Write the report for Quillon Bio."},
               {"value": "quillon.atlassian.net", "kind": "host_or_account",
                "quote": "File follow-ups in Jira at quillon.atlassian.net."}],
        own=["quillon"])
    result = separation.score(skill, judge)
    counted = {v for v, *_ in result["counted"]}
    assert "quillon.atlassian.net" in counted                 # model and code agree
    assert "s3://quillon-prod-exports" in counted              # code alone, a strong shape
    assert "priya.raman@quillonbio.com" in counted             # generalize replaced it
    assert result["review"] == ["Quillon Bio"]                # shown, never scored
    assert result["count"] == 3 and result["separation"] == 0.5


def test_what_the_judge_calls_an_example_does_not_count(tmp_path):
    skill = skill_at(tmp_path, "# Jira\n\nCreate issues on quillon.atlassian.net.\n")
    result = separation.score(skill, FakeJudge(own=[]))
    assert result["count"] == 0 and [v for v, *_ in result["others"]] == ["quillon.atlassian.net"]


def test_a_weak_shape_found_only_by_code_needs_the_model(tmp_path):
    skill = skill_at(tmp_path, "# Notify\n\nPost the result to #qb-release-ops.\n")
    alone = separation.score(skill, FakeJudge(own=["qb-release-ops"]))
    assert alone["count"] == 0  # a channel from code alone is not even asked about
    flagged = separation.score(skill, FakeJudge(
        flags=[{"value": "#qb-release-ops", "kind": "contact_or_channel",
                "quote": "Post the result to #qb-release-ops."}], own=["qb-release-ops"]))
    assert flagged["count"] == 1


def test_a_credential_is_judged_masked_and_its_value_never_sent(tmp_path):
    secret = "sk-live-9f8a7b6c5d4e3f2a1b0c"
    skill = skill_at(tmp_path, f"# Deploy\n\n```bash\nexport API_KEY=\"{secret}\"\n```\n")
    judge = FakeJudge(own=["[credential]"])
    result = separation.score(skill, judge)
    assert result["count"] == 1 and result["counted"][0][0].startswith("[credential #")
    assert not any(secret in text for text in judge.sent)
    assert secret not in json.dumps(result)


def test_values_in_test_files_and_filler_do_not_count(tmp_path):
    skill = skill_at(tmp_path, "# Slack\n\nSet SLACK_BOT_TOKEN=xoxb-your-bot-token in .env.\n",
                     {"tests/test_notify.py": "OWNER = 'priya.raman@quillonbio.com'\n"})
    result = separation.score(skill, FakeJudge(own=["["]))
    assert result["count"] == 0
