# Config Cleanliness without hand-written evidence (prototype)

How the Separation part of Config Cleanliness was measured (issue #68): scored for any skill, with no
`config.schema.json` and no developer-written evidence, by `metaskill/evaluate/config_separation.py`,
which `config_cleanliness.py` uses. This folder holds the harness, the tools that built the labelled
sets, and the results ([RESULTS.md](RESULTS.md)).

| File | What |
|---|---|
| `metaskill/evaluate/config_separation.py` | The scorer: `score(skill, judge)` and the rules it uses |
| `measure.py` | Runs it over labelled skill sets with a real judge model |
| `report.py` | Summarizes a results file against the labels |
| `tools/fetch_skills.py` | Draws and downloads a random sample of public skills from GitHub |
| `tools/summary.py` | Labelling aid: each skill's description and candidate values |
| `tools/inject.py` | Copies of clean skills with known, invented values written in |
| `tools/hermes_run.py` | Runs a script on Hermes' own Python (model access, YAML) |

Tests: `tests/test_config_separation.py` and `tests/test_config_evidence.py`, with a fake judge (no model).

## Data layout

A data folder holds groups; each group is `skills/<name>/` plus `labels.json`:

```json
{"skills/<name>": {"kind": "fixed", "fixed": ["northwind.atlassian.net", "NW"]},
 "skills/<other>": {"kind": "clean", "fixed": []},
 "skills/<third>": {"kind": "project", "fixed": []}}
```

`fixed`: the skill holds values another user or organization would have to change (their workspace,
internal host, bucket, channel, project key, email, home folder...). `clean`: none. `project`: bound to its
own project (its own repo or product) or ambiguous; left out of the measurement.

**The data sets are not in the repository.** They are other people's public repositories, some with real
names, emails and workspaces, under various licences. Rebuild them with the tools below.

## Building a set and measuring

```bash
cd benchmarks/config_separation
python tools/fetch_skills.py DATA/personal --query 'filename:SKILL.md path:.claude/skills' --count 60 --seed 31
python tools/summary.py DATA/personal/skills       # then write DATA/personal/labels.json by hand
python tools/inject.py DATA injected personal --family blind
JUDGE_MODEL=gpt-5.4-mini python tools/hermes_run.py measure.py DATA personal injected --reps 2 --out results.json
python report.py results.json --labels DATA/injected/labels.json
```

- Label a set **before** running the prototype on it, and do not tune on a set you report as a test.
- `JUDGE_MODEL` needs `plugins.entries.metaskill.llm.allow_model_override: true` (and optionally
  `allowed_models`) in Hermes' `config.yaml`; without it Hermes uses its default model.
- Downloaded skills are read, never run.

## Known issues (kept as measured)

- In `config_separation.py`: `HOME_DIR`'s Windows branch matches doubled backslashes only; generalize's own `windows_home_path`
  rule is what finds `C:\Users\<name>` paths.
- A bucket or email at the end of a sentence keeps the full stop in the reported value.
- `generalize`'s Slack-token rule replaces filler (`xoxb-your-bot-token`) and its secret rule can take
  code for a secret; `config_separation.py` filters both, but they are worth fixing in `generalize`.
