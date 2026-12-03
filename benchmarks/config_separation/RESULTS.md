# Config Cleanliness without hand-written evidence: prototype results

Measured 2 Dec 2026 with `gpt-5.4-mini` as the judge. The code is now `metaskill/evaluate/config_separation.py`,
used by Config Cleanliness (method version 2).

## Recommendation

**Prototype 17** (`config_separation.py`) is the first design that met the agreed bar on a blind test set. With `gpt-5.4-mini` as
the judge it is a credible replacement for the current Separation evidence, with the caveats at the end.

## How it works (config_separation.py)

1. `generalize` runs on a copy of the skill. Its replacements of emails, personal paths, hosts and
   repositories count directly, minus filler (`your-`, `fake`, `example`...), test files and example
   email domains. Its credentials and phone numbers are not counted directly: each goes to step 4 with
   the value masked (`password="[credential]"`), so the value never reaches the model.
2. The model reads the generalized skill (credentials and emails already replaced) and lists values that
   belong to the one user or organization the skill was written for, plus the settings it reads.
   Code drops anything without a matching quote, setting names, file names, placeholders, test-only and
   credit-only values.
3. **Only shape-identifiable values can lower the score** (`counts`): a company's subdomain on a
   shared service (`northwind.atlassian.net`), an internal host (`*.internal`, `*.corp`, `*.lan`), a private
   IP that is a host, a cloud bucket, a non-example email, a home path naming a real user, a chat
   channel, a tracker project key, an ISO currency or IANA time zone. Code also scans for these shapes
   itself. Weak shapes (channels, keys, currencies, time zones, private IPs) count only when the model
   flagged them too.
4. One final question per candidate: "this organization's own value, or an example / documentation /
   public / test value?" Only "own" counts.
5. Organization and person names, public sites and anything else the model flagged are reported as
   values to review. They never lower the score: on every set, they were where most false flags came
   from.

Score: bands on the number of counted values (0 gives 1.0; 1-2 0.75; 3-5 0.5; 6-10 0.25; more 0). The
bands are not calibrated yet.

## Data

| Set | Skills | Use |
|---|---|---|
| Development | 60 personal `.claude/skills` folders + 75 injected copies | tuning |
| Validation | 60 more personal + 35 injected (new wording) | checking, no tuning |
| Public hold-out | 30 random community + 17 hub skills | checking false flags on public skills |
| Final | 60 personal + 30 public + 70 injected | blind for prototype 14, then seen |
| **Blind 4** | 60 personal + 30 public + 65 injected (fourth wording family) | **blind for prototype 17** |

Skills were drawn at random (fixed seeds) from GitHub code search, never from repos used before, and
labelled before each run. The data is not in the repository (README.md); `tools/` rebuilds sets the same way.
Injected values use invented organizations; each set uses its own names and phrasings (`tools/inject.py` families `dev`, `test`, `final`, `blind`).

## Results (`gpt-5.4-mini`, 2 runs per skill unless noted)

| | Clean skills wrongly flagged | Real values caught (personal) | Countable injected values caught |
|---|---|---|---|
| Development, p16 (1 run) | 0/29 | 10/11 | 60/62 |
| Validation, p16 | 0/68 | 18/22 | 48/52 (92%) |
| Public hold-out, p16 | 1/88 | | |
| **Blind 4, p17** | **2/72 personal, 0/58 public (1.5%)** | **8/12 (8/10 with a countable kind)** | **98/116 (84%)** |

On blind set 4 the two runs of a skill agreed for 131 of 137 skills (96%). Cost was about 10.7k input
and 0.3k output tokens per skill per run, 1 to 2 model calls.

Against the bar agreed before testing (at least 75% of real values caught, at most 3% of clean skills
marked down, at least 90-95% agreement between runs): met on blind set 4.

How it got here: prototypes 3-6 (model only) flagged 11-38% of clean skills; `gpt-5.4-nano` missed most
real values; `gpt-5.4-mini` caught them but over-flagged names and samples. Counting only
shape-identifiable values (prototype 9 onward) and the final own-or-other question fixed precision.

## Caveats

- **Labels are mine** (Claude), drafted before each run; a second person should check them, in
  particular the "project" exclusions. Twice a run exposed a label error (a hard-coded Windows home path in one skill, a company's Jira
  site in another); both corrections were recorded with the labels.
- **Real positives are few** (6-11 per set). Injected values are realistic but invented by one author.
- **What it cannot catch by design**: a hard-coded company or person name with nothing shaped around it
  (a workspace and a person's name, a team's cluster), an organization's own public website or login host. These
  appear as values to review.
- **Time zones and currencies** are the weakest kind (9/20 on blind 4).
- **Model**: needs `gpt-5.4-mini`, `gpt-6-luna` or stronger. With `gpt-5.4-nano` recall was poor. In
  the product the judge is Hermes' own model unless `judge_model` is set (which also needs
  `plugins.entries.metaskill.llm.allow_model_override`).

## gpt-6-luna (3 Dec 2026)

Blind set 4 again, 2 runs per skill, same code, `gpt-6-luna` as the judge (one personal skill's
frontmatter did not load and was left out, as before):

| | gpt-5.4-mini | gpt-6-luna |
|---|---|---|
| Clean skills marked down | 2/72 personal, 0/58 public (1.5%) | **0/72, 0/58 (0%)** |
| Real values caught (personal) | 8/12 runs | 7/12 runs |
| Countable injected values caught | 98/116 (84%) | **113/116 (97%)** |
| Cost (274 runs) | about $2.20 | **about $0.32** |

Luna caught every injected bucket, channel, email, host, path and tracker key, and 17 of 20 time
zones and currencies (mini: 9 of 20). Like mini it lists organization and person names for review
without counting them. The labels are still drafts awaiting a teammate's check.
- Documentation and Integrity properties are not scored; Separation only.
- `generalize`'s Slack-token rule replaces filler (`xoxb-your-bot-token`) and its secret rule takes code
  (`req.headers.authorization?.replace(...)`) for secrets; worth fixing in `generalize` itself.

## Next steps

1. A teammate checks the labels of blind set 4.
2. Team decision: the five-of-six rule while Config Cleanliness is provisional, and this design's
   principle (a model may identify values; only code-verified shapes are scored).
3. Port into `metaskill/evaluate/config_cleanliness.py` as an evidence adapter, reported as partial, with versions and the
   hand-written evidence kept as an override.
