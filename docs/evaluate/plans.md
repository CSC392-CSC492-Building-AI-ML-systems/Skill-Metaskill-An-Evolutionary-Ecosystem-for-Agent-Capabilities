# Evaluation plans

Code: [`plans.py`](../../metaskill/evaluate/plans.py). Quality, Robustness and Efficiency need a
task file (evaluate.md 4.3). A plan is a task file that a model drafts **once**, a person reviews
and approves, and every later run reuses unchanged. Tasks are still never generated while a run
is made.

```
/metaskill evaluate plan meeting-action-items, document-to-action-items [--name <name>] [--note "<text>"]
/metaskill evaluate approve plan-1a2b3c       # or the name
/metaskill evaluate rank plan-1a2b3c          # evaluate <plan> for a plan with one skill
/metaskill evaluate plans
/metaskill evaluate view plan-1a2b3c     # the review again, its state and what to run next
```

A `/metaskill` command cannot stop to ask a question, so the review is a step of its own between
`evaluate plan` and `evaluate approve`. `evaluate` and `evaluate rank` with skill names and `--tasks` work as before.

**Names.** `--name demo` lets `approve`, `rank` and `evaluate` take `demo` in place of the ID. A
name is one word of up to 40 letters, digits, `-` and `_`, does not start with `plan-`, and is
unique among plans, in any case. If a name is also a skill's, `rank` and `evaluate` run nothing
and say how to give either one. The ID always works, and reports record the ID.

A plan given without an operation (`/metaskill demo`) runs nothing: the reply says which command
to type. It is not sent to the agent, which cannot run a plan.

## 1. What a plan holds

`metaskill/plans/<id>/` under the Hermes home of the profile, so outside every skill:

| File | Content |
|---|---|
| `plan.json` | skills (name, path, fingerprint), approval fingerprint, status, name (`label`), which model drafted it, dates |
| `tasks.json` | an ordinary task file |
| `fixtures/<task_id>/` | the tasks' input files |
| `examples.json` | for each task, files that make its checks pass; used only to validate, never given to an agent |
| `checks.json` | each check in plain words, and the checks dropped while drafting, with why |
| `config.json` | an ordinary evaluation config; `runs_per_task` is 2 in a new plan |

Edit any of them before approving.

## 2. Drafting

`evaluate plan` gives the judge model each skill's name, description and the start of its `SKILL.md`
(4,000 characters, hidden text removed). It is asked to test what the skills teach, such as the
result's format or where settings come from, **without saying it in the task prompt**, so that
an agent without a skill has to guess and the runs can show whether a skill helps. Where the
skills differ, it is asked to test what serves any user of the job, never what only one skill
says.

`--note` (up to 600 characters) says in your own words what the tasks should test, for example
`--note "The company comes from config.json"`. The model is told to follow it over those rules.
The note is shown in the review and kept in `plan.json`.

If the skills do clearly unrelated jobs, no plan is made; skills for the same job are compared
however much their descriptions differ in detail or quality. With one skill, the tasks test its
job with the skill and without it. It asks for up to 3 tasks, each with input files, the files a
correct answer writes (`example`), and checks.

**Checks are templates, not code** (`plan_checks.py`). The model picks a `kind` and fills in
values; Metaskill writes the check, a short command using python3's standard library only, and a
sentence the review shows:

| Kind | Passes when |
|---|---|
| `facts` | the file mentions every value |
| `must_not` | the file mentions none of the values (specific wrong claims, not common words) |
| `json_keys` / `json_value` | the file is JSON with these keys / a key holding these values |
| `table_columns` / `table_row` | the file has a table with these columns / a row with these values |
| `headings` | the file has these headings or section labels |
| `max_words` / `min_words` | the file has at most / at least so many words |
| `file_changed` / `file_unchanged` | an input file was edited / left as it was |
| `run_output` | `python3 <file>`, given an input, prints every value |

Matching ignores case, spacing, typographic quotes and dashes, and order, but a value matches as
whole words: `120` is not found in `1200`, nor `Dana` in `Danaher`, and a short or non-Latin
value cannot match every answer. (Chinese, Japanese and Korean, written without spaces between
words, match as text.) A value of several words also matches when its words appear close together
in any order, within a stretch of the answer half again as long as the value (one word more for
two or three words): "Smith, Dana" or "Dana R. Smith" for `Dana Smith`, "5 March" for `March 5`,
"The CSV export stays available; we keep it" for `keep CSV export available`. Not words scattered
through the answer: "Dana Lee and Bob
Smith" does not say `Dana Smith`, nor "March 15 ... 5 items" `March 5`. `must_not` looks for the
phrase itself, so `not approved` is not found in "approved, not rejected". A value may list alternatives separated by `|` (`March 5 |
Mar 5 | 5 March`). A table is a Markdown row (two or more `|`), a tab-separated line, or a line of
a `.csv` or `.tsv` file, not any line with a comma. `run_output` names the program in the prompt
when the agent writes it. Values travel to the command as one quoted JSON argument, never as code.

`checks.json` records each description with a hash of its command. If `tasks.json` is edited
after drafting, the review shows the edited command rather than the old description.

**The prompt says what the checks need.** The model is told to leave out of the prompt what the
skills teach (a file name, a format), so a run without a skill has to guess it. But when a check
needs something the skills do not all say, the agent could not know it, and every run would fail
for that rather than for its work. So Metaskill adds it to the prompt: the file to write, JSON
keys, table columns, headings, a length (`Write your answer to answer.md; use the headings
Decisions, Actions.`). What every skill says is left for the skills to teach. Before this, on
3 Dec 2026, 36 of 64 runs of drafted plans failed only because a check read a file no prompt
mentioned ([benchmarks/plan_drafting/RESULTS.md](../../benchmarks/plan_drafting/RESULTS.md)).

The reply is untrusted: names must be plain file names that every system can write (not `NUL` or
one ending in a dot), sizes and counts are capped (the model is told the limits), values are
plain printable text, and anything else rejects the draft with the reason. A check filled in
wrongly (an unknown kind, no file, a value too long) is dropped, not the draft.

**These are requests to a model, not guarantees.** A draft may still give away the answer, test
too little, or favour a skill whose instructions it follows closely. Read every prompt and check
before approving. A run in which skills show no lift suggests the tasks are too easy.

## 3. Validation

Each check is run in the sandbox on the untouched workspace and again with the example files.
A check that fails on the example answer, or passes before any work is done (except `must_not`
and `file_unchanged`, which guard the work), is **dropped**, and the review lists it with why. A
task left with no check that tells work from none is dropped. Only when no task is left is the
draft asked for once more, with the reasons; if that fails too nothing is saved. `approve`
validates again, since the files may have been edited: then every check must hold, as before.

Dropping a check rather than the draft is what makes drafting reliable: on 3 Dec 2026, 14 or 15
of 15 `plan` (then called `configure`) commands made a plan, against 7 of 15 when one broken check rejected the draft
([benchmarks/plan_drafting/RESULTS.md](../../benchmarks/plan_drafting/RESULTS.md)).

Validation shows a check can tell the example from nothing done. It does not show the check is
right or fair: that is what the review is for.

## 4. Running

| State | `evaluate` / `rank` |
|---|---|
| Draft | refused, with the `approve` command |
| A plan file, or the skill list in `plan.json`, changed after approval | refused until approved again |
| A plan's `tasks.json` given as `--tasks`, `tasks_path` or in a config file | refused, also once approved: run the plan by its ID or name |
| A skill changed after approval (hidden files, `__pycache__` and `node_modules` do not count) | runs the same tasks, with a warning |
| A skill is gone | refused |
| Options such as `--tasks` or `--config` with a plan | refused: the plan brings its own |
| `--override` (with `--config <file>` if wanted) | runs with the user's settings instead of the plan's `config.json`; the run and the report say so ([settings.md](settings.md) 5) |

A plan runs with its own `config.json`, not the user's saved settings (`/metaskill evaluate settings`), so it runs as it was approved. The report records the plan ID. Tasks are never regenerated; run `evaluate plan` again for new ones.

## 5. Limits

- Approval records that someone ran `approve`. It is a command only a user types: the `metaskill`
  tool has no approve operation. It is not a security boundary against an agent that can edit
  files under the Hermes home.
- Drafting costs one or two model calls, and validation needs Docker.
- Templates test what an answer says, does or how it is laid out, not tone or style: a skill whose
  value is how its text reads gets little credit. Plans written by hand (`--tasks`) can use any check.
