# Metaskill guide

**Metaskill helps you pick, share and reuse agent skills.** A skill is a folder of instructions
(`SKILL.md`) and scripts that an agent such as Hermes loads to do a job. Metaskill adds three
things to Hermes:

- **Share a skill.** `generalize` copies a skill and replaces your personal values (keys,
  emails, paths, hosts) with placeholders, so you can give it to someone else.
- **Personalize a shared skill.** `personalize` fills those placeholders with your own values.
- **Compare skills.** It scores skills on Safety, Clarity, Config Cleanliness, Quality,
  Robustness and Efficiency, and ranks them, so you can see which one to use.

Your original skills are never changed: every command writes a new copy or a report.

| Part | What you do | Time |
|---|---|---|
| [1. Set up](#1-set-up) | Get an API key, then one script installs everything | 15 min |
| [2. Share a skill](#2-share-a-skill-generalize) | Remove personal values from a skill | 10 min |
| [3. Personalize a skill](#3-personalize-a-shared-skill) | Fill a shared skill with your values | 5 min |
| [4. Score a skill](#4-score-a-skill-in-five-minutes) | Quick scores on skills Hermes already has | 5 min |
| [5. Compare skills](#5-compare-skills) | A full ranking with tasks | 20 min |
| [6. Read the results](#6-reading-the-results) | What the scores mean | 5 min |
| [7. Clean up](#7-clean-up) | Remove everything the guide made | 2 min |

---

## 1. Set up

### 1.1 What you need

- **An account with a model provider**, and an API key (1.2).
- **Docker, installed and running**, for part 5. Check with `docker info`: it should print
  details, not an error.
- **Git**, and **Python 3.9 or later** for the demo script (`python3 --version`).
- **About 14 GB of free memory** for part 5 to run at full speed. With less, it runs fewer
  sessions at once and takes longer, but still works.

You do not need to install Hermes yourself: the setup script offers to. On Windows, run
everything in this guide inside WSL.

### 1.2 Get an API key

Metaskill uses the model Hermes uses. If you already use Hermes with a model, skip this step.

1. Create an account with a model provider. We recommend **OpenAI** with **gpt-6-luna**: in our
   measurements it drafted test tasks most reliably and judged Config Cleanliness best, and it is
   among OpenAI's cheapest models. gpt-5.4-mini also works (it costs about ten times as much and
   judges Clarity a little better). Other providers work, but scores may differ from ours.
2. Add credit and create an API key in the provider's dashboard.
3. **Set a monthly spending limit** there too, so a mistake cannot cost much. The whole guide
   costs about $0.02 on gpt-6-luna (about $0.20 on gpt-5.4-mini); a $1 limit leaves plenty of
   room.

Keep the key at hand for the next step.

### 1.3 Run the setup

```bash
git clone https://github.com/CSC392-CSC492-Building-AI-ML-systems/Skill-Metaskill-An-Evolutionary-Ecosystem-for-Agent-Capabilities.git metaskill && cd metaskill && ./setup.sh
```

This downloads Metaskill into a `metaskill` folder, moves into it, and runs the setup script. Stay
in this folder: you start Hermes from it in 1.5.

The script checks each step and only does what is missing, so it can be run again safely:

1. **Hermes.** If Hermes is not installed, it asks whether to install it now with Hermes'
   official installer. Answer `n` to install it yourself from
   <https://hermes-agent.nousresearch.com/> and run the script again. A version older than
   v0.22.5 works, with a warning: only `/metaskill evaluate settings` looks different.
2. **A model.** If Hermes has no model set up, it offers to open Hermes' own `hermes model`:
   choose the provider and model (gpt-6-luna), and paste your key when Hermes asks. The key
   goes straight into Hermes' settings: the script never sees or saves it. If Hermes already
   uses another OpenAI model, it asks whether to switch to gpt-6-luna, and prints how to switch
   back.
3. **Metaskill.** It installs the Metaskill plugin and its Cisco safety scanner into Hermes.
4. **The sandbox.** It downloads the Docker image used in part 5 (skipped, with a warning, if
   Docker is not running).

It does not change your other skills, plugins or Hermes settings.

**You should see** each step with a ✓, ending with `Metaskill is ready.` If a step fails, it
says what to do. `./setup.sh --check` changes nothing and stops at the first step that is missing.

### 1.4 Install the demo skills

```bash
./demo.sh install
```

This adds four demo skills to Hermes (in `~/.hermes/skills/metaskill-demo/`, or under
`$HERMES_HOME` if you set it) for parts 2 and 3, all for an invented company:

- `demo-incident-runbook`: an on-call runbook in several files, with keys, a password, emails,
  hosts and a chat channel, and look-alikes that should be left alone (an example email, public
  links, an environment variable).
- `demo-meeting-notes` and `demo-weekly-report`: a team's meeting-notes and weekly-report skills,
  with its settings where a real team would put them (a bucket, a Jira site and token, a channel,
  a time zone, a dashboard host, a currency, a database password), and look-alikes to keep.
- `demo-clean`: a skill that reads every setting from its config.

Their keys, emails and hosts are fake and do not work anywhere. They stay installed, and
Hermes can use them like any skill, until part 7 removes them: do not ask Hermes to run them
(the runbook has scripts that would try to page, push and roll back).

### 1.5 Start Hermes

```bash
hermes
```

Start it from the `metaskill` folder, so the files Metaskill writes land there. Everything from
here on is typed into Hermes unless it says "in a terminal".

You use Metaskill with `/metaskill` commands. Two to start with:

| Type into Hermes | What it does |
|---|---|
| `/metaskill` | Lists every command. |
| `/metaskill skills` | Lists the skills you can use, by name: the demo skills, and about 58 that come with Hermes. |

A skill can be named by its name (`demo-incident-runbook`), its category and name
(`productivity/meeting-action-items`), or a folder path. A typo gets a `Did you mean ...?` and nothing runs.

---

## 2. Share a skill (generalize)

`generalize` makes a shareable copy of a skill: personal values are replaced with placeholders
like `{{config.api_token}}`, and a config file lists what each placeholder needs.

**1. Look at the skill first.** In a terminal, open
`~/.hermes/skills/metaskill-demo/demo-incident-runbook/`. Its `SKILL.md`, `scripts/`,
`config/settings.env` and `references/` hold a Slack webhook, a GitHub token, a database
password, an email, a home folder path, internal hosts and a chat channel, all fake, next to
things a real runbook has that are not personal.

**2. Generalize it.**

```text
/metaskill generalize demo-incident-runbook
```

**You should see** how many values were replaced, how many are **left for review**, and where the
copy was saved (`metaskill-output/demo-incident-runbook-template/`, in the folder Hermes was
started from). It holds:

- `generalized-skill/`: the copy, with placeholders.
- `config.example.json`: one empty field per placeholder.
- `findings.json`: every value found, by file, line and kind, **without the value itself**.

**Why some are left for review:** keys, passwords, personal emails and home paths are clearly
personal, so they are replaced. Others could be either: an internal host might be your company's
or one from documentation, and a chat channel might be your team's or one every workspace has.
Those are listed and left unchanged until you decide.

**3. Check the result against what was planted.** In a terminal:

```bash
./demo.sh check metaskill-output/demo-incident-runbook-template
```

It lists each fake value and what generalize did with it (replaced, left for review or missed),
whether that was expected, and the look-alikes it left alone, such as `user@example.com` and the
`PAGERDUTY_TOKEN` environment variable.

**4. Decide the ones left for review (optional).** List them:

```text
/metaskill generalize review demo-incident-runbook
```

Each is shown by number, file, line and kind, without the value: open the skill at that line to
see it. Then approve or skip them, for example:

```text
/metaskill generalize review demo-incident-runbook approve all
```

(`approve 1,3 skip 2` decides them one by one; on Hermes v0.22.5 or later, plain
`/metaskill generalize review demo-incident-runbook` asks about each in turn.) It generalizes again into
`metaskill-output/demo-incident-runbook-reviewed/`, where the approved values are placeholders
too, and says which `personalize` command to run next.

**5. Try the others.** In `demo-meeting-notes` and `demo-weekly-report`, generalize replaces the
token, password, email and home path, and leaves the bucket, Jira site, channel, time zone,
dashboard host and currency for review. `demo-weekly-report` also names a person, which `check`
lists as missed: names are not detected by their shape. `demo-clean` reads every setting from its
config: generalize should replace nothing. Check each with `./demo.sh check`.

On a skill from your own work, look through the result before you share it. Generalize finds
values by their shape, so a name or a value written in an unusual way can be missed.

---

## 3. Personalize a shared skill

`personalize` fills a generalized skill's placeholders with your values.

**1. Get a config to fill in.** Run personalize without a config:

```text
/metaskill personalize metaskill-output/demo-incident-runbook-template
```

It writes `demo-incident-runbook-config.json` in your folder, with one empty field per
placeholder, and lists what each field is. Open it and put your own value between each pair of
quotes. Use made-up but realistic values (such as `jordan.lee@northwind-robotics.io`):
generalize ignores `example.com` addresses, so they would not be found if you generalize the
personalized skill again. Or, instead, let the demo script write the same file with made-up
values: `./demo.sh fill metaskill-output/demo-incident-runbook-template`.

**2. Personalize.**

```text
/metaskill personalize metaskill-output/demo-incident-runbook-template --config demo-incident-runbook-config.json
```

**You should see** how many placeholders were filled, and where the result was saved. Open it:
your values are in place, with no `{{config.` left. The report and Hermes' reply give counts and
names only, never your values.

A config with a missing field, a bad email, or a value that a script would run as code is
refused, and nothing is written.

---

## 4. Score a skill in five minutes

Scoring works on any skill. These use skills that come with Hermes.

| Type into Hermes | You should see |
|---|---|
| `/metaskill evaluate meeting-action-items` | Safety 1.00, Config Cleanliness 1.00 and a good Clarity score: a clean, clear skill. |
| `/metaskill evaluate xlsx` | Safety around 0.6, from one finding: it installs a package without a fixed version (`pip install openpyxl`). The report gives the file and line. |

**Cost:** a few model calls each: well under a cent on gpt-6-luna, and under a minute.

**Why no overall score?** Without tasks, Metaskill can only read a skill, not watch it work,
so Quality, Robustness and Efficiency are `skipped`. A skill needs all six scores for an overall
score, and to be ranked against others. Part 5 runs the tasks that fill them in.

---

## 5. Compare skills

To score how well a skill does its job, Metaskill runs test tasks with the skill and without it,
inside a Docker sandbox, and compares the results. You do not have to write the tasks: a **plan**
has the model draft them, and you approve them before anything is scored.

This example compares two skills that come with Hermes, both of which turn text into action
items.

**1. Draft a plan.**

```text
/metaskill evaluate plan document-to-action-items, meeting-action-items --name actions
```

You get a plan named `actions` with up to 3 drafted tasks, each with the prompt the agent gets and
the checks that decide if it passed. Nothing is scored yet. Read them: they should make sense for
both skills. You can edit `tasks.json` in the plan's folder if one does not. Drafting takes
under a minute and about $0.02.

If it says `the drafted tasks did not pass validation, so no plan was saved`, run the same
command again: the model drafts different tasks each time, and Metaskill only keeps a draft
whose checks work.

**2. Approve it.**

```text
/metaskill evaluate approve actions
```

A plan only runs once a person has approved it, and again after any change to it.

**3. See what it would cost, without running anything.**

```text
/metaskill evaluate rank actions --preview
```

It says how many agent sessions and model calls the run makes. Nothing runs.

**4. Run it.**

```text
/metaskill evaluate rank actions
```

**Cost:** about 16 short agent sessions plus a few judge calls: about $0.02 and 2 minutes on
gpt-6-luna (about $0.15 and 3 minutes on gpt-5.4-mini).

**To stop a run**, type `/metaskill evaluate stop`. **Ctrl-C does not stop it**: the run continues in the
background. If Hermes is busy and will not take the command, press Ctrl-C once, then type
`/metaskill evaluate stop`.

When it finishes, you get a ranking table and a recommendation, and a report folder under
`evaluation-reports/`. Part 6 explains how to read it. `/metaskill evaluate plans` lists your plans.

Drafted tasks differ each time, so results vary between plans: in our runs these two skills
sometimes showed a lift (the skill helped), often none, since a capable agent already does much
of what they teach. A plan whose runs all fail, with each
skill and without one, has tasks nobody could pass: draft a new one with `evaluate plan`.

> Advanced: you can write the tasks yourself and pass them with `--tasks <file>`. See
> `examples/skill-comparison/` for an example and `docs/evaluate.md` for the format.

---

## 6. Reading the results

Every score is from **0 to 1**; higher is better.

| Score | What it measures | Needs |
|---|---|---|
| **Safety** | Dangerous commands: deleting files without asking, force-pushing, dropping a database, printing secrets, `curl \| sh`. | Nothing |
| **Clarity** | How clear and complete the instructions are, judged by the model. | A model |
| **Config Cleanliness** | Whether one person's or company's values (emails, hosts, buckets, channels…) are written into the skill, where another user would have to edit it. Missing setup documentation is listed in the report but not scored. | A model |
| **Quality** | How often tasks pass with the skill, and how much the skill helps. | Tasks |
| **Robustness** | How consistent results are across repeated runs. | Tasks |
| **Efficiency** | Tokens, model calls and tool calls used. | Tasks |

- **overall**: a weighted mean of all six. A skill missing any score has no overall and no rank.
- **lift**: the pass rate with the skill minus the pass rate without it. `+0.40` means the skill
  passed 40% more of the tasks than the agent did alone. A lift of 0 or below means the skill did
  not help on these tasks, and the recommendation says so.
- **partial**: the score is real but ran with less than it should have. For example, Safety is
  partial without the Cisco scanner.
- **skipped**: not scored this time, with the reason in the report.

The report folder (`evaluation-reports/<date-time>/`) has `ranked-evaluation.md`, the same in
readable form: every finding with its file and line, each task's runs, and what the agent tried
to do with its tools (the sandbox blocks network access and changes outside it).

Scores judged by a model vary a little from run to run, and between models: gpt-6-luna gives
lower Clarity scores than gpt-5.4-mini and separates clear from unclear skills less sharply. A
close result can flip on a second run.

---

## 7. Clean up

In a terminal, from the `metaskill` folder:

```bash
./demo.sh remove
```

This removes the demo skills from Hermes, then asks before deleting each file or folder
the guide wrote in this folder: `metaskill-output/demo-*`, the `demo-*-config.json` files
and `my-config.json`. Your other skills and outputs are untouched, and so is
`evaluation-reports/`: delete the reports you do not need yourself. If `./setup.sh` switched your model to
gpt-6-luna, it asks whether to switch back to the one you had (unless you have changed it
since). Then, in Hermes, `/metaskill evaluate settings reset` if you changed any settings.

The Metaskill plugin stays installed. To turn it off: `hermes plugins disable metaskill`.

---

## If something goes wrong

| What you see | What to do |
|---|---|
| `/metaskill` gives "unknown command" | In a terminal, run `./setup.sh` again, then restart Hermes. |
| `✗ Unknown command: rank` (or `review`, `configure`, `approve`...) | That command moved under `generalize` or `evaluate`, and nothing ran. Type the form it shows, such as `/metaskill evaluate rank a, b`. |
| `No skill found for ...` | Check the name with `/metaskill skills`. For a path, check the `Folder:` line of `/metaskill`: paths start from there. |
| A demo skill is not found | Restart Hermes after `./demo.sh install`. |
| `the drafted tasks did not pass validation` | Run the same `evaluate plan` command again: each draft is different. |
| `Every task run failed, with each skill and without one` | The plan's tasks are at fault, not the skills. Draft a new plan with `evaluate plan`, and read its checks before approving. |
| Clarity or Config Cleanliness is `skipped` | No model is available. Check that you can chat with Hermes normally. |
| `the judge model's provider did not answer` | Your provider failed or hit a rate limit. Wait a minute and try again. |
| Part 5 is slow, or some runs show as errors | Low memory runs fewer sessions at once. Close other programs, or `/metaskill evaluate settings set max_parallel_runs 4`. Runs that could not start are not counted against the skill. |
| `running the tasks needs ...` | Docker is not running. Start it and try again. |

## Reporting a problem

Please note the part and step, the exact command, what you saw (copy or screenshot), your OS,
`hermes --version`, and for parts 4 and 5 the report folder under `evaluation-reports/`.

## More

- [TESTING.md](TESTING.md): a step-by-step check of every feature, including the error cases.
- [docs/evaluate.md](docs/evaluate.md): how each score is computed.
- [docs/design.md](docs/design.md): how generalize and personalize work.
- Optional add-ons: Laya finds names, addresses and other free-form personal data for
  generalize (about 1 GB); gVisor adds a stronger sandbox on Linux. See TESTING.md.
