# Which skills the guide uses

The guide's examples should give a result a newcomer can read without explanation: no alarming
score that is a false alarm, no run where everything fails. Measured 3 Dec 2026 on gpt-5.4-mini,
`main` at 5aada78, with the Cisco add-on installed, on skills that come with Hermes.

## Scoring one skill (no tasks)

`/metaskill evaluate <skill>`. Each took 20 to 46 seconds and under $0.06 of judge calls ($0.21
for all 12).

| Skill | Safety | Clarity | Config Cleanliness | Note |
|---|---|---|---|---|
| meeting-action-items | 1.00 | 0.93 | 1.00 | |
| test-driven-development | 1.00 | 0.93 | 1.00 | |
| grounded-citations | 1.00 | 0.94 | 1.00 | |
| email-inbox-triage | 1.00 | 0.91 | 1.00 | |
| weekly-review-planning | 1.00 | 0.88 | 1.00 | |
| systematic-debugging | 1.00 | 0.87 | 1.00 | |
| document-to-action-items | 1.00 | 0.85 | 1.00 | |
| humanizer | 1.00 | 0.73 | 1.00 | |
| youtube-content | 1.00 | 0.72 | 1.00 | |
| xlsx | 0.61 | 0.81 | 1.00 | One LOW finding, `pip install openpyxl` with no version: real and easy to explain |
| arxiv | 0.31 | 0.81 | 1.00 | Cisco flags its ordinary network calls |
| github | 0.11 | 0.72 | 1.00 | Mostly a false alarm: `echo-secret` flags `echo "Using: $AUTH"`, where AUTH is `gh` or `git` |
| maps (earlier run) | 0.31 | 0.94 | 0.75 | Cisco network flags; Config Cleanliness counts `hermes@agent.ai` in a User-Agent. Same day and setup (gpt-5.4-mini, Cisco, `main` at 5aada78), run alone before the 12 |

**Chosen:** `meeting-action-items` (a clean, clear skill) and `xlsx` (one real finding, with its
file and line). `maps`, `arxiv` and `github` would show low scores a reader would rightly
doubt. The `echo-secret` false alarm on `github` (`AUTH` is one of the secret name parts in
`checks.py`, so `echo "Using: $AUTH"` is HIGH although `$AUTH` is `gh` or `git`) is #124.

## Comparing skills (a plan)

Drafted with `configure`, run with `rank` (pairs) or `evaluate` (one skill), 2 runs per task.
**These need the plan fix of #121**: they were measured with its options B, D, E and G (its
`benchmarks/plan_drafting/RESULTS.md`); on `main` before it, most of these plans failed every run
on a file no prompt named.

- **Runs:** how many plans were drafted and run for the set, each a separate `configure`.
- **Lift seen:** for each of those runs, the lift of each skill (its pass rate with the skill
  minus without), as skill 1 / skill 2 for a pair, in the order the set names them; one value for
  a single skill. Each lift is over 4 runs with the skill and 4 without (2 tasks x 2 runs).

| Set | Runs | Lift seen | Cost per run | Note |
|---|---|---|---|---|
| document-to-action-items vs meeting-action-items | 4 | +0.50/+0.50, +0.75/0.00, +0.25/0.00, 0.00/0.00 | $0.11 to $0.14 | The clearest lift; one draft failed every run (an exact JSON layout) |
| systematic-debugging vs python-debugpy | 6 | mostly 0.00 to +0.25 | $0.12 to $0.32 | Agents pass without the skill too: the tasks are easy |
| requesting-code-review vs simplify-code | 3 | -0.25 to +0.25 | about $0.20 to $0.25 | Mixed, and drafts often fail (they use `pytest`, which the sandbox lacks) |
| email-inbox-triage (alone) | 5 | +1.00 once, else 0.00 | about $0.10 | Usually fails every run on an exact JSON layout |
| humanizer (alone) | 5 | -0.25 to +0.25 | about $0.05 to $0.09 | Wording checks; noisy |

**Chosen:** `document-to-action-items` vs `meeting-action-items`. It is the pair most likely to
show the skills helping, runs in about 2 to 3 minutes, and costs about $0.15 with drafting.
Results vary between drafts, so the guide says to expect some variation and to run `configure`
again if drafting fails.

**Drafting failed about a third of the time** in these runs (`the drafted tasks did not pass
validation`): the model's example answer failed its own checks, or a check needed a tool the
sandbox lacks (`pytest`, `node`). #121 addresses it: with checks built from templates, 14 or 15 of
15 `configure` commands made a plan.

## Generalize and personalize

Hermes' own skills are public and hold almost nothing personal: on all 58, generalize replaced one
value, an email (`hermes@agent.ai`) that is the skill's own and should stay, and left only
public repository links for review. They show that generalize leaves a public skill alone, not
what it does. So the guide installs made-up demo skills (`./demo.sh install`) with fake
keys, emails, paths and hosts, and look-alikes that should be left alone, and `./demo.sh check` scores the result against the values it
planted. (`./demo.sh` comes with the guide, #120.)

## How these were run

Everything ran on a live Hermes with the plugin linked, through the `/metaskill` command handler
(not the agent), on gpt-5.4-mini with the `metaskill-cisco` add-on:

- **Scoring one skill:** `/metaskill evaluate <skill>` once per skill, no task file, default settings.
- **Comparing skills:** for each set and plan option, `/metaskill configure <skills> --name <label>`
  (at most two `configure` commands, each up to two drafts), then `/metaskill approve <label>` and
  `/metaskill rank <label>` (or `evaluate` for one skill). The plans' own `config.json` set
  `runs_per_task` to 2.
- **Generalize:** `generalize_skill` from Python on each of the 58 skills installed with Hermes.

Model calls were counted from the reports' `judge_usage` and each run's `metrics`, priced at
gpt-5.4-mini's list prices.
