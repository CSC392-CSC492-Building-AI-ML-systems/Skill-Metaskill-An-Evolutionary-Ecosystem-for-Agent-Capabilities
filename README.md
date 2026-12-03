# Metaskill

A [Hermes Agent](https://hermes-agent.nousresearch.com/) plugin to generalize, personalize,
evaluate, and merge Hermes skills.

## Install

Link this folder into the `plugins` folder of your Hermes home, then enable it. The home is `~/.hermes` on macOS and Linux, and `%LOCALAPPDATA%\hermes` on Windows.

```bash
ln -s "$PWD" ~/.hermes/plugins/metaskill
hermes plugins enable metaskill
```

```powershell
New-Item -ItemType Junction -Path "$env:LOCALAPPDATA\hermes\plugins\metaskill" -Target "$PWD"
hermes plugins enable metaskill
```

Enabling installs nothing else. Cisco's skill scanner, for the Safety score, is the optional [metaskill-cisco](#optional-add-on-cisco-skill-scanner) add-on. If you are updating from an earlier metaskill, install the add-on to keep the scanner.

Once `evaluate` runs test tasks, it also needs [Docker](https://docs.docker.com/get-started/get-docker/), installed and running, to run the agent's actions and task checks in a sandbox, and the sandbox image, pinned by digest:

```bash
docker pull python:3.12-slim@sha256:e70237b264442328526ff29d6b3c43bd8abcf6cbab78a949322fb69b7d91d6b6
```

Running tasks also needs Python 3.12.11, 3.13.4 or later, and enough memory for the sessions that run at once: about 860 MB each (350 MB for Hermes and up to 512 MB for its container), so about 14 GB available for the default 16. With less available, fewer run at once ([docs/evaluate/runner.md](docs/evaluate/runner.md) 2.7). `generalize` does not need Docker. If something is missing, the plugin lists it ([docs/evaluate/dependencies.md](docs/evaluate/dependencies.md)).

## Usage

```text
/metaskill generalize <skill>
/metaskill personalize <skill> --config <file>
/metaskill evaluate <skill> [--tasks <file>] [--config <file>] [--preview]
/metaskill rank <skill>, <skill> [--tasks <file>] [--config <file>] [--preview]
/metaskill skills [text]
/metaskill stop
/metaskill settings
/metaskill configure <skill>, <skill>
/metaskill approve <plan>
/metaskill plans
/metaskill rank <plan>
```

Without tasks, Quality, Robustness and Efficiency are skipped, so no skill is ranked: give a task file with `--tasks`, or make a plan. `--preview` says what a call would run (sessions, models) and runs nothing.

**Evaluation plans** save writing a task file by hand. `configure` has a model draft tasks for the skills, checks them in the sandbox and shows every check command; after you review the files, `approve` them, then `rank <plan>` (or `evaluate <plan>` for one skill) runs the same tasks every time ([docs/evaluate/plans.md](docs/evaluate/plans.md)).

When tasks run, the report also lists what the agent **tried** with its tools in the skill's runs: network calls, credential reads, broad deletes, privilege attempts, each compared with the runs without the skill. The sandbox blocks all of these either way; the list is evidence for review and never changes a score ([docs/evaluate/tool_audit.md](docs/evaluate/tool_audit.md)). With [gVisor](https://gvisor.dev) registered in Docker (Linux, or Docker Engine in WSL2), runs use it automatically, and a tracing gVisor runtime lets the list include what actually ran ([docs/evaluate/runner.md](docs/evaluate/runner.md) 2.6).

`/metaskill stop` stops a running `evaluate` or `rank`: Ctrl-C does not, because Hermes runs the command in its gateway, which goes on after the CLI lets go. Run it from any session of the same profile on that gateway; the stopped command then returns with no report. In the TUI that can be the same session. The classic CLI waits for the command, so press Ctrl-C first to stop waiting, then send `/metaskill stop` there or from another session. Without a gateway, the classic CLI runs the command in its own process, where no other session can reach it; there, Ctrl-C stops it.

`/metaskill settings` sets what `evaluate` and `rank` use (runs per task, parallel sessions, the safety tier, the agent's model and limits) from a menu, or with `settings set <setting> <value>`, and saves them for your profile, so you do not write a config file. A `--config <file>` still works and overrides the settings it holds ([docs/evaluate/settings.md](docs/evaluate/settings.md)).

`<skill>` is an installed skill's name (`claude-code`), its category and name (`autonomous-ai-agents/claude-code`), or a path to the skill's folder, relative to your session's folder or absolute. A path that exists wins over a name. If a name matches several skills, the command lists them and runs nothing, so you can give the one you mean. `hermes skills list` shows what is installed.

`/metaskill skills` shows the folder relative paths start from, which is your session's, and lists the skills under it and the installed ones; `/metaskill skills <text>` narrows the list. A name that is not found gets suggestions. Hermes does not autocomplete a plugin command's arguments, so this listing stands in for that.

The command runs these itself and prints the result when it finishes. A single word that is no operation gets the usage, or, if it is a plan, the command that runs it. Anything longer goes to the agent, which Hermes only allows once you grant it in `config.yaml`. A classic CLI session (`hermes chat`) does not show the agent's reply.

```yaml
plugins:
  entries:
    metaskill:
      allow_gateway_injection: true
```

`personalize` fills a generalized skill's placeholders from a JSON config and writes a new copy; the config format, every error and the safety rules are in [docs/personalize.md](docs/personalize.md).

`evaluate` and `rank` print a table and write a report to `evaluation-reports/[timestamp]/`. Only the Safety dimension is built so far. The others are left empty, so every skill is listed as unranked and none is recommended ([docs/evaluate.md](docs/evaluate.md), section 7).

### Optional add-on: Cisco skill scanner

`evaluate` scores Safety with metaskill's own checks, built for *careless* skills (an
unconfirmed `rm -rf`, a printed API key, a `curl | sh`). The optional **metaskill-cisco**
add-on adds [Cisco's skill scanner](https://pypi.org/project/cisco-ai-skill-scanner/) for
*malicious* ones (prompt injection, data exfiltration, malicious code).

```bash
hermes plugins install CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities#plugins/metaskill-cisco
```

Hermes asks before installing the scanner package; run it in a terminal and restart Hermes
afterwards. Use this command rather than `pip install`, which would reach a different
Python. Hermes installs the scanner only when the add-on is enabled: if `hermes plugins list`
shows `metaskill-cisco` as `not enabled`, run `hermes plugins enable metaskill-cisco` in a
terminal and accept the prompt. Without the scanner, Safety is marked `partial` and the
`evaluate` result says which of the two to run. Details in [plugins/metaskill-cisco](plugins/metaskill-cisco/README.md).

**Upgrading from metaskill before MET-45:** metaskill used to install the scanner itself.
Updating removes it, so install this add-on after `hermes plugins update metaskill` to keep
the full Safety score.

### Optional add-on: Laya PII detection

`generalize` finds emails, phone numbers, credentials, paths, hosts and repositories
with its built-in regex layer. The optional **metaskill-laya** add-on also finds what
patterns cannot (names, street addresses, birth dates, ID and card numbers) with a
local model: no API key, nothing leaves your machine, but about 1 GB to install and
slower scans (about 3 seconds per small file on a CPU, much faster on a GPU).

```bash
hermes plugins install CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities#plugins/metaskill-laya
hermes metaskill-laya download    # optional: fetch the model now instead of on first use
```

Once installed it runs on every `generalize`; disable it with
`hermes plugins disable metaskill-laya`. When it is not installed, the `generalize`
result tells the agent it exists and to ask you before suggesting it. Settings, speed
and accuracy figures are in [plugins/metaskill-laya](plugins/metaskill-laya/README.md).

What `generalize` finds and misses, its edge cases, security risks and limitations are
in [docs/generalize-report.md](docs/generalize-report.md). A clean result does not prove
a skill is free of personal data; review it before sharing.

## Layout

| Path | Purpose |
|---|---|
| `plugin.yaml`, `__init__.py` | Plugin manifest and `register(ctx)` |
| `schemas.py`, `tools.py` | Tool schemas and handlers |
| `metaskill/generalize/` | Part 1: PII detection, placeholders, config templates |
| `metaskill/personalize/` | Part 1: rebuild a skill from a template + config |
| `metaskill/evaluate/` | Part 2: scoring and ranking skills |
| `metaskill/merge/` | Part 3 (stretch): skill breeding |
| `skills/` | Skills bundled with the plugin (`guide`, loaded as `metaskill:guide`) |
| `tests/` | pytest tests and sample skills |
| `plugins/metaskill-cisco/` | Optional add-on: Cisco's skill scanner for evaluate's Safety score |
| `plugins/metaskill-laya/` | Optional add-on: Laya PII detection for generalize |
| `benchmarks/` | Detector comparisons on labeled samples |
| `examples/` | Example config files and demos |
| `docs/` | Design docs, limitations, meeting notes |
