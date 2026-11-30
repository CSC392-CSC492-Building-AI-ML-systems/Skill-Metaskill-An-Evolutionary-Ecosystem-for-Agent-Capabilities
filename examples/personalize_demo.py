"""Small demo: personalize a generalized skill from a config and show each step.

    python examples/personalize_demo.py                    # Bob's sample config
    python examples/personalize_demo.py path/to/config.json # your own values

Fills the generalized deploy-helper test fixture with the config's values, then shows a
bad config being rejected, an existing result being protected, and the original owner's
values restoring the original skill. Needs Python 3.11+. Results are written to a
temporary folder, so the repository is never changed. The demo prints the personalized
files so you can see them; the metaskill tool itself only returns counts.
"""

import filecmp
import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from metaskill.personalize import personalize_skill  # noqa: E402

EXAMPLES = REPO / "examples" / "personalize"
FIXTURE = REPO / "tests" / "fixtures" / "personalize" / "deploy-helper"
TEMPLATE = FIXTURE / "generalized"
SCRIPT = Path("scripts") / "deploy.sh"


def section(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 70 - len(title)))


def same_tree(a: Path, b: Path) -> bool:
    files_a = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(b) for p in b.rglob("*") if p.is_file())
    return files_a == files_b and all(filecmp.cmp(a / f, b / f, shallow=False) for f in files_a)


def main(config: Path, workdir: Path) -> bool:
    """Run every step; return whether the config was accepted."""
    section("1. Generalized template (input): scripts/deploy.sh")
    print((TEMPLATE / "generalized-skill" / SCRIPT).read_text(encoding="utf-8"))

    section(f"2. Config (input): {config}")
    print(config.read_text(encoding="utf-8"))

    section("3. personalize_skill() response (what the agent sees)")
    out = workdir / "personalized"
    result = personalize_skill(TEMPLATE, config, out)
    print(json.dumps(result, indent=2))
    accepted = result["status"] == "ok"
    if accepted:
        section("4. Personalized skill (output): scripts/deploy.sh")
        print((out / "personalized-skill" / SCRIPT).read_text(encoding="utf-8"))
        section("5. personalize-report.json (no values)")
        print((out / "personalize-report.json").read_text(encoding="utf-8"))
    else:
        print("\nThe config was rejected; fix it and run again.")

    bad = EXAMPLES / "bad-config.json"
    section(f"6. A bad config is rejected: {bad.relative_to(REPO)}")
    print(bad.read_text(encoding="utf-8"))
    rejected_out = workdir / "rejected"
    for error in personalize_skill(TEMPLATE, bad, rejected_out).get("errors", []):
        print(f"  - {error}")
    print(f"output folder created: {rejected_out.exists()}")

    if accepted:
        section("7. An existing result is never overwritten")
        print(f"  - {personalize_skill(TEMPLATE, config, out)['errors'][0]}")

    section("8. Lossless: the original owner's values restore the original skill")
    restored = workdir / "restored"
    personalize_skill(TEMPLATE, FIXTURE / "config.json", restored)
    identical = same_tree(FIXTURE / "original", restored / "personalized-skill")
    print("identical to the original skill" if identical else "DIFFERS from the original skill")
    return accepted


if __name__ == "__main__":
    config = Path(sys.argv[1]) if len(sys.argv) > 1 else EXAMPLES / "bob-config.json"
    workdir = Path(tempfile.mkdtemp(prefix="metaskill-personalize-demo-"))
    main(config, workdir)
    print(f"\nOutputs are in {workdir}")
