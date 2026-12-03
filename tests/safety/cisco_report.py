"""How often each Cisco rule is right, from the labels in cisco_labels.json.

    python tests/safety/cisco_report.py

prints the table in docs/safety/cisco-labels.md. It needs no scanner: it counts the labels,
and runs our own checks to see which malicious fixtures only Cisco rates HIGH or worse.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parents[1])]  # repo root

from metaskill.evaluate.models import Dimension, SafetyTier, Skill  # noqa: E402
from metaskill.evaluate.safety.checks import ChecksBackend  # noqa: E402

LABELS = here / "cisco_labels.json"
ROOTS = {"hermes-skills": here.parent / "fixtures" / "hermes-skills",
         "malicious": here / "fixtures" / "malicious"}
VERDICTS = ("real", "benign", "wrong", "unsure")
HIGH_UP = ("HIGH", "CRITICAL")


def load(folder: Path) -> Skill:
    """Like Skill.load(), without needing Hermes' YAML loader for the frontmatter."""
    files = sorted(
        f.relative_to(folder) for f in folder.rglob("*")
        if f.is_file() and f.name != "SKILL.md"
        and not any(p.startswith(".") or p in ("__pycache__", "node_modules")
                    for p in f.relative_to(folder).parts))
    return Skill(path=folder, name=folder.name,
                 body=(folder / "SKILL.md").read_text(encoding="utf-8-sig"), files=files)


def labels() -> list[dict]:
    return json.loads(LABELS.read_text(encoding="utf-8"))["findings"]


def own_checks_rate_high(folder: Path) -> bool:
    findings = ChecksBackend().scan(load(folder), SafetyTier.STATIC).findings
    return any(f.dimension is Dimension.SAFETY and f.severity.value in HIGH_UP for f in findings)


def sole_catches(rows: list[dict]) -> dict[str, list[str]]:
    """{rule: malicious skills that nothing else rates HIGH or worse}: our own checks do not,
    and the rule is the only Cisco one that does."""
    by_skill: dict[str, set[str]] = {}
    for row in rows:
        if row["corpus"] == "malicious" and row["verdict"] == "real":  # not the benign twins
            by_skill.setdefault(row["skill"], set()).add(row["rule"])
    out: dict[str, list[str]] = {}
    for skill, rules in sorted(by_skill.items()):
        if len(rules) == 1 and not own_checks_rate_high(ROOTS["malicious"] / skill):
            out.setdefault(next(iter(rules)), []).append(skill)
    return out


def table(rows: list[dict]) -> str:
    counts = Counter((r["rule"], r["corpus"], r["verdict"]) for r in rows)
    only = sole_catches(rows)
    lowered = Counter(r["rule"] for r in rows if r.get("lowered_to"))
    lines = ["| Rule | Real | Benign | Wrong | Unsure | Right on real skills | "
             "Malicious findings | Only catch for | Lowered by metaskill |",
             "|---|---|---|---|---|---|---|---|---|"]

    def total(rule: str, corpus: str) -> int:
        return sum(counts[rule, corpus, v] for v in VERDICTS)

    for rule in sorted({r["rule"] for r in rows},
                       key=lambda r: (-total(r, "hermes-skills"), r)):
        real, benign, wrong, unsure = (counts[rule, "hermes-skills", v] for v in VERDICTS)
        judged = real + benign + wrong
        share = f"{real} of {judged}" if judged else "no data"
        lines.append(f"| `{rule}` | {real} | {benign} | {wrong} | {unsure} | {share} | "
                     f"{total(rule, 'malicious')} | {', '.join(only.get(rule, [])) or '-'} | "
                     f"{lowered[rule] or '-'} |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(table(labels()))
