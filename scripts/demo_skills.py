"""Demo skills for the guide (GUIDE.md parts 2 and 3): realistic skills with fake personal values.

    python scripts/demo_skills.py install   # make them in Hermes' skills folder
    python scripts/demo_skills.py check <generalize output folder>
    python scripts/demo_skills.py fill <generalize output folder> [config file]
    python scripts/demo_skills.py remove [--yes]

Four skills, all for an invented company, Larkspur Outfitters:

- demo-meeting-notes and demo-weekly-review are copies of two skills that ship with Hermes
  (meeting-action-items, weekly-review-planning), copied from the reader's own Hermes install with
  a team's settings written into them where a real team would put them. No skill text is kept in
  this repository.
- demo-incident-runbook is written here: several files, with secrets and settings, and look-alikes
  generalize should leave alone (an example email, public links, an environment variable, a
  placeholder that is already there).
- demo-clean reads every setting from its own config: generalize should change nothing.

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
import sys
from pathlib import Path

MARKER = ".metaskill-demo"
FOLDER = "metaskill-demo"
COMPANY = "larkspur-demo-outfitters.com"
DESCRIPTION = "Metaskill demo, fake values only: do not use for real work."

# Assembled from pieces, as tests/skill_fixtures/secrets.py does.
SLACK_WEBHOOK = ("https://hooks.slack.com/" + "services/" + "T0LARK5PUR/" + "B0ONCALL42/"
                 + "x7Kd2Qm9Lp4Rv8Tw3Zn6")
GITHUB_TOKEN = "ghp_" + "Rk4Lm8Qx2Vn7" * 3
DB_PASSWORD = "Ochre" + "-Falcon-" + "4417"

REPLACED, REVIEW, MISSED = "replaced", "left for review", "missed"

# Values written into copies of skills that ship with Hermes: the line goes after the heading,
# as a team would add a note to a step. Each value: (kind, the result expected).
INJECTED = {
    "demo-meeting-notes": {
        "source": "productivity/meeting-action-items",
        "lines": {
            "### 1. Establish meeting evidence":
                "Pull the notes from s3://larkspur-meeting-notes/raw/ (the export runs nightly at "
                "02:00 Australia/Sydney).",
            "### 4. Reconcile existing records":
                "Our tickets live in Jira at larkspur.atlassian.net, project LRK: search for an "
                "existing LRK-1042-style key before filing a new one.",
            "### 5. Prepare the follow-up package":
                f"Post the follow-up in #larkspur-pm-sync and copy priya.nandakumar@{COMPANY}.",
        },
        "planted": {
            "s3://larkspur-meeting-notes": ("storage bucket", REVIEW),
            "Australia/Sydney": ("time zone", REVIEW),
            "larkspur.atlassian.net": ("company's Jira site", REVIEW),
            "LRK": ("tracker project key", REVIEW),
            "#larkspur-pm-sync": ("chat channel", REVIEW),
            f"priya.nandakumar@{COMPANY}": ("personal email", REPLACED),
        },
    },
    "demo-weekly-review": {
        "source": "productivity/weekly-review-planning",
        "lines": {
            "### 1. Set systems and window":
                "Our week runs Monday to Sunday. The task export is at "
                "/Users/marco/Documents/larkspur/weekly-export.csv.",
            "### 2. Review calendar evidence":
                "Use the team calendar on calendar.larkspur.internal (it needs the VPN).",
            "### 5. Review waiting and commitments":
                "Budget figures are in CAD: flag anything over CAD 500.",
            "### 7. Apply approved updates":
                "Marco Ferreira signs off on the plan before anything is sent.",
            "## Output Shape":
                "Post the finished plan in #larkspur-weekly.",
        },
        "planted": {
            "/Users/marco/Documents/larkspur": ("home folder path", REPLACED),
            "calendar.larkspur.internal": ("internal host", REVIEW),
            "CAD": ("currency", REVIEW),
            "Marco Ferreira": ("person's name", MISSED),
            "#larkspur-weekly": ("chat channel", REVIEW),
        },
    },
}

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


# What each skill holds that `check` reports on: planted values and look-alikes to keep.
PLANTED = {name: spec["planted"] for name, spec in INJECTED.items()}
PLANTED["demo-incident-runbook"] = RUNBOOK_PLANTED
PLANTED["demo-clean"] = {}
KEEP = {"demo-incident-runbook": RUNBOOK_KEEP}


def hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def demo_root() -> Path:
    return hermes_home() / "skills" / FOLDER


def _demo_frontmatter(text: str, name: str) -> str:
    """The copied skill's frontmatter, renamed and marked as a demo."""
    def description(m: re.Match[str]) -> str:
        original = m.group(1).strip().strip('"').replace('"', "'")
        return f'description: "{DESCRIPTION} {original}"'
    text = re.sub(r"(?m)^name:.*$", f"name: {name}", text, count=1)
    return re.sub(r"(?m)^description:(.*)$", description, text, count=1)


def _inject(name: str, spec: dict, skills_root: Path, target: Path) -> str:
    """Copy a skill that ships with Hermes and write the team's settings into it. Returns why
    it could not be made, or ""."""
    source = skills_root / spec["source"]
    skill_md = source / "SKILL.md"
    if source.is_symlink() or not skill_md.is_file():
        return f"Hermes' {spec['source']} skill is not installed"
    text = skill_md.read_text(encoding="utf-8")
    for heading, line in spec["lines"].items():
        at = re.search(rf"(?m)^{re.escape(heading)}[^\n]*\n", text)
        if not at:
            return f"{spec['source']} has changed: no '{heading}' section"
        text = text[:at.end()] + f"\n{line}\n" + text[at.end():]
    shutil.copytree(source, target, symlinks=False,
                    ignore=shutil.ignore_patterns(".*", "__pycache__"))
    (target / "SKILL.md").write_text(_demo_frontmatter(text, name), encoding="utf-8",
                                     newline="\n")
    return ""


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
    made, skipped = [], []
    for name, spec in INJECTED.items():
        why = _inject(name, spec, hermes_home() / "skills", root / name)
        (skipped.append(f"{name}: {why}") if why else made.append(name))
    for name, files in (("demo-incident-runbook", _runbook()), ("demo-clean", _clean())):
        for relative, text in files.items():
            path = root / name / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        made.append(name)
    print(f"Installed the demo skills in {root}:")
    for name in made:
        planted, keep = PLANTED[name], KEEP.get(name, {})
        extra = f", and {len(keep)} look-alikes to keep" if keep else ""
        print(f"  {name}: {len(planted)} fake values{extra}" if planted else
              f"  {name}: nothing personal (generalize should change nothing)")
    for line in skipped:
        print(f"  skipped {line}")
    print("Every key, email and host in them is made up and works nowhere.")
    return 0


def _template(folder: Path) -> tuple[Path, str]:
    folder = folder.resolve()
    skill = folder / "generalized-skill"
    if not skill.is_dir():
        raise SystemExit(f"{folder} is not a generalize output: it has no generalized-skill folder.")
    return skill, folder.name.removesuffix("-template")


def _outcomes(skill: Path) -> tuple[dict[str, str], set[tuple[str, int]]]:
    texts = {p.relative_to(skill).as_posix(): p.read_text(encoding="utf-8", errors="replace")
             for p in skill.rglob("*") if p.is_file()}
    try:
        report = json.loads((skill.parent / "findings.json").read_text(encoding="utf-8"))
        review = {(f["file"], f["line"]) for f in report.get("findings", [])
                  if f.get("status") == "review"}
    except (OSError, ValueError):
        review = set()
    return texts, review


def _result(value: str, texts: dict[str, str], review: set[tuple[str, int]]) -> str:
    places = [(path, i + 1) for path, text in texts.items()
              for i, line in enumerate(text.splitlines()) if value in line]
    if not places:
        return REPLACED
    return REVIEW if any(place in review for place in places) else MISSED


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


def fill(folder: str, out: str = "my-config.json") -> int:
    """Write a config with a made-up value for every field the template needs."""
    skill, _ = _template(Path(folder))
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
    for name in ("metaskill-output", "evaluation-reports", "my-config.json"):
        path = Path(name)
        if not path.exists() or path.is_symlink():
            continue
        if not assume_yes:
            answer = input(f"Delete {path.resolve()} (written by the guide)? [y/N] ")
            if answer.strip().lower() not in ("y", "yes"):
                continue
        shutil.rmtree(path) if path.is_dir() else path.unlink()
        print(f"Removed {path}.")
    print("If you changed any settings, type /metaskill settings reset in Hermes.")
    return 0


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
