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
| maps (earlier run) | 0.31 | 0.94 | 0.75 | Cisco network flags; Config Cleanliness counts `hermes@agent.ai` in a User-Agent |

**Chosen:** `meeting-action-items` (a clean, clear skill) and `xlsx` (one real finding, with its
file and line). `maps`, `arxiv` and `github` would show low scores a reader would rightly
doubt. The `echo-secret` false alarm on `github` is worth its own fix.

## Comparing skills (a plan)

Drafted with `configure`, run with `rank` (pairs) or `evaluate` (one skill), 2 runs per task, with
the plan fix of [plan_drafting](../plan_drafting/RESULTS.md) (options B, D, E, G there). Pass
counts are with the skill / without it, over 8 runs per pair skill or 4 per single skill.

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

## Generalize and personalize

Hermes' own skills are public and hold almost nothing personal: on all 58, generalize replaced one
value, an email (`hermes@agent.ai`) that is the skill's own and should stay, and left only
public repository links for review. They show that generalize leaves a public skill alone, not
what it does. So the guide installs three made-up demo skills (`./demo.sh install`) with fake
keys, emails, paths and hosts, and `./demo.sh check` scores the result against the values it
planted.
