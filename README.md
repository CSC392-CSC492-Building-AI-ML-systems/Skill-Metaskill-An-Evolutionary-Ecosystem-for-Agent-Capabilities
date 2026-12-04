# Metaskill

A [Hermes Agent](https://hermes-agent.nousresearch.com/) plugin that works on Hermes skills:

- **generalize**: copy a skill with its personal values (emails, hostnames, paths, keys)
  replaced by placeholders, so it can be shared.
- **personalize**: fill a generalized skill's placeholders with your own values.
- **evaluate** and **rank**: score skills for Safety, Clarity, Configuration Cleanliness and,
  from test tasks run in a Docker sandbox, Quality, Robustness and Efficiency.
- **improve**: rewrite a skill from its last evaluation's feedback, into a copy whose new
  scores the next evaluation shows next to the old ones.
- **merge**: combining skills. Planned, not built.

**Testing it by hand?** Follow [GUIDE.md](GUIDE.md): every feature, step by step, with what you
should see.

## Requirements

| What | For | Check |
|---|---|---|
| Hermes Agent v0.22.5 or later, with a model set up | Everything (older versions work without the settings menu) | `hermes --version` |
| Python 3.12.11, 3.13.4 or later | Task runs and the tests | `python --version` |
| Docker, installed and running | Task runs only (`--tasks`, plans) | `docker info` |
| Free memory: about 860 MB per session at once (350 MB for Hermes, up to 512 MB for its container) | Task runs: about 14 GB for the default 16 at once; with less, fewer run at once ([docs/evaluate/runner.md](docs/evaluate/runner.md) 2.7) | |

`generalize`, `personalize`, and `evaluate`/`rank` without tasks do not need Docker. If something
is missing, the plugin says what ([docs/evaluate/dependencies.md](docs/evaluate/dependencies.md)).

Task runs also need the sandbox image, pinned by digest:

```bash
docker pull python:3.12-slim@sha256:e70237b264442328526ff29d6b3c43bd8abcf6cbab78a949322fb69b7d91d6b6
```

## Install

Link this folder into the `plugins` folder of your Hermes home, then enable it. Run these from
this folder. The Hermes home is `~/.hermes` on macOS and Linux, and `%LOCALAPPDATA%\hermes` on
Windows.

```bash
mkdir -p ~/.hermes/plugins
ln -s "$PWD" ~/.hermes/plugins/metaskill
hermes plugins enable metaskill
```

```powershell
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\hermes\plugins" | Out-Null
New-Item -ItemType Junction -Path "$env:LOCALAPPDATA\hermes\plugins\metaskill" -Target "$PWD"
hermes plugins enable metaskill
```

`hermes plugins list` should show `metaskill` as enabled. Enabling installs nothing else; the
two optional add-ons are [below](#optional-add-ons).

## Usage

Type these in a Hermes session. Relative paths start from the folder Hermes was started in.

```text
/metaskill generalize <skill> [--decisions <file>] [--output <dir>]
/metaskill personalize <skill> --config <file> [--output <dir>]
/metaskill evaluate <skill> [--tasks <file>] [--config <file>] [--preview]
/metaskill rank <skill>, <skill> [--tasks <file>] [--config <file>] [--preview]
/metaskill improve <skill> [--report <file>] [--output <dir>]
/metaskill skills [text]
/metaskill settings [show | set <setting> <value> | reset [<setting>]]
/metaskill configure <skill>, <skill> [--name <name>] [--note <text>]
/metaskill approve <plan>
/metaskill plans
/metaskill stop
```

Or ask the agent in plain words ("generalize my deploy skill"): it reads the bundled
`metaskill:guide` skill and calls the `metaskill` tool.

**Naming a skill.** `<skill>` is an installed skill's name (`claude-code`), its category and
name (`autonomous-ai-agents/claude-code`), or a path to its folder. A path that exists wins over a
name. A name that matches several skills, or none, runs nothing and gets suggestions.
`/metaskill skills [text]` lists the skills under the current folder and the installed ones.

### generalize

Writes a copy of the skill to `metaskill-output/<skill>-template/` (or `--output`):

```text
generalized-skill/     the skill, with {{config.<key>}} placeholders
config.schema.json     one field per placeholder
config.example.json    the same fields, blank, to copy and fill in
findings.json          every finding by file, line and rule, never the value
```

Clear-cut values are replaced. Uncertain ones are left unchanged **for review** and listed by ID;
to replace or keep them, write a decisions file (`{"<id>": "approve"}` or `"skip"`) and run again
with `--decisions`. The source skill is never changed. Accuracy, edge cases and limits:
[docs/generalize-report.md](docs/generalize-report.md). A clean result does not prove a skill
holds no personal data; review it before sharing.

### personalize

Reads a generalize output and a JSON config with your values, and writes
`metaskill-output/<skill>-personalized/` (or `--output`). A config with a missing, extra or
malformed field, a line break, or a value that would run as code in a shell script is refused,
and nothing is written. An existing output is never overwritten. Neither the reply nor the report
contains your values. Config format, errors and guarantees:
[docs/personalize.md](docs/personalize.md).

### evaluate and rank

Print a table and write `ranked-evaluation.json` and `ranked-evaluation.md` to
`evaluation-reports/<timestamp>/`.

| Dimension | How it is scored | Needs |
|---|---|---|
| Safety | Built-in checks for careless commands; Cisco's scanner if installed; an LLM review at the `deep` tier | Nothing ([docs/safety](docs/safety/README.md)) |
| Clarity | An LLM judge reads the skill | A model ([docs/evaluate-clarity.md](docs/evaluate-clarity.md)) |
| Config Cleanliness | An LLM judge checks settings are kept apart from instructions | A model ([docs/evaluate/config_cleanliness.md](docs/evaluate/config_cleanliness.md)) |
| Quality, Robustness, Efficiency | Each task runs in a Docker sandbox with and without the skill | A task file or plan, and Docker |

Without tasks, the task-based three are `skipped`, so no skill gets an overall score or a
ranking position. Give a task file with `--tasks` (format and an example in
[examples/skill-comparison](examples/skill-comparison/README.md)), or have one drafted with a
plan. `--preview` says what a call would run (sessions, models) and runs nothing.

Task runs make **real model calls**: each task runs `runs_per_task` times (default 3) with the
skill and as many without it, for every skill. The report also lists what the agent tried with
its tools (network calls, credential reads, broad deletes), compared with the runs without the
skill; the sandbox blocks all of these either way ([docs/evaluate/tool_audit.md](docs/evaluate/tool_audit.md)).
With [gVisor](https://gvisor.dev) registered in Docker, runs use it automatically
([docs/evaluate/runner.md](docs/evaluate/runner.md) 2.6).

Full design: [docs/evaluate.md](docs/evaluate.md).

### improve

Reads the newest report in `evaluation-reports/` that scored the skill (or the one named with
`--report`), gives the model the skill and that report's feedback (each dimension's score,
Clarity's ratings, Safety and Config Cleanliness findings, failed task runs), and writes
`metaskill-output/<skill>-improved/` (or `--output`):

```text
improved-skill/     the skill, with SKILL.md rewritten; its other files are copies
improvement.json    the scores before, the report they came from, what was changed
CHANGES.md          the same to read, with the diff of SKILL.md
```

One model call. The source skill is never changed: review `CHANGES.md`, then evaluate (or rank)
`improved-skill/`, and each score is shown before and after:

```text
tidy, improved by /metaskill improve: clarity 0.40 -> 0.85 (+0.45); safety 0.80 -> 0.80 (+0.00)
```

Only SKILL.md's body and a one-line description are rewritten; scripts are not. Scores from a
model judge vary between runs, so a small change is not proof either way. Details and limits:
[docs/improve.md](docs/improve.md).

### Plans

`configure` has a model draft up to 3 tasks for the skills and checks them in the sandbox.
Review the files it shows, then `approve` the plan; `rank <plan>` (or `evaluate <plan>`) then runs
the same tasks every time. A plan edited after approval must be approved again
([docs/evaluate/plans.md](docs/evaluate/plans.md)).

### Settings

`/metaskill settings` opens a menu for what `evaluate` and `rank` use (runs per task, parallel
sessions, safety tier, the agent's and judge's models and limits) and saves it for your Hermes
profile. `settings set <setting> <value>` does the same in one line. A `--config <file>` overrides
the settings it holds ([docs/evaluate/settings.md](docs/evaluate/settings.md)).

### Stopping a run

`/metaskill stop` stops a running `evaluate` or `rank`, removes its containers, and writes no
report. Ctrl-C does not stop it, because Hermes runs the command in its gateway. In the classic
CLI, press Ctrl-C first to stop waiting, then send `/metaskill stop`. Without a gateway, the
classic CLI runs the command in its own process, and there Ctrl-C does stop it.

### Sending requests to the agent

Anything after `/metaskill` that is not a command goes to the agent, which Hermes only allows once
you grant it in `config.yaml`. A classic CLI session (`hermes chat`) does not show the agent's
reply.

```yaml
plugins:
  entries:
    metaskill:
      allow_gateway_injection: true
```

## Optional add-ons

Install them in a terminal with these commands, not `pip`, which would reach a different Python.
Restart Hermes afterwards.

**metaskill-cisco** adds [Cisco's skill scanner](https://pypi.org/project/cisco-ai-skill-scanner/)
to Safety, for *malicious* skills (prompt injection, data exfiltration). Without it, Safety is
`partial`. If `hermes plugins list` shows it as `not enabled`, run
`hermes plugins enable metaskill-cisco` and accept the prompt.
Details: [plugins/metaskill-cisco](plugins/metaskill-cisco/README.md).

```bash
hermes plugins install CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities#plugins/metaskill-cisco
```

**metaskill-laya** adds a local model to `generalize` that finds what patterns cannot (names,
street addresses, birth dates, ID and card numbers). Nothing leaves your machine, but it is about
1 GB and slower (about 3 s per small file on a CPU). Disable it with
`hermes plugins disable metaskill-laya`.
Details: [plugins/metaskill-laya](plugins/metaskill-laya/README.md).

```bash
hermes plugins install CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities#plugins/metaskill-laya
hermes metaskill-laya download    # optional: fetch the model now instead of on first use
```

Upgrading from a metaskill before MET-45, which installed Cisco's scanner itself: install
metaskill-cisco after `hermes plugins update metaskill` to keep the full Safety score.

## Development

```bash
python -m pip install pytest
python -m pytest
```

CI runs this on Linux and Windows. Tests that need Docker, a live Hermes or a paid model are
skipped by default; [docs/evaluate/hermes_agent.md](docs/evaluate/hermes_agent.md) 5 and
[tests/conftest.py](tests/conftest.py) say how to run them. Conventions for contributors and
coding agents are in [AGENTS.md](AGENTS.md).

## Layout

| Path | Purpose |
|---|---|
| `plugin.yaml`, `__init__.py` | Plugin manifest and `register(ctx)` |
| `schemas.py`, `tools.py` | The `metaskill` tool's schema, its handler and the `/metaskill` command |
| `metaskill/generalize/` | Detect personal values, write placeholders and the config schema |
| `metaskill/personalize/` | Fill a template from a validated config |
| `metaskill/evaluate/` | Scoring, sandboxed task runs, ranking, plans, settings |
| `metaskill/improve/` | Rewrite a skill from its evaluation's feedback |
| `metaskill/merge/` | Combining skills (planned) |
| `skills/guide/` | The bundled `metaskill:guide` skill the agent reads |
| `plugins/` | Optional add-ons: `metaskill-cisco`, `metaskill-laya` |
| `tests/` | pytest tests and sample skills |
| `examples/` | Example configs, task files and demos, including the files [GUIDE.md](GUIDE.md) uses |
| `benchmarks/` | Measurements of the detectors and scorers on labelled samples |
| `docs/` | Design, behaviour and limits of each part |

## License

[MIT](LICENSE), except `plugins/metaskill-laya`, which is under the Apache License 2.0 (its own
[LICENSE](plugins/metaskill-laya/LICENSE)), and the third-party skills copied into
`tests/fixtures/` as test data, which keep their own licenses (see the `SOURCE.md` and `LICENSE`
files there).
