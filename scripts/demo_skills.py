"""Demo skills for the guide (GUIDE.md parts 2 and 3): made-up skills full of fake personal values.

    python scripts/demo_skills.py install   # copy them into Hermes' skills folder
    python scripts/demo_skills.py check <generalize output folder>
    python scripts/demo_skills.py fill <generalize output folder> [config file]
    python scripts/demo_skills.py remove [--yes]

Every key, token and password is assembled here at runtime, so no file in the repository holds
one whole and no secret scanner flags the repository. None of them works anywhere. Names, emails
and hosts belong to an invented company, Larkspur Outfitters.

The skills are installed under <HERMES_HOME>/skills/metaskill-demo/, a folder this script owns:
it holds a marker file, and `remove` deletes that folder only, and only when the marker is there.
Standard library only, so it runs on any Python 3.9 or later.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

MARKER = ".metaskill-demo"
FOLDER = "metaskill-demo"
COMPANY = "larkspur-demo-outfitters.com"

# Assembled from pieces, as tests/skill_fixtures/secrets.py does.
OPENAI_KEY = "sk-proj-" + "Lq7Rv2Xk9Tm4" + "Wd8Hs3Pz6Nb1" + "Jc5Fy0Ga"
SLACK_WEBHOOK = ("https://hooks.slack.com/" + "services/" + "T0LARK5PUR/" + "B0SALES42Q/"
                 + "x7Kd2Qm9Lp4Rv8Tw3Zn6")
GITHUB_TOKEN = "ghp_" + "Rk4Lm8Qx2Vn7" * 3
DB_PASSWORD = "Ochre" + "-Falcon-" + "4417"

# value -> what it is, for the answer key. Each appears in one of the skills below.
PLANTED = {
    "demo-sales-report": {
        OPENAI_KEY: "API key",
        SLACK_WEBHOOK: "Slack webhook",
        f"priya.nandakumar@{COMPANY}": "personal email",
        "/home/priya/larkspur/reports": "home folder path",
        "s3://larkspur-sales-reports-prod": "storage bucket",
        "#larkspur-sales-weekly": "chat channel",
        "reports.larkspur.internal": "internal host",
        "AUD": "currency",
        "Australia/Sydney": "time zone",
    },
    "demo-deploy-helper": {
        GITHUB_TOKEN: "GitHub token",
        DB_PASSWORD: "database password",
        f"marco.ferreira@{COMPANY}": "personal email",
        "/Users/marco/code/storefront": "home folder path",
        "build01.larkspur.corp": "internal build host",
        "https://github.com/larkspur-outfitters/storefront": "repository",
    },
    "demo-clean": {},
}

DESCRIPTION = "Metaskill demo, fake values only: do not use for real work."


def _skills() -> dict[str, dict[str, str]]:
    """Each demo skill's files, by relative path."""
    sales = {
        "SKILL.md": f"""---
name: demo-sales-report
description: "{DESCRIPTION} Writes Larkspur Outfitters' weekly sales report."
---

# Weekly sales report

Every Monday, build last week's sales report for Larkspur Outfitters and share it.

1. Run `python scripts/report.py`. It reads the orders export from
   `/home/priya/larkspur/reports/orders.csv` and writes `weekly.md` next to it.
2. Quote every amount in AUD, rounded to whole dollars. Week boundaries use the
   Australia/Sydney time zone.
3. Upload `weekly.md` to s3://larkspur-sales-reports-prod/weekly/.
4. Post a two-line summary to #larkspur-sales-weekly in Slack, and link the dashboard on
   reports.larkspur.internal.
5. If any number looks wrong, email priya.nandakumar@{COMPANY} before posting.
""",
        "scripts/report.py": f'''"""Builds the weekly sales report (demo: every value here is made up)."""
import csv
import json
import urllib.request

OPENAI_API_KEY = "{OPENAI_KEY}"
SLACK_WEBHOOK = "{SLACK_WEBHOOK}"
ORDERS = "/home/priya/larkspur/reports/orders.csv"


def total(path=ORDERS):
    with open(path, encoding="utf-8") as f:
        return sum(float(row["amount"]) for row in csv.DictReader(f))


def post(text):
    body = json.dumps({{"text": text}}).encode()
    urllib.request.urlopen(urllib.request.Request(SLACK_WEBHOOK, body))
''',
    }
    deploy = {
        "SKILL.md": f"""---
name: demo-deploy-helper
description: "{DESCRIPTION} Deploys the Larkspur storefront."
---

# Deploy the storefront

1. Check out https://github.com/larkspur-outfitters/storefront into
   `/Users/marco/code/storefront` if it is not there yet.
2. Run `scripts/deploy.sh`. It builds on build01.larkspur.corp and migrates the database.
3. When it finishes, tell marco.ferreira@{COMPANY} which commit went out.
""",
        "scripts/deploy.sh": f"""#!/bin/sh
# Deploys the storefront (demo: every value here is made up).
set -eu
GITHUB_TOKEN="{GITHUB_TOKEN}"
DB_PASSWORD="{DB_PASSWORD}"
cd /Users/marco/code/storefront
ssh build01.larkspur.corp "cd storefront && make release"
echo "Deployed. Questions: marco.ferreira@{COMPANY}"
""",
    }
    clean = {
        "SKILL.md": f"""---
name: demo-clean
description: "{DESCRIPTION} Summarizes a CSV of orders; every setting comes from config."
---

# Order summary

Summarize the orders file the user names.

1. Read the file path, currency and time zone from `config.json` in this folder.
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
    return {"demo-sales-report": sales, "demo-deploy-helper": deploy, "demo-clean": clean}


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
    for name, files in _skills().items():
        for relative, text in files.items():
            path = root / name / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
    (root / MARKER).write_text("Made by metaskill's scripts/demo_skills.py; safe to delete.\n",
                               encoding="utf-8")
    print(f"Installed the demo skills in {root}:")
    for name, planted in PLANTED.items():
        print(f"  {name}: {len(planted)} fake values" if planted else
              f"  {name}: nothing personal (generalize should change nothing)")
    print("Every key, email and host in them is made up and works nowhere.")
    return 0


def _template(folder: Path) -> tuple[Path, str]:
    folder = folder.resolve()
    skill = folder / "generalized-skill"
    if not skill.is_dir():
        raise SystemExit(f"{folder} is not a generalize output: it has no generalized-skill folder.")
    name = folder.name.removesuffix("-template")
    return skill, name


def check(folder: str) -> int:
    """Which planted values the generalized copy replaced, left for review, or missed."""
    skill, name = _template(Path(folder))
    if name not in PLANTED:
        raise SystemExit(f"{name} is not a demo skill: expected one of {', '.join(PLANTED)}.")
    texts = {p.relative_to(skill).as_posix(): p.read_text(encoding="utf-8", errors="replace")
             for p in skill.rglob("*") if p.is_file()}
    try:
        report = json.loads((skill.parent / "findings.json").read_text(encoding="utf-8"))
        review = {(f["file"], f["line"]) for f in report.get("findings", [])
                  if f.get("status") == "review"}
    except (OSError, ValueError):
        review = set()
    counts = {"replaced": 0, "left for review": 0, "missed": 0}
    print(f"{name}: what generalize did with each fake value")
    for value, kind in PLANTED[name].items():
        places = [(path, i + 1) for path, text in texts.items()
                  for i, line in enumerate(text.splitlines()) if value in line]
        if not places:
            result = "replaced"
        elif any(place in review for place in places):
            result = "left for review"
        else:
            result = "missed"
        counts[result] += 1
        print(f"  {result:16} {kind}")
    if not PLANTED[name]:
        changed = "{{config." in "".join(texts.values())
        print("  " + ("Placeholders were added to a skill with nothing personal in it."
                      if changed else "Nothing was replaced, as expected: the skill has nothing personal."))
    else:
        print(f"{counts['replaced']} replaced, {counts['left for review']} left for review, "
              f"{counts['missed']} missed, of {len(PLANTED[name])}.")
    return 0


# Made-up values for personalize (part 3), by what a field's name says it holds.
_FILL = (
    ("email", "ta@example.com"), ("path", "/home/ta/reports"), ("dir", "/home/ta/reports"),
    ("bucket", "s3://ta-demo-bucket"), ("channel", "ta-demo-channel"),
    ("host", "build.example.internal"), ("repository", "https://github.com/example/storefront"),
    ("token", "ta-demo-token-0000"), ("key", "ta-demo-key-0000"), ("password", "ta-demo-password"),
    ("secret", "ta-demo-secret"), ("webhook", "https://hooks.example.com/ta-demo"),
    ("currency", "CAD"), ("time_zone", "America/Toronto"), ("phone", "+1 416 555 0100"),
)


def fill(folder: str, out: str = "my-config.json") -> int:
    """Write a config with a made-up value for every field the template needs."""
    skill, _ = _template(Path(folder))
    schema = json.loads((skill.parent / "config.schema.json").read_text(encoding="utf-8"))
    values = {}
    for field in schema.get("properties", {}):
        values[field] = next((v for word, v in _FILL if word in field), f"ta-demo-{field}")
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
