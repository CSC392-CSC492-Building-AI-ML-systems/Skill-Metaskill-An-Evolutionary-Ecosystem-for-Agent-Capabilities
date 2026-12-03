"""Summarize a measure.py results file against its labels.

    python report.py results.json [--labels INJECTED_LABELS.json]

Per kind of skill: how many runs were flagged (count >= 1). With the labels of an injected group, also
the share of injected runs caught whose injected kind can count (organization and person names are shown
for review only, by design) and a per-kind breakdown.
"""

import argparse
import collections
import json
from pathlib import Path

REVIEW_ONLY = {"organization", "person"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("results", type=Path)
    parser.add_argument("--labels", type=Path, help="labels.json of an injected group")
    args = parser.parse_args()
    rows = json.loads(args.results.read_text(encoding="utf-8"))
    ok = [r for r in rows if "count" in r]
    print(f"{len(rows)} runs, {len(rows) - len(ok)} errors")
    for kind in ("fixed", "clean"):
        groups = sorted({r["case"].split("/")[0] for r in ok if r["kind"] == kind})
        for group in groups:
            g = [r for r in ok if r["kind"] == kind and r["case"].startswith(group + "/")]
            hit = sum(r["count"] >= 1 for r in g)
            print(f"  {group:22} {kind:6} flagged {hit}/{len(g)} runs ({hit / len(g):.0%}), "
                  f"{len({r['case'] for r in g})} skills")
    kinds = {}
    if args.labels:
        kinds = {Path(k).name: [kk for _, kk in v["fixed"]]
                 for k, v in json.loads(args.labels.read_text(encoding="utf-8")).items() if not k.startswith("_")}
        injected = [r for r in ok if r["case"].split("/", 1)[1] in kinds]
        countable = [r for r in injected if set(kinds[r["case"].split("/", 1)[1]]) - REVIEW_ONLY]
        hit = sum(r["count"] >= 1 for r in countable)
        print(f"  injected, countable kinds caught: {hit}/{len(countable)} ({hit / max(1, len(countable)):.0%})")
        per = collections.defaultdict(lambda: [0, 0])
        for r in injected:
            ks = kinds[r["case"].split("/", 1)[1]]
            if len(ks) == 1:
                per[ks[0]][1] += 1
                per[ks[0]][0] += r["count"] >= 1
        print("  single-kind injected caught:", {k: f"{a}/{b}" for k, (a, b) in sorted(per.items())})
    for r in ok:
        if r["kind"] == "clean" and r["count"] >= 1:
            print("  CLEAN FLAGGED", r["case"], [c["value"] for c in r["counted"]][:4])
        if r["kind"] == "fixed" and r["count"] == 0 and r["case"].split("/", 1)[1] not in kinds:  # real, not injected
            print("  MISSED", r["case"], "review:", [c["value"] for c in r["review"]][:4])


if __name__ == "__main__":
    main()
