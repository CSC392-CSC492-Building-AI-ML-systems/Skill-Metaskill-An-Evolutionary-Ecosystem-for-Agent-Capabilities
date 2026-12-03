"""Run metaskill.evaluate.config_separation.score over labelled skill sets and save every run. Needs Hermes' Python (for its model
access and YAML loader), so start it with tools/hermes_run.py:

    python tools/hermes_run.py measure.py DATA GROUP [GROUP ...] --reps 2 --out results.json

DATA/GROUP holds skills/<name>/ and labels.json (README.md, "Data layout"). JUDGE_MODEL picks the judge
model (gpt-5.4-mini in RESULTS.md); Hermes allows it only with
plugins.entries.metaskill.llm.allow_model_override in config.yaml.
"""

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
# At the end: the repository root has a tools.py that would hide Hermes' own `tools` package.
sys.path.append(str(HERE.parents[1]))

from agent.plugin_llm import PluginLlm  # noqa: E402  Hermes
from metaskill.evaluate.backoff import Backoff  # noqa: E402
from metaskill.evaluate.judge import Judge  # noqa: E402
from metaskill.evaluate import config_separation as separation  # noqa: E402
from metaskill.evaluate.models import Skill  # noqa: E402


def cases(data: Path, groups: list[str]) -> list[tuple[str, Path, dict]]:
    """(case id, folder, label) for every labelled skill that is not excluded and that Hermes can load."""
    found = []
    for group in groups:
        for key, label in json.loads((data / group / "labels.json").read_text(encoding="utf-8")).items():
            if key.startswith("_") or label["kind"] == "project":
                continue
            folder = data / group / key
            try:
                Skill.load(folder)
            except Exception as e:  # Hermes cannot load it either, so rank would not score it
                print(f"not loadable, left out: {group}/{key} ({type(e).__name__})")
                continue
            found.append((f"{group}/{Path(key).name}", folder, label))
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("groups", nargs="+")
    parser.add_argument("--reps", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    llm, backoff = PluginLlm(plugin_id="metaskill"), Backoff()
    todo = [(c, rep) for c in cases(args.data, args.groups) for rep in range(args.reps)]

    def run(job):
        (case, folder, label), rep = job
        judge = Judge(llm, task=None, retries=1, model=os.environ.get("JUDGE_MODEL", ""))
        judge.backoff = backoff
        row = {"case": case, "rep": rep, "kind": label["kind"], "labelled": label["fixed"]}
        try:
            row.update(separation.score(Skill.load(folder), judge))
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"[:300]
        used = judge.usage.get("rate")
        row.update(calls=used.calls if used else 0, input=used.input_tokens if used else 0,
                   output=used.output_tokens if used else 0, model=judge.judge_model)
        return row

    start = time.time()
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(run, todo))
    args.out.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")
    print(f"{len(rows)} runs, {sum('error' in r for r in rows)} errors, {sum(r['input'] for r in rows)} input "
          f"tokens, {round(time.time() - start)} s, models {sorted({r['model'] for r in rows})}")


if __name__ == "__main__":
    main()
