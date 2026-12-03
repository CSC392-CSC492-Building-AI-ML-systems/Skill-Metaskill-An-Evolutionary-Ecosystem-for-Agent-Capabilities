"""metaskill/evaluate/config_separation.py, Separation with no hand-written evidence (issue #68): which values
can count, which code finds, what generalize's replacements add, and that a masked value never reaches the
judge. A fake judge stands in for the model; skills have no frontmatter, so Hermes' YAML is not needed."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from metaskill.evaluate import config_separation as separation
from metaskill.evaluate.judge import fit, _read_sources
from metaskill.evaluate.models import Skill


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

    def __init__(self, flags=(), own=(), budget=100_000, final=()):
        self.flags, self.own, self.sent, self.budget = list(flags), list(own), [], budget
        self.final = list(final)  # canned replies to the final question, used first

    def _material(self, skill):
        sources, left = _read_sources(skill, keep_hidden=False, max_bytes=4 * self.budget + 3)
        kept, skipped = fit(sources, self.budget)
        return kept, left + skipped

    def ask(self, instructions, material, schema, purpose):
        self.sent.append(instructions + material)
        if "items" in schema["properties"] and self.final:
            return self.final.pop(0)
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
    # Built here so no key-shaped literal sits in the source for secret scanners.
    ("sk-live-" + "9f8a7b6c5d4e3f2a", True), ("ghp_" + "a1B2c3D4e5F6g7H8i9J0", True),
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
    counted = {c["value"] for c in result["counted"]}
    assert "quillon.atlassian.net" in counted                 # model and code agree
    assert "s3://quillon-prod-exports" in counted              # code alone, a strong shape
    assert "priya.raman@quillonbio.com" in counted             # generalize replaced it
    assert [c["value"] for c in result["review"]] == ["Quillon Bio"]  # shown, never scored
    assert result["count"] == 3 and result["separation"] == 0.5


def test_what_the_judge_calls_an_example_does_not_count(tmp_path):
    skill = skill_at(tmp_path, "# Jira\n\nCreate issues on quillon.atlassian.net.\n")
    result = separation.score(skill, FakeJudge(own=[]))
    assert result["count"] == 0 and [c["value"] for c in result["others"]] == ["quillon.atlassian.net"]


def test_a_weak_shape_found_only_by_code_needs_the_model(tmp_path):
    skill = skill_at(tmp_path, "# Notify\n\nPost the result to #qb-release-ops.\n")
    alone = separation.score(skill, FakeJudge(own=["qb-release-ops"]))
    assert alone["count"] == 0  # a channel from code alone is not even asked about
    flagged = separation.score(skill, FakeJudge(
        flags=[{"value": "#qb-release-ops", "kind": "contact_or_channel",
                "quote": "Post the result to #qb-release-ops."}], own=["qb-release-ops"]))
    assert flagged["count"] == 1


def test_a_credential_is_judged_masked_and_its_value_never_sent(tmp_path):
    secret = "sk-live-" + "9f8a7b6c5d4e3f2a1b0c"  # split, so no key-shaped literal is in the source
    skill = skill_at(tmp_path, f"# Deploy\n\n```bash\nexport API_KEY=\"{secret}\"\n```\n")
    judge = FakeJudge(own=["[credential]"])
    result = separation.score(skill, judge)
    assert result["count"] == 1 and result["counted"][0]["value"].startswith("[credential #")
    assert result["counted"][0]["where"] == "SKILL.md:4"
    assert not any(secret in text for text in judge.sent)
    assert secret not in json.dumps(result)


def test_every_credential_on_a_line_is_masked_in_every_request(tmp_path):
    # Built here so no key-shaped literal sits in the source for secret scanners.
    first, second = "sk-live-" + "9f8a7b6c5d4e3f2a1b0c", "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2"
    skill = skill_at(tmp_path, f"# Deploy\n\n```bash\nexport API_KEY=\"{first}\" GH_TOKEN=\"{second}\"\n```\n")
    judge = FakeJudge(own=["[credential]"])
    result = separation.score(skill, judge)
    assert result["count"] == 2 and len(judge.sent) == 2
    for text in judge.sent:
        assert first not in text and second not in text
    assert first not in json.dumps(result) and second not in json.dumps(result)


def test_a_repeated_value_counts_once_with_every_place(tmp_path):
    skill = skill_at(tmp_path, "# Report\n\nMail priya.raman@quillonbio.com first.\nThen priya.raman@quillonbio.com "
                               "again.\nCopy priya.raman@quillonbio.com on the summary.\n")
    result = separation.score(skill, FakeJudge())
    assert result["count"] == 1 and result["separation"] == 0.75
    assert result["counted"][0]["where"] == "SKILL.md:3"
    assert result["counted"][0]["places"] == ["SKILL.md:3", "SKILL.md:4", "SKILL.md:5"]


def test_a_replaced_value_counts_once_however_it_is_written(tmp_path):
    # One copy ends a sentence, one is in other capitals: still one email to move out.
    skill = skill_at(tmp_path, "# Report\n\nSend the report to priya@quillonbio.com.\n"
                               "CC Priya@QuillonBio.com on the summary.\n")
    result = separation.score(skill, FakeJudge())
    assert result["count"] == 1 and result["separation"] == 0.75
    [email] = result["counted"]
    assert email["value"] == "priya@quillonbio.com" and email["places"] == ["SKILL.md:3", "SKILL.md:4"]


def test_a_model_or_code_candidate_lists_every_place(tmp_path):
    skill = skill_at(tmp_path, "# Export\n\nUpload to s3://quillon-prod-exports every night.\n"
                               "Check s3://quillon-prod-exports in the morning.\n")
    [bucket] = separation.score(skill, FakeJudge(own=["quillon"]))["counted"]
    assert bucket["source"] == "code" and bucket["places"] == ["SKILL.md:3", "SKILL.md:4"]


def test_places_are_whole_values_not_parts_of_longer_words():
    sources = {"SKILL.md": "Report totals in NOK.\nNOKIA phones are excluded.\nNOK again.\n",
               "notes.md": "Mail priya@quillonbio.com.\n"}
    assert separation.places_of(sources, "NOK") == ["SKILL.md:1", "SKILL.md:3"]
    assert separation.places_of(sources, "priya@quillonbio.com") == ["notes.md:1"]
    assert separation.where(sources, "NOK") == "SKILL.md:1"
    assert separation.places_of(sources, "") == []


def test_one_value_spelt_two_ways_is_one_candidate(tmp_path):
    # The sentence's full stop is not part of the bucket, whether the model or code reads it.
    line = "Archive each run in s3://cobaltri-reports-prod."
    skill = skill_at(tmp_path, f"# Archive\n\n{line}\n")
    judge = FakeJudge(flags=[{"value": "s3://cobaltri-reports-prod", "kind": "host_or_account", "quote": line}],
                      own=["cobaltri"])
    result = separation.score(skill, judge)
    assert result["count"] == 1 and result["counted"][0]["source"] == "both"
    assert separation._same("S3://Cobaltri-Reports-Prod.") == separation._same("s3://cobaltri-reports-prod")


def test_a_value_past_the_judges_budget_is_still_found_by_code(tmp_path):
    filler = "Keep the summary short and plain.\n" * 40
    skill = skill_at(tmp_path, "# Tickets\n\nSummarize the open tickets.\n",
                     {"references/guide.md": filler + "File tickets at quillon.atlassian.net.\n"})
    result = separation.score(skill, FakeJudge(own=["quillon"], budget=400))
    assert result["left_out"] == ["references/guide.md"]
    assert result["count"] == 1 and result["counted"][0]["where"] == "references/guide.md:41"


@pytest.mark.parametrize("items", [
    [],                                                                             # no labels
    [{"item": 1, "label": "own", "reason": ""}],                                    # one missing
    [{"item": 1, "label": "own", "reason": ""}, {"item": 1, "label": "other", "reason": ""},
     {"item": 2, "label": "own", "reason": ""}],                                    # repeated, conflicting
    [{"item": 1, "label": "own", "reason": ""}, {"item": 3, "label": "own", "reason": ""}],  # unknown number
    [{"item": 1, "label": "own", "reason": ""}, {"item": 2, "label": "maybe", "reason": ""}],  # not a label
    [{"item": True, "label": "own", "reason": ""}, {"item": 2, "label": "own", "reason": ""}],
])
def test_only_one_usable_label_per_candidate_is_accepted(items):
    assert separation._labels({"items": items}, 2) is None


def test_a_reply_that_labels_no_candidate_is_asked_again_then_an_error(tmp_path):
    skill = skill_at(tmp_path, "# Export\n\nUpload to s3://quillon-prod-exports every night.\n")
    judge = FakeJudge(own=["quillon"], final=[{"items": []}, {"items": []}])
    result = separation.score(skill, judge)
    assert result["separation"] is None and "did not label every candidate" in result["error"]
    assert len(judge.sent) == 3 and "did not label every candidate exactly once" in judge.sent[2]
    judge = FakeJudge(own=["quillon"], final=[{"items": []}])  # the second reply labels it
    assert separation.score(skill, judge)["count"] == 1


def test_values_in_test_files_and_filler_do_not_count(tmp_path):
    skill = skill_at(tmp_path, "# Slack\n\nSet SLACK_BOT_TOKEN=xoxb-your-bot-token in .env.\n",
                     {"tests/test_notify.py": "OWNER = 'priya.raman@quillonbio.com'\n"})
    result = separation.score(skill, FakeJudge(own=["["]))
    assert result["count"] == 0


# --- In Config Cleanliness -------------------------------------------------------------------------------

from metaskill.evaluate import JUDGED, TASKED, config_cleanliness  # noqa: E402
from metaskill.evaluate.models import Dimension, EvaluationConfig, Severity, Status  # noqa: E402

GOLDEN = Path(__file__).resolve().parents[1] / "metaskill/evaluate/golden/synthetic/ticket-summary/skills"


def test_config_cleanliness_shares_the_runs_judge():
    assert Dimension.CONFIG_CLEANLINESS in JUDGED


def test_any_skill_gets_a_separation_score_with_a_judge(tmp_path):
    skill = skill_at(tmp_path, (
        "# Weekly report\n\n"
        "Write the report for Quillon Bio.\n"
        "File follow-ups in Jira at quillon.atlassian.net.\n"
        "Send questions to priya.raman@quillonbio.com any time.\n"))
    judge = FakeJudge(flags=[{"value": "Quillon Bio", "kind": "organization_or_person",
                              "quote": "Write the report for Quillon Bio."}], own=["quillon"])
    result = config_cleanliness.score(skill, EvaluationConfig(), judge=judge)
    # Separation is the whole dimension, so the score is complete, not partial.
    assert result.status is Status.OK and result.value == 0.75
    assert result.reason == "Separation: 2 values only one organization would use."
    found = [f for f in result.findings if f.source == "config-separation"]
    assert sorted((f.rule, f.location, f.severity) for f in found) == [
        ("fixed-email", "SKILL.md:5", Severity.MEDIUM),
        ("fixed-tenant", "SKILL.md:4", Severity.MEDIUM),
        ("value-to-review", "SKILL.md:3", Severity.INFO)]
    # The report names kinds and places, never the values (as generalize's reports do).
    text = json.dumps([f.to_dict() for f in result.findings], default=str)
    assert "priya.raman" not in text and "quillon.atlassian.net" not in text


def test_a_clean_skill_scores_one(tmp_path):
    skill = skill_at(tmp_path, "# Word count\n\nCount the words in the file the user names.\n")
    result = config_cleanliness.score(skill, EvaluationConfig(), judge=FakeJudge())
    assert result.status is Status.OK and result.value == 1.0


class FakeLlm:
    """Stands in for Hermes' ctx.llm: canned replies in order; an exception is raised."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete_structured(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(text=json.dumps(reply), provider="fake", model=kwargs.get("model") or "main",
                               parsed=None, content_type="text",
                               usage=SimpleNamespace(input_tokens=10, output_tokens=5))


NOTHING_FIXED = {"fixed": [], "settings": []}


def test_separation_runs_on_the_runs_shared_judge_and_asks_for_no_model_of_its_own(tmp_path):
    # Whatever model and provider the user's Hermes uses: no model is forced, so it always works.
    skill = skill_at(tmp_path, "# Word count\n\nCount the words in the file the user names.\n")
    llm, shared = FakeLlm(), FakeJudge()
    result = config_cleanliness.score(skill, EvaluationConfig(judge_model="claude-haiku-4"), llm=llm,
                                      judge=shared)
    assert result.value == 1.0 and len(shared.sent) == 1 and llm.calls == []
    assert result.judge_usage == {}  # the shared judge's tokens are totalled by evaluate
    assert Dimension.CONFIG_CLEANLINESS in JUDGED and Dimension.CONFIG_CLEANLINESS not in TASKED


def test_the_detail_names_the_model_that_ran_separation(tmp_path):
    skill = skill_at(tmp_path, "# Word count\n\nCount the words in the file the user names.\n")
    result = config_cleanliness.score(skill, EvaluationConfig(), llm=FakeLlm(NOTHING_FIXED))
    assert "Separation ran on fake/main; it has been measured on gpt-5.4-mini and gpt-6-luna" in result.detail
    # A judge that cannot say (the fake one) leaves the line out.
    assert "ran on" not in config_cleanliness.score(skill, EvaluationConfig(), judge=FakeJudge()).detail


@pytest.mark.parametrize("judge_model, asked", [("", None), ("claude-haiku-4", "claude-haiku-4")])
def test_without_a_shared_judge_it_runs_on_judge_model(tmp_path, judge_model, asked):
    skill = skill_at(tmp_path, "# Word count\n\nCount the words in the file the user names.\n")
    llm = FakeLlm(NOTHING_FIXED)
    result = config_cleanliness.score(skill, EvaluationConfig(judge_model=judge_model), llm=llm)
    assert result.value == 1.0 and llm.calls[0]["model"] == asked
    assert result.judge_usage["calls"] == 1


def test_nothing_found_in_part_of_a_skill_is_not_a_clean_score(tmp_path):
    skill = skill_at(tmp_path, "# Tickets\n\nSummarize the open tickets.\n",
                     {"references/guide.md": "Keep the summary short and plain.\n" * 40})
    result = config_cleanliness.score(skill, EvaluationConfig(), judge=FakeJudge(budget=400))
    assert result.status is Status.SKIPPED and result.value is None
    assert "larger than the judge's budget" in result.detail and "references/guide.md" in result.detail


def test_a_repeated_value_is_one_finding_that_names_its_other_places(tmp_path):
    skill = skill_at(tmp_path, "# Report\n\nMail priya.raman@quillonbio.com first.\nThen priya.raman@quillonbio.com "
                               "again.\nCopy priya.raman@quillonbio.com on the summary.\n")
    result = config_cleanliness.score(skill, EvaluationConfig(), judge=FakeJudge())
    found = [f for f in result.findings if f.source == "config-separation"]
    assert result.value == 0.75 and len(found) == 1
    assert found[0].location == "SKILL.md:3" and "2 more places, counted once" in found[0].message


def test_without_a_judge_the_dimension_is_skipped_as_before(tmp_path):
    skill = skill_at(tmp_path, "# Word count\n\nCount the words.\n")
    result = config_cleanliness.score(skill, EvaluationConfig())
    assert result.status is Status.SKIPPED and result.value is None
    assert "needs a judge model" in result.reason


@pytest.mark.parametrize("variant, value", [("reference", 1.0), ("hardcoded", 0.0)])
def test_hand_written_evidence_still_decides_and_the_judge_is_not_asked(variant, value):
    judge = FakeJudge()
    result = config_cleanliness.score(Skill.load(GOLDEN / variant), EvaluationConfig(), judge=judge)
    assert result.value == value and result.status is Status.OK
    assert judge.sent == []


def test_reports_record_the_config_cleanliness_version():
    from metaskill.evaluate import rank
    from metaskill.evaluate.models import ReportMeta
    meta = EvaluationConfig().to_meta("t", ["a"], "", "2",
                                      config_cleanliness_version=config_cleanliness.METHOD_VERSION)
    assert meta.config_cleanliness_version == "3"
    assert ReportMeta.from_dict(meta.to_dict()).config_cleanliness_version == "3"
    old = {k: v for k, v in meta.to_dict().items() if k != "config_cleanliness_version"}
    assert ReportMeta.from_dict(old).config_cleanliness_version == ""
    assert "- Config Cleanliness version: 3" in rank.markdown(meta, rank.rank([], EvaluationConfig()))


def test_documentation_findings_are_reported_but_do_not_change_the_score(tmp_path):
    skill = skill_at(tmp_path, "# Word count\n\nCount the words in the file the user names.\n",
                     {"config.schema.json": '{"required":["org"],"properties":{"org":{}}}'})
    result = config_cleanliness.score(skill, EvaluationConfig(), judge=FakeJudge())
    assert result.status is Status.OK and result.value == 1.0
    assert [f.rule for f in result.findings if f.source == "config-checks"] == ["missing-required-description"]
    assert "reported, not scored" in result.detail
