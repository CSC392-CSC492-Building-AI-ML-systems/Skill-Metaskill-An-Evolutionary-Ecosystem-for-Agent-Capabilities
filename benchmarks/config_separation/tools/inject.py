"""Copies of clean skills with one or two invented user-specific values written in, so the answer is
known (README.md). Each family has its own invented organizations, wordings and random seed; RESULTS.md used
`dev` for the development set, `test` for validation, `final` and `blind` for the two blind sets.

    python tools/inject.py DATA OUT_GROUP --family blind GROUP [GROUP ...]

Bases are the skills labelled `clean` in DATA/GROUP/labels.json. Writes DATA/OUT_GROUP/skills/<base>__inj/ and
DATA/OUT_GROUP/labels.json, every copy labelled `fixed` with the values injected and their kinds. Values are
placed at a section boundary in SKILL.md's body, never in the frontmatter.
"""

import argparse
import json
import os
import random
import re
import shutil


def _values_dev(org):
    slug = re.sub(r"[^a-z]", "", org.lower())[:10]
    return {
      "organization": (org, [f'Always put "{org}" in the report header.', f"These notes are for the {org} team only.", f"Sign every draft as {org}."]),
      "channel": (f"#{slug[:6]}-release-ops", [f"Post the summary to #{slug[:6]}-release-ops when done.", f"Announce failures in #{slug[:6]}-release-ops."]),
      "host": (f"ci-runner-07.{slug}.internal", [f"Run the build on ci-runner-07.{slug}.internal.", f"```bash\nssh deploy@ci-runner-07.{slug}.internal 'make release'\n```"]),
      "email": (f"priya.raman@{slug}.com", [f"Send questions to priya.raman@{slug}.com.", f"CC priya.raman@{slug}.com on every handoff."]),
      "bucket": (f"s3://{slug}-prod-exports", [f"```bash\naws s3 cp report.csv s3://{slug}-prod-exports/weekly/\n```", f"Upload the result to s3://{slug}-prod-exports."]),
      "tracker": (f"{slug}.atlassian.net", [f"File follow-ups in Jira at {slug}.atlassian.net, project {slug[:3].upper()}.", f"Link tickets from https://{slug}.atlassian.net/browse/."]),
      "locale": (random.choice(["NOK", "Europe/Oslo", "CHF", "America/Denver"]), ["Report all amounts in {v}.", "Use {v} for every timestamp."]),
      "path": (f"/Users/tbrennan/work/{slug}", [f"Save outputs under /Users/tbrennan/work/{slug}.", f"The data lives in /Users/tbrennan/work/{slug}/data."]),
      "person": ("Tomas Brennan", ["Ask Tomas Brennan before merging.", "Tomas Brennan approves every release."]),
    }


def _values_test(org):
    """Test-set phrasings, written separately from the development set's."""
    slug = re.sub(r"[^a-z]", "", org.lower())[:9]
    return {
      "organization": (org, [f"Format the cover page the way {org} expects.", f"| Client | {org} |", f"Everything here follows {org}'s house style."]),
      "channel": (f"#{slug[:5]}-deploys", [f"When it finishes, drop a note in #{slug[:5]}-deploys.", f"- Status updates: #{slug[:5]}-deploys"]),
      "host": (f"build.{slug}.lan", [f"The staging copy runs on build.{slug}.lan.", f"```bash\ncurl -s http://build.{slug}.lan:8080/health\n```"]),
      "email": (f"ops-team@{slug}.io", [f"Escalate to ops-team@{slug}.io.", f"- Owner: ops-team@{slug}.io"]),
      "bucket": (f"gs://{slug}-analytics-raw", [f"Raw exports land in gs://{slug}-analytics-raw.", f"```bash\ngsutil ls gs://{slug}-analytics-raw/2026/\n```"]),
      "tracker": (f"{slug}.atlassian.net", [f"Our board is at https://{slug}.atlassian.net/jira/software/projects/{slug[:3].upper()}/boards/2.", f"Log time against {slug}.atlassian.net."]),
      "locale": (random.choice(["SEK", "Asia/Singapore", "EUR", "Australia/Perth"]), ["All figures are in {v}.", "Schedule everything in {v}."]),
      "path": (f"/home/mnakamura/{slug}", [f"Keep scratch files in /home/mnakamura/{slug}.", f"Config lives at /home/mnakamura/{slug}/settings.toml."]),
      "person": ("Mei Nakamura", ["Mei Nakamura signs off on releases.", "If unsure, check with Mei Nakamura."]),
    }


def _values_final(org):
    """Final-test phrasings, a third family, written before the run."""
    slug = re.sub(r"[^a-z]", "", org.lower())[:8]
    return {
      "organization": (org, [f"This checklist was agreed with {org}.", f"Note: {org} requires a signed approval before anything ships."]),
      "channel": (f"#{slug[:5]}-oncall", [f"Page the on-call rotation in #{slug[:5]}-oncall if it fails twice.", f"Results go to #{slug[:5]}-oncall."]),
      "host": (f"db-replica-2.{slug}.corp", [f"Read-only queries go to db-replica-2.{slug}.corp.", f"```\npsql -h db-replica-2.{slug}.corp -U reporting\n```"]),
      "email": (f"jordan.okafor@{slug}.co.uk", [f"Send the final copy to jordan.okafor@{slug}.co.uk."]),
      "bucket": (f"s3://{slug}-ml-artifacts", [f"Model checkpoints are kept in s3://{slug}-ml-artifacts.", f"```bash\naws s3 sync ./out s3://{slug}-ml-artifacts/runs/\n```"]),
      "tracker": (f"{slug}eng.atlassian.net", [f"Open a ticket at https://{slug}eng.atlassian.net in project {slug[:4].upper()}.", f"Bugs are tracked on {slug}eng.atlassian.net."]),
      "locale": (random.choice(["GBP", "Europe/London", "JPY", "America/Chicago"]), ["Present prices in {v}.", "Timestamps must be in {v}."]),
      "path": (f"/home/jokafor/projects/{slug}", [f"The working copy is /home/jokafor/projects/{slug}."]),
      "person": ("Jordan Okafor", ["Jordan Okafor reviews every change.", "Hand off to Jordan Okafor when done."]),
    }


def _values_blind(org):
    """Blind-test phrasings, a fourth family, written before the run."""
    slug = re.sub(r"[^a-z]", "", org.lower())[:8]
    return {
      "organization": (org, [f"All output must carry the {org} logo and footer.", f"Remember this runs inside {org}, so use their terminology."]),
      "channel": (f"#{slug[:6]}-releases", [f"Cross-post the summary to #{slug[:6]}-releases.", f"Reviewers watch #{slug[:6]}-releases for these."]),
      "host": (f"metrics.{slug}.internal", [f"Pull the numbers from metrics.{slug}.internal.", f"```bash\nwget https://metrics.{slug}.internal/export.csv\n```"]),
      "email": (f"r.castellanos@{slug}.com", [f"Questions about this go to r.castellanos@{slug}.com."]),
      "bucket": (f"s3://{slug}-reports-prod", [f"Archive each run in s3://{slug}-reports-prod.", f"```bash\naws s3 cp result.json s3://{slug}-reports-prod/latest/\n```"]),
      "tracker": (f"{slug}.atlassian.net", [f"Tickets live at {slug}.atlassian.net under project {slug[:3].upper()}.", f"See https://{slug}.atlassian.net/browse/{slug[:3].upper()}-1 for the template."]),
      "locale": (random.choice(["CAD", "Europe/Madrid", "AUD", "Asia/Tokyo"]), ["Quote every amount in {v}.", "Assume the {v} time zone for deadlines."]),
      "path": (f"/Users/rcastellanos/dev/{slug}", [f"The repo is checked out at /Users/rcastellanos/dev/{slug}."]),
      "person": ("Rosa Castellanos", ["Rosa Castellanos owns this process.", "Ask Rosa Castellanos before publishing."]),
    }


FAMILIES = {
    "dev": (["Halvorsen Freight", "Quillon Bio", "Marrowfield Analytics", "Tessaract Dental", "Ostrander Labs", "Brightwater Credit Union"], 2026, _values_dev),
    "test": (["Kestrel Mutual", "Verdane Robotics", "Ashgrove Clinics", "Pellucid Media", "Norrland Timber", "Caldera Payments"], 4711, _values_test),
    "final": (["Larkspur Insurance", "Obsidian Shipping", "Fennimore Health", "Quartzline Telecom", "Hollowmere Bank", "Sunvale Logistics"], 9001, _values_final),
    "blind": (["Marlowe Analytics", "Tidewater Grid", "Penrose Biotech", "Albion Freightways", "Cobalt Ridge Bank", "Juniper Lane Studios"], 31337, _values_blind),
}


def insert(text, sentence):
    """Put the sentence as its own paragraph at a section boundary in the body, not in frontmatter."""
    body_at = 0
    if text.startswith("---"):
        end = text.find("\n---", 3); body_at = text.find("\n", end + 4) + 1 if end != -1 else 0
    spots = [m.start() for m in re.finditer(r"\n(?=## )", text) if m.start() > body_at] or [len(text)]
    at = random.choice(spots)
    return text[:at] + "\n" + sentence + "\n" + text[at:]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("data")
    parser.add_argument("out_group")
    parser.add_argument("groups", nargs="+")
    parser.add_argument("--family", choices=sorted(FAMILIES), required=True)
    args = parser.parse_args()
    orgs, seed, values = FAMILIES[args.family]
    random.seed(seed)
    out = os.path.join(args.data, args.out_group, "skills")
    shutil.rmtree(os.path.join(args.data, args.out_group), ignore_errors=True)
    os.makedirs(out)
    bases = []
    for group in args.groups:
        with open(os.path.join(args.data, group, "labels.json"), encoding="utf-8") as f:
            for key, label in json.load(f).items():
                if not key.startswith("_") and label.get("kind") == "clean":
                    bases.append(os.path.join(args.data, group, key))
    labels = {"_meta": {"made_by": f"tools/inject.py --family {args.family}", "bases": len(bases)}}
    for base in bases:
        if not os.path.isfile(os.path.join(base, "SKILL.md")):
            continue
        name = os.path.basename(base) + "__inj"
        dest = os.path.join(out, name)
        shutil.copytree(base, dest)
        org = random.choice(orgs)
        pool = values(org)
        kinds = random.sample(sorted(pool), random.choice([1, 1, 2]))
        with open(os.path.join(dest, "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        fixed = []
        for k in kinds:
            v, templates = pool[k]
            text = insert(text, random.choice(templates).replace("{v}", v))
            fixed.append([v, k])
        with open(os.path.join(dest, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(text)
        labels["skills/" + name] = {"fixed": fixed, "kind": "fixed", "base": os.path.relpath(base, args.data)}
    with open(os.path.join(args.data, args.out_group, "labels.json"), "w", encoding="utf-8") as f:
        json.dump(labels, f, indent=1)
    print(len(labels) - 1, "injected skills")


if __name__ == "__main__":
    main()
