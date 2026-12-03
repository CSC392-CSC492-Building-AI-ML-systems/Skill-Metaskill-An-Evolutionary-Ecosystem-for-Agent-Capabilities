# Plan drafting: tasks an agent can pass

Measured 3 Dec 2026 on gpt-5.4-mini (drafting, agent and judge), `main` at 5aada78, Hermes skills
as installed with Hermes. Total cost $5.52.

## The problem

A plan comparing `document-to-action-items` and `meeting-action-items` failed all 16 runs, with
each skill and without one. Every check read `output.txt`; no prompt and neither skill said to
write it. The agents' replies were right ("Dana must review the draft by March 5") and still
failed with `FileNotFoundError`. The recommendation then picked a skill by its Clarity alone.

## Method

Five task sets, each drafted with `configure`, approved and run with `rank` (pairs) or
`evaluate` (one skill), 2 runs per task, with and without the skill. A `configure` that failed
was tried once more.

| Set | Skills |
|---|---|
| T1 | document-to-action-items, meeting-action-items |
| T2 | systematic-debugging, python-debugpy |
| T3 | requesting-code-review, simplify-code |
| T4 | email-inbox-triage |
| T5 | humanizer |

Options:

- **A**: `main`, unchanged.
- **B**: code adds `Write your answer to <file>.` to a prompt when the example answer writes a
  file that is no input, not in the prompt and not named by every skill.
- **C**: checks may also match the agent's reply with a regular expression.
- **D**: the drafter is told the prompt must name any file a check reads, unless every skill does.
- **E**: B, and the drafter is told a check may only require what the prompt or every skill
  states: file, format and exact words; prefer facts from the input files over wording.
- **F**: E, plus naming the tools checks may use, one-skill plans, and 3 draft attempts.
- **G**: E, plus the same rule for structure (keys, fields, order).

## Results

| Option | Plans made | Runs failing on a missing file | Pass with skill | Pass without | Sets where every run failed |
|---|---|---|---|---|---|
| A | 5/5 | **36/64** | 12/32 | 12/32 | 3/5 |
| B | 4/10 | 0/48 | 10/24 | 7/24 | 1/4 |
| C | 3/5 | 0/40 | 8/20 | 8/20 | 2/3 |
| D | 7/10 | 2/80 | 24/40 | 18/40 | 1/7 |
| **E** | 7/10 | **0/104** | **35/52** | 29/52 | 2/7 |
| F | 4/5 | 0/48 | 6/24 | 8/24 | 3/4 |
| G | 5/10 | 0/56 | 14/28 | 12/28 | 2/5 |

E was run 2 rounds, G 2, D 2, B 2, the others 1. Drafts vary, so a few sets per option is a
small sample: read the missing-file column, which is large and consistent, before the others.

- **Missing files** were the main cause of failure on `main` (4 of 5 sets). Every option removes
  most of them; only E removed all of them without fewer plans being made.
- **Reply checks (C)** turned into keyword matches (a reply had to contain "review"), so correct
  answers failed on wording.
- **More rules (F, G)** made drafts fail validation more often without fewer all-fail sets.
- **What still fails every run** after E: checks that expect an exact JSON layout (keys, ids in
  an order) the prompt does not give, and checks a drafted example itself does not pass. So `rank`
  now recommends no skill when every run failed, with each skill and without one, and says to
  check the tasks.
- **Drafting fails** about a third of the time under every option (`the drafted tasks did not
  pass validation`): the model's example answer fails its own checks, or a check uses a tool the
  sandbox lacks (`pytest`, `node`). Running `configure` again works. Not addressed here.

The scripts and logs are not kept in the repository: they drove a live Hermes against the
user's model account.
