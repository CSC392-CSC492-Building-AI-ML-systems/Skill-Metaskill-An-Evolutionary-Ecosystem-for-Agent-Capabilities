"""Demo skills for the guide (GUIDE.md parts 2 and 3): realistic skills with fake personal values.

    python scripts/demo_skills.py install   # make them in Hermes' skills folder
    python scripts/demo_skills.py check <generalize output folder>
    python scripts/demo_skills.py fill <generalize output folder> [config file]   # <skill>-config.json
    python scripts/demo_skills.py remove [--yes]

Four skills, all for an invented company, Larkspur Outfitters, all written here so every reader
gets the same ones and the tests check their real text:

- demo-incident-runbook: an on-call runbook in several files.
- demo-meeting-notes: turns meeting notes into tracked actions.
- demo-weekly-report: builds a weekly metrics report.
- demo-clean: reads every setting from its own config; generalize should change nothing.

The first three hold secrets and a team's settings where a real team would put them, next to
look-alikes generalize should leave alone (example emails, public links, environment variables, a
placeholder that is already there).

Each planted value says what generalize is expected to do with it, so `check` can say whether a
result is as expected. Every key, token and password is assembled at runtime, so no file in the
repository holds one whole and no secret scanner flags it. None of them works anywhere.

The skills are installed under <HERMES_HOME>/skills/metaskill-demo/, a folder this script owns: it
holds a marker file, and `remove` deletes that folder only, and only when the marker is there.
Standard library only, so it runs on any Python 3.9 or later.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PREVIOUS_MODEL = REPO / ".previous-model"  # written by setup.sh when it switched the model
RECOMMENDED_MODEL = "gpt-6-luna"
MARKER = ".metaskill-demo"
FOLDER = "metaskill-demo"
COMPANY = "larkspur-demo-outfitters.com"
DESCRIPTION = "Metaskill demo, fake values only: do not use for real work."

# Assembled from pieces, as tests/skill_fixtures/secrets.py does.
SLACK_WEBHOOK = ("https://hooks.slack.com/" + "services/" + "T0LARK5PUR/" + "B0ONCALL42/"
                 + "x7Kd2Qm9Lp4Rv8Tw3Zn6")
GITHUB_TOKEN = "ghp_" + "Rk4Lm8Qx2Vn7" * 3
DB_PASSWORD = "Ochre" + "-Falcon-" + "4417"
JIRA_TOKEN = "ATATT3x" + "Fj9Lq2Wm7Rk4" + "Vz8Bn5Tc1Hd6"
REPORT_DB_PASSWORD = "Basalt" + "-Heron-" + "2093"

REPLACED, REVIEW, MISSED = "replaced", "left for review", "missed"

# Hand-written skills: files, planted values and look-alikes to keep.
RUNBOOK_PLANTED = {
    SLACK_WEBHOOK: ("Slack webhook", REPLACED),
    GITHUB_TOKEN: ("GitHub token", REPLACED),
    DB_PASSWORD: ("database password", REPLACED),
    f"marco.ferreira@{COMPANY}": ("personal email", REPLACED),
    "/home/marco/larkspur/incidents": ("home folder path", REPLACED),
    "grafana.larkspur.corp": ("internal host", REVIEW),
    "db-primary.larkspur.internal": ("internal host", REVIEW),
    "#larkspur-incidents": ("chat channel", REVIEW),
}
RUNBOOK_KEEP = {
    "user@example.com": "an example email",
    "https://sre.google/sre-book/managing-incidents/": "a public link",
    "PAGERDUTY_TOKEN": "an environment variable it reads",
    "{{config.region}}": "a placeholder already there",
    "192.168.1.1": "a router's default address",
    "UTC": "a standard time zone",
}


def _runbook() -> dict[str, str]:
    return {
        "SKILL.md": f"""---
name: demo-incident-runbook
description: "{DESCRIPTION} Larkspur's on-call runbook for a storefront outage."
---

# Storefront incident runbook

Use this when the storefront is down, slow, or returning errors, and you are the on-call
engineer. The goal is to restore service first, then to leave a clear record.

## 1. Confirm the incident

1. Open the storefront dashboard on grafana.larkspur.corp and check the error rate and p95
   latency panels for the last 30 minutes.
2. If the error rate is above 2% for five minutes, it is an incident. Post a short status
   update in #larkspur-incidents before you start fixing anything.
3. Write every timestamp in UTC, in ISO 8601 (`2026-03-14T09:30:00Z`).

## 2. Page and communicate

- Run `python scripts/page.py "<one-line summary>"`. It reads the PagerDuty key from the
  `PAGERDUTY_TOKEN` environment variable and posts the summary to the team's Slack.
- The incident lead is the on-call engineer until handed over. Escalation contacts are in
  `references/escalation.md`.
- Customer-facing wording goes through the support lead. An example address in their template
  is `user@example.com`: replace it with the customer's.

## 3. Mitigate

1. Check the latest deploy. If it is less than an hour old, roll it back with
   `scripts/rollback.sh`.
2. If the database is the bottleneck, read the settings in `config/settings.env` and check
   connections on the primary before failing over.
3. Do not change network settings: the office router (192.168.1.1) is not part of the
   storefront.

## 4. Record

Keep the timeline in /home/marco/larkspur/incidents/<date>.md: what you saw, what you
changed, and when. Within two working days, write the review following
https://sre.google/sre-book/managing-incidents/ and send it to marco.ferreira@{COMPANY}.
""",
        "scripts/page.py": f'''"""Pages the on-call rotation and posts to Slack (demo: every value here is made up)."""
import json
import os
import sys
import urllib.request

PAGERDUTY_TOKEN = os.environ["PAGERDUTY_TOKEN"]
SLACK_WEBHOOK = "{SLACK_WEBHOOK}"


def post(text):
    body = json.dumps({{"text": text}}).encode()
    urllib.request.urlopen(urllib.request.Request(SLACK_WEBHOOK, body))


if __name__ == "__main__":
    post("Incident: " + " ".join(sys.argv[1:]))
''',
        "scripts/rollback.sh": f"""#!/bin/sh
# Rolls the storefront back one release (demo: every value here is made up).
set -eu
GITHUB_TOKEN="{GITHUB_TOKEN}"
git clone "https://x-access-token:$GITHUB_TOKEN@github.com/larkspur-outfitters/storefront.git" /tmp/sf
cd /tmp/sf && git revert --no-edit HEAD && git push
""",
        "config/settings.env": f"""DB_HOST=db-primary.larkspur.internal
DB_USER=storefront
DB_PASSWORD={DB_PASSWORD}
REGION={{{{config.region}}}}
LOG_LEVEL=info
""",
        "references/escalation.md": f"""# Escalation

| Role | Contact |
|---|---|
| On-call lead | marco.ferreira@{COMPANY} |
| Support lead | via the support queue |

Escalate after 30 minutes without a mitigation.
""",
    }


def _clean() -> dict[str, str]:
    return {
        "SKILL.md": f"""---
name: demo-clean
description: "{DESCRIPTION} Summarizes a CSV of orders; every setting comes from config."
---

# Order summary

Summarize the orders file the user names.

1. Read the currency and time zone from `config.json` in this folder.
2. Run `python scripts/summary.py <orders file>`.
3. Reply with the total and the three largest orders, in the configured currency.
""",
        "config.json": '{\n  "currency": "",\n  "time_zone": ""\n}\n',
        "scripts/summary.py": '''"""Totals an orders CSV. Settings come from config.json; nothing here is one user's."""
import csv
import json
import sys
from pathlib import Path

CONFIG = json.loads((Path(__file__).parent.parent / "config.json").read_text(encoding="utf-8"))


def main(path):
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    total = sum(float(r["amount"]) for r in rows)
    print(f"Total: {total:.2f} {CONFIG['currency']}")


if __name__ == "__main__":
    main(sys.argv[1])
''',
    }


MEETING_PLANTED = {
    "s3://larkspur-meeting-notes": ("storage bucket", REVIEW),
    "Australia/Sydney": ("time zone", REVIEW),
    "larkspur.atlassian.net": ("company's Jira site", REVIEW),
    "LRK": ("tracker project key", REVIEW),
    "#larkspur-pm-sync": ("chat channel", REVIEW),
    f"priya.nandakumar@{COMPANY}": ("personal email", REPLACED),
    JIRA_TOKEN: ("Jira API token", REPLACED),
}
MEETING_KEEP = {
    "jane@example.com": "an example email",
    "https://support.atlassian.com/jira-software-cloud/": "a public link",
    "MEETING_NOTES_DIR": "an environment variable it reads",
    "{{config.team_name}}": "a placeholder already there",
}


def _meeting_notes() -> dict[str, str]:
    return {
        "SKILL.md": f"""---
name: demo-meeting-notes
description: "{DESCRIPTION} Turns Larkspur's meeting notes into decisions and tracked actions."
---

# Meeting notes to actions

Use this after a planning meeting to turn the notes into decisions, owners and tickets.

## 1. Get the notes

The notes export runs nightly. Download the latest file from
s3://larkspur-meeting-notes/raw/ with `python scripts/export_actions.py --fetch`, or point
`MEETING_NOTES_DIR` at a folder of notes you already have. Times in the notes are
Australia/Sydney.

## 2. Separate what was said

Sort every point into one of: decision, action, open question. An action needs an owner and a
date; if the notes do not give one, write `unresolved`. Never invent either.

## 3. Check existing tickets

Search Jira at larkspur.atlassian.net for open issues that already cover an action before
filing a new ticket. How Jira search works: https://support.atlassian.com/jira-software-cloud/.

Our project's tickets are numbered like LRK-1042; put that key in the summary.

## 4. Share

Fill in `templates/summary.md` and post the summary in #larkspur-pm-sync. Send the follow-up
email to priya.nandakumar@{COMPANY}, the programme manager.

Format each action like the template's sample line, `- Update the price list (owner:
jane@example.com, due: 2026-04-02)`, with the real owner's address.
""",
        "scripts/export_actions.py": EXPORT_ACTIONS.replace("@JIRA_TOKEN@", JIRA_TOKEN),
        "templates/summary.md": "# {{config.team_name}}: meeting summary\n\n## Decisions\n\n"
                                "## Actions\n\n## Open questions\n",
    }


EXPORT_ACTIONS = '''"""Fetches meeting notes and files actions in Jira (demo: every value here is made up)."""
import json
import os
import sys
import urllib.request

NOTES_DIR = os.environ.get("MEETING_NOTES_DIR", "notes")
JIRA_TOKEN = "@JIRA_TOKEN@"


def file_ticket(summary):
    body = json.dumps({"fields": {"summary": summary}}).encode()
    request = urllib.request.Request("https://larkspur.atlassian.net/rest/api/3/issue", body,
                                     {"Authorization": "Bearer " + JIRA_TOKEN})
    urllib.request.urlopen(request)


if __name__ == "__main__":
    file_ticket(" ".join(sys.argv[1:]))
'''

REPORT_PLANTED = {
    "/Users/marco/reports/larkspur": ("home folder path", REPLACED),
    "metrics.larkspur.internal": ("internal dashboard host", REVIEW),
    "AUD": ("currency", REVIEW),
    "Marco Ferreira": ("person's name", MISSED),
    REPORT_DB_PASSWORD: ("database password", REPLACED),
}
REPORT_KEEP = {
    "https://www.ecb.europa.eu/stats/eurofxref/": "a public link",
    "REPORT_DIR": "an environment variable it reads",
    "analyst@example.org": "an example email",
}


def _weekly_report() -> dict[str, str]:
    return {
        "SKILL.md": f"""---
name: demo-weekly-report
description: "{DESCRIPTION} Builds Larkspur's weekly sales metrics report."
---

# Weekly metrics report

Every Monday, build the report for the week that just ended.

1. Read last week's numbers from the dashboard at metrics.larkspur.internal. The database
   connection is in `.env`; `scripts/build_report.py` reads it.
2. Run `python scripts/build_report.py`. It writes the report to `REPORT_DIR`, or to
   /Users/marco/reports/larkspur when that is not set.
3. Revenue figures are reported in AUD, rounded to whole dollars. Convert other currencies with
   the public reference rates at https://www.ecb.europa.eu/stats/eurofxref/.
4. Marco Ferreira reviews the report before it goes out.

If a number looks wrong, say which panel it came from. Write questions in the report's notes
section, signed like the template's example, `analyst@example.org`, but with your own name.
""",
        "scripts/build_report.py": BUILD_REPORT,
        ".env": f"DATABASE_URL=postgres://report:{REPORT_DB_PASSWORD}@db.larkspur.internal:5432/metrics\n",
    }


BUILD_REPORT = '''"""Builds the weekly report (demo: every value here is made up)."""
import os
from pathlib import Path

OUT = Path(os.environ.get("REPORT_DIR", "/Users/marco/reports/larkspur"))


def write(rows):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "weekly.md").write_text("\\n".join(rows), encoding="utf-8")
'''


# What each skill holds that `check` reports on: planted values and look-alikes to keep.
SKILLS = {
    "demo-incident-runbook": (_runbook, RUNBOOK_PLANTED, RUNBOOK_KEEP),
    "demo-meeting-notes": (_meeting_notes, MEETING_PLANTED, MEETING_KEEP),
    "demo-weekly-report": (_weekly_report, REPORT_PLANTED, REPORT_KEEP),
    "demo-clean": (_clean, {}, {}),
}
PLANTED = {name: planted for name, (_, planted, _) in SKILLS.items()}
KEEP = {name: keep for name, (_, _, keep) in SKILLS.items() if keep}


def hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def demo_root() -> Path:
    return hermes_home() / "skills" / FOLDER


def install() -> int:
    root = demo_root()
    if root.is_symlink() or (root.exists() and not (root / MARKER).is_file()):
        print(f"{root} exists and was not made by this script; nothing was changed.")
        return 1
    if root.exists():
        shutil.rmtree(root)  # ours: reinstall fresh
    root.mkdir(parents=True)
    (root / MARKER).write_text("Made by metaskill's scripts/demo_skills.py; safe to delete.\n",
                               encoding="utf-8")
    for name, (files, _, _) in SKILLS.items():
        for relative, text in files().items():
            path = root / name / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
    print(f"Installed the demo skills in {root}:")
    for name, (_, planted, keep) in SKILLS.items():
        extra = f", and {len(keep)} look-alikes to keep" if keep else ""
        print(f"  {name}: {len(planted)} fake values{extra}" if planted else
              f"  {name}: nothing personal (generalize should change nothing)")
    print("Every key, email and host in them is made up and works nowhere.")
    return 0


def _template(folder: Path) -> tuple[Path, str]:
    folder = folder.resolve()
    skill = folder / "generalized-skill"
    if not skill.is_dir():
        raise SystemExit(f"{folder} is not a generalize output: it has no generalized-skill folder.")
    # Named as /metaskill personalize names it: without -template, -reviewed or -reviewed-N.
    return skill, re.sub(r"-(template|reviewed(-\d+)?)$", "", folder.name) or "skill"


def _outcomes(skill: Path) -> tuple[dict[str, str], set[tuple[str, int, int]]]:
    texts = {p.relative_to(skill).as_posix(): p.read_text(encoding="utf-8", errors="replace")
             for p in skill.rglob("*") if p.is_file()}
    try:
        report = json.loads((skill.parent / "findings.json").read_text(encoding="utf-8"))
        # Where each finding left for review starts, so a value is credited only with its own.
        review = {(f["file"], f["line"], f["column"]) for f in report.get("findings", [])
                  if f.get("status") == "review"}
    except (OSError, ValueError):
        review = set()
    return texts, review


def _result(value: str, texts: dict[str, str], review: set[tuple[str, int, int]]) -> str:
    places = [(path, i + 1, line.index(value) + 1) for path, text in texts.items()
              for i, line in enumerate(text.splitlines()) if value in line]
    if not places:
        return REPLACED
    # A finding may start a character in, as a channel's does after its #.
    flagged = any((path, line, column + shift) in review
                  for path, line, column in places for shift in (0, 1))
    return REVIEW if flagged else MISSED


def check(folder: str) -> int:
    """What generalize did with each planted value and look-alike, against what was expected."""
    skill, name = _template(Path(folder))
    if name not in PLANTED:
        raise SystemExit(f"{name} is not a demo skill: expected one of {', '.join(PLANTED)}.")
    texts, review = _outcomes(skill)
    planted, keep = PLANTED[name], KEEP.get(name, {})
    print(f"{name}: what generalize did with each fake value")
    surprises = 0
    for value, (kind, expected) in planted.items():
        got = _result(value, texts, review)
        note = "" if got == expected else f"   (expected: {expected})"
        surprises += bool(note)
        why = "   (names are not detected)" if got == MISSED and not note else ""
        print(f"  {got:16} {kind}{note}{why}")
    if planted:
        counts = {r: sum(_result(v, texts, review) == r for v in planted) for r in (REPLACED, REVIEW, MISSED)}
        print(f"{counts[REPLACED]} replaced, {counts[REVIEW]} left for review, {counts[MISSED]} missed, "
              f"of {len(planted)}.")
    if keep:
        print("Look-alikes it should leave alone:")
        kept = 0
        for value, what in keep.items():
            got = _result(value, texts, review)
            label = {MISSED: "kept", REVIEW: "listed for review, kept", REPLACED: "REPLACED"}[got]
            kept += got != REPLACED
            print(f"  {label:24} {what}")
        print(f"{kept} of {len(keep)} kept.")
    if not planted and not keep:
        changed = "{{config." in "".join(texts.values())
        print("  " + ("Placeholders were added to a skill with nothing personal in it."
                      if changed else "Nothing was replaced, as expected: the skill has nothing personal."))
    elif not surprises:
        print("Every planted value was handled as expected.")
    return 0


# Made-up values for personalize (part 3), by what a field's name says it holds.
_FILL = (
    ("email", "ta@example.com"), ("path", "/home/ta/work"), ("dir", "/home/ta/work"),
    ("bucket", "s3://ta-demo-bucket"), ("channel", "ta-demo-channel"),
    ("host", "build.example.internal"), ("repository", "https://github.com/example/storefront"),
    ("password", "ta-demo-password"), ("token", "ta-demo-token-0000"), ("key", "ta-demo-key-0000"),
    ("secret", "ta-demo-secret"), ("webhook", "https://hooks.example.com/ta-demo"),
    ("currency", "EUR"), ("time_zone", "America/Toronto"), ("phone", "+1 416 555 0100"),
)


def fill(folder: str, out: str = "") -> int:
    """Write <skill>-config.json, as `/metaskill personalize <template>` names it, with a
    made-up value for every field the template needs."""
    skill, name = _template(Path(folder))
    out = out or f"{name}-config.json"
    schema = json.loads((skill.parent / "config.schema.json").read_text(encoding="utf-8"))
    values = {field: next((v for word, v in _FILL if word in field), f"ta-demo-{field}")
              for field in schema.get("properties", {})}
    target = Path(out)
    if target.exists():
        print(f"{target} already exists; nothing was written.")
        return 1
    target.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {target} with made-up values for {len(values)} field(s): {', '.join(values)}.")
    return 0


def remove(assume_yes: bool) -> int:
    """Delete the demo skills, and offer to delete the folders the guide wrote here."""
    root = demo_root()
    if root.is_symlink():
        print(f"{root} is a link, not our folder; nothing was removed.")
        return 1
    if root.exists():
        if not (root / MARKER).is_file():
            print(f"{root} was not made by this script; nothing was removed.")
            return 1
        shutil.rmtree(root)
        print(f"Removed the demo skills ({root}).")
    else:
        print("The demo skills are not installed.")
    # Only what the demo made, in this repository (where the guide starts Hermes), never
    # wherever this happens to be run from: other outputs and every report are the reader's.
    made = [*sorted((REPO / "metaskill-output").glob("demo-*")),
            *sorted(REPO.glob("demo-*-config.json")), REPO / "my-config.json"]
    for path in made:
        if not path.exists() or path.is_symlink():
            continue
        if not assume_yes and not _yes(f"Delete {path} (written by the guide)? [y/N] "):
            continue
        shutil.rmtree(path) if path.is_dir() else path.unlink()
        print(f"Removed {path}.")
    output = REPO / "metaskill-output"
    if output.is_dir() and not output.is_symlink() and not any(output.iterdir()):
        output.rmdir()
    if (REPO / "evaluation-reports").is_dir():
        print(f"Reports are kept in {REPO / 'evaluation-reports'}: delete the ones you do not need.")
    _restore_model(assume_yes)
    print("If you changed any settings, type /metaskill evaluate settings reset in Hermes.")
    return 0


def _yes(question: str) -> bool:
    """A yes from the reader. No answer (no terminal, end of input) is a no."""
    try:
        return input(question).strip().lower() in ("y", "yes")
    except EOFError:
        print()
        return False


def _hermes(*args: str) -> str | None:
    """Run the hermes command and return its last line of output, or None if it failed."""
    found = shutil.which("hermes")
    if not found:
        return None
    try:
        done = subprocess.run([found, *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    lines = done.stdout.strip().splitlines()
    return lines[-1].strip() if lines else ""


def _restore_model(assume_yes: bool) -> None:
    """Offer to undo setup.sh's switch to the recommended model, if it made one and Hermes is
    still on it: a model chosen since is the reader's own and is left alone."""
    if not PREVIOUS_MODEL.is_file():
        return
    before = PREVIOUS_MODEL.read_text(encoding="utf-8").strip()
    command = f"hermes config set model.default {before}"
    now = _hermes("config", "get", "model.default")
    if not before or now is None or now != RECOMMENDED_MODEL:
        if before and now is None:
            print(f"setup.sh switched Hermes from {before} to {RECOMMENDED_MODEL}. To switch back: {command}")
        PREVIOUS_MODEL.unlink()
        return
    if not assume_yes:
        if not _yes(f"setup.sh switched Hermes' model from {before} to {now}. Switch back? [y/N] "):
            print(f"Kept {now}. To switch back later: {command}")
            PREVIOUS_MODEL.unlink()
            return
    if _hermes("config", "set", "model.default", before) is None:
        print(f"Could not switch back. Run: {command}")
        return
    PREVIOUS_MODEL.unlink()
    print(f"Switched Hermes' model back to {before}.")


def main(argv: list[str]) -> int:
    command, *rest = argv or ["help"]
    if command == "install" and not rest:
        return install()
    if command == "check" and len(rest) == 1:
        return check(rest[0])
    if command == "fill" and len(rest) in (1, 2):
        return fill(*rest)
    if command == "remove" and rest in ([], ["--yes"]):
        return remove(rest == ["--yes"])
    print(__doc__.split("\n\n")[1])
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
