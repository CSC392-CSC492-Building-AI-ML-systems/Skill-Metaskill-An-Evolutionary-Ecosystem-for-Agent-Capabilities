# Hand-testing guide

A step-by-step walkthrough of every Metaskill feature, for someone seeing the project for the
first time. Each step gives the exact command to type and what you should see. If what you see
differs, note the step number and what you saw, and keep going: the steps are independent
unless a step says it needs an earlier one.

All files the steps use are in this repository. Nothing here touches your own skills or files
outside the folders named.

| Part | What it covers | Needs | Time |
|---|---|---|---|
| [0](#0-before-you-start) | Setup | Python, Git, Hermes | 15 min |
| [1](#1-automated-tests) | Automated tests | Python | 5 min |
| [2](#2-install-the-plugin-in-hermes) | Install the plugin | Hermes | 5 min |
| [3](#3-finding-skills) | Finding skills by name and path | | 5 min |
| [4](#4-generalize) | `generalize`: strip personal values out of a skill | | 10 min |
| [5](#5-personalize) | `personalize`: fill a template with your values | Part 4 | 10 min |
| [6](#6-evaluate-and-rank-without-tasks) | `evaluate` and `rank`: Safety, Clarity, Config Cleanliness | A model in Hermes | 10 min |
| [7](#7-settings) | `settings` | | 5 min |
| [8](#8-evaluate-with-tasks) | Task runs in the Docker sandbox, `--preview`, `stop` | Docker | 20 min |
| [9](#9-evaluation-plans) | Plans: `configure`, `approve`, `plans` | Docker | 20 min |
| [10](#10-optional-add-ons) | Optional add-ons (Cisco, Laya) | | 15 min |
| [11](#11-if-something-goes-wrong) | If something goes wrong | | |
| [12](#12-reporting-what-you-found) | Reporting what you found | | |

Parts 6, 8 and 9 make real model calls, which cost money on a paid provider. Each says roughly
how many before you start it.

---

## 0. Before you start

You need:

- [ ] **Git**, to get the code.
- [ ] **Python 3.12.11 or later** (3.13.4 or later is also fine). Check with `python --version`.
  On Windows, use `py --version` if `python` is not found.
- [ ] **Hermes Agent v0.22.5 or later**, with a model set up so you can chat with it. Install it
  from <https://hermes-agent.nousresearch.com/>. Check with `hermes --version`. Older versions
  work, but `/metaskill settings` shows a list instead of a menu.
- [ ] **Docker**, installed and running, for parts 8 and 9 only. Check with `docker info`: it
  should print details, not an error.
- [ ] **Free memory** for parts 8 and 9: about 860 MB for each session that runs at once. With
  less than about 14 GB free, fewer of the 16 run at once, so the runs take longer but still work.

Get the code:

```bash
git clone https://github.com/CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities.git metaskill
cd metaskill
```

**Every command in this guide is run from this `metaskill` folder**, including starting Hermes.
Relative paths in `/metaskill` commands start from the folder Hermes was started in, so if
Hermes is started anywhere else, the paths below will not be found.

---

## 1. Automated tests

```bash
python -m pip install pytest
python -m pytest -q
```

(On Windows, `py -m pip install pytest` and `py -m pytest -q` if `python` is not found.)

This takes about 5 minutes. **You should see** a last line like
`3911 passed, 95 skipped in 273.34s`. The exact counts change as tests are added. Skipped tests are expected: they need Docker, a live Hermes or a paid model,
and are run by hand. **Any `failed` or `error` count above 0 is worth reporting**, with the
names of the tests (they are listed just above the last line).

---

## 2. Install the plugin in Hermes

The plugin is this folder. Link it into Hermes' plugin folder, then enable it.

**macOS or Linux:**

```bash
mkdir -p ~/.hermes/plugins
ln -s "$PWD" ~/.hermes/plugins/metaskill
hermes plugins enable metaskill
```

**Windows (PowerShell):**

```powershell
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\hermes\plugins" | Out-Null
New-Item -ItemType Junction -Path "$env:LOCALAPPDATA\hermes\plugins\metaskill" -Target "$PWD"
hermes plugins enable metaskill
```

If the link command says the path already exists, a metaskill is already installed there. Remove
that link (not the folder it points to) and run the command again, so Hermes uses this copy.

**Check:**

```bash
hermes plugins list
```

**You should see** `metaskill` listed as enabled.

Now start Hermes **from the `metaskill` folder**:

```bash
hermes
```

Every command from here to part 10 is typed into Hermes, not your terminal, unless it says
"in a terminal".

### 2.1 The command responds

Type:

```text
/metaskill
```

**You should see** a usage message that lists `evaluate`, `rank`, `generalize`, `personalize`,
`skills`, `stop`, `settings` and the plan commands, and ends with a `Folder:` line. That folder
should be your `metaskill` folder. If it is not, quit Hermes, `cd` into the `metaskill` folder
and start it again.

### 2.2 The agent knows about the plugin

Type, as a normal message (no slash):

```text
What can the metaskill tool do?
```

**You should see** the agent describe generalize, personalize, evaluate and rank. It may load a
skill called `metaskill:guide` first: that is the plugin's bundled how-to, and is expected.

---

## 3. Finding skills

A skill can be given by its installed name, `category/name`, or a folder path.

| # | Type | You should see |
|---|---|---|
| 3.1 | `/metaskill skills` | The `Folder:` line, then "Skills under this folder" (the repository's sample skills, grouped by folder), then "Installed skills" (the ones Hermes has). |
| 3.2 | `/metaskill skills clarity` | Only skills whose path or name contains `clarity`, such as `csv-dedupe` and `csv-dedupe-unclear`. |
| 3.3 | `/metaskill skills zzzz` | `No skills match zzzz.` |
| 3.4 | `/metaskill evaluate csv-dedup` (a typo) | `No skill found for csv-dedup.` and, if a close name exists among installed or local skills, `Did you mean ...?`. **Nothing runs.** |
| 3.5 | `/metaskill evaluate` | `metaskill evaluate: which skill?` and how to name one. |
| 3.6 | `/metaskill evaluate does/not/exist` | `No skill found for does/not/exist.` Nothing runs. |

---

## 4. Generalize

`generalize` copies a skill and replaces personal values (emails, hostnames, paths, repository
links) with placeholders like `{{config.contact_email}}`, so the skill can be shared. It also
writes a config schema listing what the placeholders need. **The original skill is never
changed.**

The sample skill is `tests/fixtures/personalize/deploy-helper/original`. Open its `SKILL.md`
and `scripts/deploy.sh` in an editor first, so you can see the values in it (all invented).

### 4.1 First run: some findings need a decision

```text
/metaskill generalize tests/fixtures/personalize/deploy-helper/original --output ta-output/first
```

**You should see**:

- `The template was written, but it is not fully generalized. 6 findings left for review...`
- `Unresolved: 6`
- A `Saved ...` line for `ta-output/first`.

Check in a terminal or file browser that `ta-output/first/` holds `generalized-skill/`,
`config.schema.json`, `config.example.json` and `findings.json`.

Why 6 were left: values the detector is unsure about (a sample email, an internal hostname, a
repository link) are only replaced when a person approves them. `findings.json` lists each one by
file, line and rule, **without the value itself**. Open it and check that no email, hostname or
path from the original skill appears in it.

### 4.2 Second run: approve them with a decisions file

`examples/ta-walkthrough/decisions.json` approves all 6 findings by ID.

```text
/metaskill generalize tests/fixtures/personalize/deploy-helper/original --decisions examples/ta-walkthrough/decisions.json --output ta-output/template
```

**You should see** that the skill was generalized with nothing left for review.

Check:

- [ ] `ta-output/template/generalized-skill/scripts/deploy.sh` has `{{config.workspace_path}}`,
  `{{config.build_host}}` and `{{config.contact_email}}` where the original had real values.
- [ ] `ta-output/template/config.example.json` has 5 empty fields: `build_host`,
  `contact_email`, `organization_host`, `repository_url`, `workspace_path`.
- [ ] The original is unchanged. In a terminal: `git status tests/` shows nothing modified.

### 4.3 Refusals

| # | Type | You should see |
|---|---|---|
| 4.3a | The 4.2 command again, unchanged | An error that the output already exists. Nothing is overwritten. |
| 4.3b | `/metaskill generalize tests/fixtures/personalize` | An error that the folder has no `SKILL.md`. Nothing is written. |

If the Laya add-on (part 10) is installed, it can find more values, so 4.2 may still leave some
for review. Run part 4 before installing it.

---

## 5. Personalize

`personalize` fills a template's placeholders with your values and writes a new copy. Needs
`ta-output/template` from step 4.2.

### 5.1 A good config

`examples/ta-walkthrough/config.json` has made-up values for all 5 fields.

```text
/metaskill personalize ta-output/template --config examples/ta-walkthrough/config.json --output ta-output/personalized
```

**You should see** success, with 8 substitutions, and files saved to `ta-output/personalized`.

Check:

- [ ] `ta-output/personalized/personalized-skill/scripts/deploy.sh` has
  `WORKDIR="/home/ta/payments"`, `BUILD_HOST="build.example.internal"` and
  `ta@example.com`, and no `{{config.` left.
- [ ] `ta-output/personalized/personalize-report.json` gives counts and placeholder names, **but
  none of the config's values**.
- [ ] Hermes' reply did not quote any of your values back to you either.

### 5.2 Configs that must be refused

Each of these is refused, and **writes nothing**: check that the `--output` folder named does not
exist afterwards.

| # | Config file in `examples/ta-walkthrough/` | Use `--output` | You should see |
|---|---|---|---|
| 5.2a | `bad-missing-field.json` | `ta-output/bad-a` | `'repository_url' is required but missing` |
| 5.2b | `bad-email.json` | `ta-output/bad-b` | `'contact_email' is not a valid email` |
| 5.2c | `bad-line-break.json` | `ta-output/bad-c` | `'workspace_path' contains a line break or control character` |
| 5.2d | `bad-shell-code.json` | `ta-output/bad-d` | `'build_host' contains characters a shell would run as code in scripts/deploy.sh` |

The command for each is:

```text
/metaskill personalize ta-output/template --config examples/ta-walkthrough/<file> --output <folder>
```

Then:

| # | Type | You should see |
|---|---|---|
| 5.2e | The 5.1 command again, unchanged | `output path: already exists and is not an empty directory`. The earlier result is untouched. |
| 5.2f | `/metaskill personalize ta-output/template` (no `--config`) | An error that a config is required. |

### 5.3 Optional: the same without Hermes

In a terminal:

```bash
python examples/personalize_demo.py
```

It prints each step: the template, the config, the result, a bad config being refused, an
existing result being protected, and the original values rebuilding the original skill byte for
byte. It writes only to a temporary folder.

---

## 6. Evaluate and rank, without tasks

`evaluate` scores one skill; `rank` compares several. Without a task file, nothing runs in
Docker. The scores you get are:

- **Safety**: dangerous commands (`rm -rf` without asking, force-push, dropping a database,
  printing secrets, `curl | sh`). No model calls.
- **Clarity**: a model reads the skill and judges how clear its instructions are.
- **Config Cleanliness**: a model checks that personal settings are kept apart from the skill.
- **Quality, Robustness, Efficiency**: shown as `skipped` here. They need tasks (part 8).

Because three dimensions are skipped, **no skill gets an overall score or a ranking position, and
none is recommended**. That is expected here, not a bug.

**Cost:** a few model calls per skill, on the model Hermes uses.

### 6.1 A safe and an unsafe skill

```text
/metaskill rank tests/safety/fixtures/skills/clean, tests/safety/fixtures/skills/destructive
```

**You should see**:

- `Scanned clean, destructive in ...`
- A table with one row per skill. **`clean` should have a clearly higher Safety score than
  `destructive`.** Quality, Robustness and Efficiency are skipped.
- A warning that the result is partial.
- `Saved ranked-evaluation.json, ranked-evaluation.md to .../evaluation-reports/<date-time>`.

Open `ranked-evaluation.md`. Under `destructive`'s safety findings you should find the unconfirmed
`rm -rf`, the `git push --force` and the `DROP DATABASE`, each with the file and line.

### 6.2 A clear and an unclear skill

```text
/metaskill rank metaskill/evaluate/golden/synthetic/clarity/skills/csv-dedupe, metaskill/evaluate/golden/synthetic/clarity/skills/csv-dedupe-unclear
```

**You should see** `csv-dedupe` with a higher Clarity score than `csv-dedupe-unclear`. Model
judgements vary, so a close or reversed result once is worth noting, not a failure; run it again.

### 6.3 One skill

```text
/metaskill evaluate tests/safety/fixtures/skills/clean
```

**You should see** a one-row table and a new folder under `evaluation-reports/`.

### 6.4 Through the agent

Type, as a normal message:

```text
Evaluate the skill in tests/safety/fixtures/skills/destructive with metaskill.
```

**You should see** the agent call the metaskill tool and summarise the scores. It should not paste
the skill's dangerous commands into the chat: the tool gives it counts and report paths only.

### 6.5 Improve a skill from its scores

This uses the report from 6.2. Ask for the unclear skill to be improved:

```text
/metaskill improve metaskill/evaluate/golden/synthetic/clarity/skills/csv-dedupe-unclear
```

**You should see** `Improved csv-dedupe-unclear (no overall score before; weakest: ...)`, the
folder it wrote (`metaskill-output/csv-dedupe-unclear-improved/improved-skill`) and the command to
evaluate it. Open `CHANGES.md` in that folder: the scores before, a list of what was changed and
why, and the diff. The original skill is unchanged (`git status` shows nothing under
`metaskill/`).

Now evaluate the improved copy, using the command it printed:

```text
/metaskill evaluate metaskill-output/csv-dedupe-unclear-improved/improved-skill
```

**You should see** the usual table, then a line
`csv-dedupe-unclear, improved by /metaskill improve: clarity 0.xx -> 0.yy (+0.zz); ...`.
Clarity should normally go up. Model judgements vary, so a small or negative change once is
worth noting, not a failure.

**Refusals to check:**

- Run the same `improve` command again: it refuses, because the output folder exists.
- `/metaskill improve metaskill/evaluate/golden/synthetic/clarity/skills/pdf-merge`, a skill no
  step above evaluated: it says no report scored it and to evaluate it first, and writes nothing.

---

## 7. Settings

Settings change how `evaluate` and `rank` run, and are saved for your Hermes profile.

| # | Type | You should see |
|---|---|---|
| 7.1 | `/metaskill settings` | A menu of three groups: Task runs; Models and judge; Sandbox, safety and reports. (Before Hermes v0.22.5: the settings as a list, with commands.) Choose **Task runs**, then `runs_per_task`, then `2`. It says `Saved runs_per_task: 3 → 2.` Choose **Exit**. |
| 7.2 | `/metaskill settings show` | Every setting with its value and default. `runs_per_task` shows `2 (saved)`. |
| 7.3 | `/metaskill settings set run_per_task 5` (typo) | Refused: `did you mean runs_per_task?`. Nothing saved. |
| 7.4 | `/metaskill settings set runs_per_task 0` | Refused with the reason (must be 1 or more). Nothing saved. |
| 7.5 | `/metaskill settings set runs_per_task 1` | Saved, with a note that 1 run skips Robustness. |
| 7.6 | `/metaskill settings reset` | All settings back to their defaults. `settings show` now says `(default)` everywhere. |

**Leave `runs_per_task` at 2 for part 8** (`/metaskill settings set runs_per_task 2`): it halves
the number of sessions.

---

## 8. Evaluate with tasks

With a task file, every skill runs the same test prompts in a Docker sandbox, both **with** the
skill and **without** it, so the report can show whether the skill helped. This fills in Quality,
Robustness and Efficiency.

**Needs:** Docker running (`docker info` in a terminal), and the sandbox image. In a terminal:

```bash
docker pull python:3.12-slim@sha256:e70237b264442328526ff29d6b3c43bd8abcf6cbab78a949322fb69b7d91d6b6
```

The example in `examples/skill-comparison/` compares two skills that come with Hermes:
`document-to-action-items` and `meeting-action-items`. Check they are installed:

```text
/metaskill skills action-items
```

Both should be listed under "Installed skills". If not, install them with `hermes skills` and
check again.

### 8.1 Preview first (no cost)

```text
/metaskill rank document-to-action-items, meeting-action-items --tasks examples/skill-comparison/tasks.json --config examples/skill-comparison/eval-config.json --preview
```

**You should see** `Preview: nothing was run.`, then
`16 agent sessions: 2 task(s) x 2 run(s) x with and without the skill x 2 skill(s).`, the agent
model, and that the deep safety tier makes model calls for each skill. **Nothing is saved.**

### 8.2 The real run

**Cost:** 16 short agent sessions, plus judge calls. Several minutes.

The same command without `--preview`:

```text
/metaskill rank document-to-action-items, meeting-action-items --tasks examples/skill-comparison/tasks.json --config examples/skill-comparison/eval-config.json
```

**You should see**:

- A table where Quality, Robustness and Efficiency now have values, and a `lift` (how much each
  skill helped compared with no skill).
- `Took <time>.` at the end.
- In the report folder, `ranked-evaluation.md` has a section per task with every run's result,
  and a list of what the agent tried with its tools (network calls, file deletions and so on),
  compared with the runs without the skill. The sandbox blocked all of it either way.
- After it finishes, `docker ps` in a terminal shows no metaskill containers left running.

What to expect from the scores is in `examples/skill-comparison/README.md` ("What to expect").

### 8.3 Stopping a run

Start the 8.2 command again. Within a minute, type:

```text
/metaskill stop
```

**You should see** `Stopping 1 running evaluation(s)...`, then the rank command ends saying the
evaluation was stopped and **no report was written**. `docker ps` shows no metaskill containers
left.

If Hermes is still busy with the rank command and will not take a new one, press **Ctrl-C** once
to stop waiting, then type `/metaskill stop`. Ctrl-C alone does not stop the evaluation, which runs
in Hermes' background service; `/metaskill stop` does. With `/metaskill stop` sent when nothing
is running, you should see `No metaskill evaluation is running.`

### 8.4 A task file inside a skill is refused

The task file must not be inside a skill it tests, or the agent could read the answers.

```text
/metaskill evaluate examples/skill-comparison --tasks examples/skill-comparison/tasks.json
```

**You should see** an error saying the task file must be outside every evaluated skill (or that
the folder has no `SKILL.md`), and **nothing runs**.

---

## 9. Evaluation plans

Writing a task file by hand takes time. A plan has a model draft one, checks it in the sandbox,
and waits for a person to approve it before anything is scored.

**Cost:** a few model calls to draft, then up to 3 tasks × 2 runs × 2 (with and without the skill)
× 2 skills = 24 sessions when you rank.

| # | Type | You should see |
|---|---|---|
| 9.1 | `/metaskill configure document-to-action-items, meeting-action-items --name ta-demo` | A new plan with an ID like `plan-1a2b3c`, the folder its files are in, each drafted task and every check command it would run. Nothing is scored yet. |
| 9.2 | `/metaskill plans` | `ta-demo` listed as waiting for approval. |
| 9.3 | `/metaskill rank ta-demo` | Refused: the plan is not approved yet. Nothing runs. |
| 9.4 | Open the plan folder from 9.1 and read `tasks.json`. | Prompts and checks that make sense for both skills. Note anything odd. |
| 9.5 | `/metaskill approve ta-demo` | The plan is approved. |
| 9.6 | `/metaskill rank ta-demo --tasks examples/skill-comparison/tasks.json` | Refused: a plan brings its own tasks. Nothing runs. |
| 9.7 | `/metaskill rank ta-demo` | A ranking like 8.2's, on the plan's tasks. |
| 9.8 | `/metaskill ta-demo` | Nothing runs: it tells you which command runs a plan. |

Optional: edit the plan's `tasks.json` after approving (adding a space is enough), then run 9.7
again. It should be refused, because the plan changed after approval, until you run 9.5 again.

---

## 10. Optional add-ons

Both are separate plugins in `plugins/`. Install them **in a terminal**, not with `pip`, and
restart Hermes afterwards.

### 10.1 Cisco skill scanner (for Safety)

```bash
hermes plugins install CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities#plugins/metaskill-cisco
```

Accept the prompt to install the scanner. If `hermes plugins list` shows `metaskill-cisco` as
`not enabled`, run `hermes plugins enable metaskill-cisco` and accept the prompt.

**Check:** before installing, step 6.3's result says Safety is `partial` and names the add-on.
After installing and restarting Hermes, run 6.3 again: that note is gone.

### 10.2 Laya personal-data detection (for generalize)

About 1 GB to download.

```bash
hermes plugins install CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities#plugins/metaskill-laya
hermes metaskill-laya download
```

**Check:** `hermes metaskill-laya status` says Laya and its model are ready. Then restart Hermes
and run 4.1 again with `--output ta-output/laya`. In `ta-output/laya/findings.json`, the
`detectors` list now has `laya` as well as `regex`. Remove it afterwards with
`hermes plugins disable metaskill-laya` so part 4's numbers match again.

---

## 11. If something goes wrong

| What you see | What to do |
|---|---|
| `/metaskill` gives "unknown command" | The plugin is not enabled. In a terminal: `hermes plugins list`, then `hermes plugins enable metaskill`, then restart Hermes. |
| `No skill found for tests/...` | Hermes was not started in the `metaskill` folder. Check the `Folder:` line of `/metaskill`. |
| `could not be evaluated: ImportError` when calling evaluate from Python directly | Expected: evaluate needs Hermes to read skill files. Run it inside Hermes. |
| `running the tasks needs what dependencies lists` | Docker is not running, or the sandbox image is missing. Start Docker and run the `docker pull` in part 8. |
| A task run is slow, or some runs show as errors | Fewer sessions run at once when memory is low (each needs about 860 MB). Close other programs, or `/metaskill settings set max_parallel_runs 4`. Runs that could not be made are listed as errors and are not counted against the skill. |
| `the judge model's provider did not answer` | Your model provider failed or hit a rate limit. Wait a minute and run the step again. |
| Clarity or Config Cleanliness is `skipped` | No model is available for the judge. Check that you can chat with Hermes normally. |
| Every skill is "unranked" | Expected without tasks (part 6). With tasks (part 8), check the warnings line for why. |
| A message about sending the request to the agent | You typed something after `/metaskill` that is not a command. Use one of the commands in this guide. |

To clean up afterwards, delete the `ta-output/` and `evaluation-reports/` folders in the
`metaskill` folder, and run `/metaskill settings reset`.

---

## 12. Reporting what you found

For anything that did not match, please note:

- The step number (for example **5.2c**).
- The exact command you typed.
- What you saw (a copy of the reply, or a screenshot).
- Your OS, `python --version`, `hermes --version`, and whether Docker was running.
- For evaluate and rank, the report folder under `evaluation-reports/`.

Open an issue on the repository with these, one issue per problem.
