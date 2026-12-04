# Improve

`/metaskill improve <skill> [--report <file>] [--output <dir>]` rewrites a skill from the feedback
of its last evaluation, into a copy. Evaluating the copy then shows each score before and after.
Code: `metaskill/improve/__init__.py`. Tests: `tests/test_improve.py`.

## 1. What it does

1. **Finds the feedback.** The newest report under the reports folder (the `output_dir` setting,
   `evaluation-reports/` by default, from the session's folder) whose `ranked-evaluation.json`
   has a result for a skill of this name. Report folders are named by time, so the newest is
   the last by name; at most 200 are searched. `--report` names one report instead (its folder
   or its JSON). A report that scored two skills of this name is refused: their feedback cannot
   be told apart. No report: nothing is asked or written, and the user is told to evaluate first.
2. **Asks the model once**, through the "Metaskill judge" task (the same model and settings as
   the evaluation judge, `judge.Judge.ask`), with:
   - the skill: name, description, SKILL.md body and bundled text files (each cut at 6,000
     characters), with hidden text stripped as for every judge;
   - the result: each dimension's score, status and reason, Clarity's ratings with their
     quotes, Safety and Config Cleanliness findings, and the with-skill task runs that failed
     (at most 40 of each).
   The model returns the new SKILL.md body, a new one-line description (or none) and a list of
   changes, each tagged with the dimension it addresses. It is told to fix what the feedback
   names, weakest dimension first, keep the skill's purpose and its references to its files,
   and never address an evaluator.
3. **Checks the reply**, which is untrusted, and writes nothing if:
   - the body holds hidden text (an HTML comment, invisible characters), which an agent would
     read and a reviewer would not see;
   - the body starts with a frontmatter block of its own;
   - the body is under 40 characters, or over 40,000 (or twice the old body, if larger);
   - nothing changed.
   An unusable description (over 1,024 characters, several lines, hidden text) keeps the old
   one and does not fail the call.
4. **Writes the copy**, staged beside the output and moved into place when complete:

   ```text
   metaskill-output/<skill>-improved/
       improved-skill/     SKILL.md rewritten; every other file copied as it is
       improvement.json    the scores before, the report, the changes, the new SKILL.md's SHA-256
       CHANGES.md          the scores before, the changes and the diff of SKILL.md
   ```

   The frontmatter is kept byte for byte, except a one-line `description:`, which is replaced
   (JSON-quoted, so it is valid YAML). A description written over several lines is kept. Links
   in the skill are not followed or copied. An existing output folder is never overwritten.

## 2. Seeing the improvement

When `evaluate` or `rank` is given a folder named `improved-skill` with an `improvement.json`
beside it, the response gets an `improvements` line per such skill, printed under the table:

```text
tidy, improved by /metaskill improve: clarity 0.40 -> 0.85 (+0.45); safety 0.80 -> 0.80 (+0.00)
```

Only dimensions scored both times are compared. The line also says when:

- SKILL.md was edited after `improve` (its hash no longer matches);
- the scores before came from task runs and this evaluation ran none: give the same `--tasks`
  file to compare Quality, Robustness and Efficiency;
- the report has more than one skill of that name (ranking the original and the copy together,
  which keep the same name), so the rows cannot be matched: the table still shows both, and
  evaluating the copy on its own gives the comparison.

## 3. What the response holds

As for every operation (AGENTS.md rule 1), the response and the command's text hold names,
scores, counts and paths: never the skill's text, quotes or finding text, which go to the model
and into `CHANGES.md` only.

## 4. Limits

- **Only SKILL.md is rewritten.** Findings in scripts or other files are shown to the model, but
  it cannot change those files, so they remain; `CHANGES.md` is where to see what was attempted.
- **Judge scores vary.** Clarity and Config Cleanliness come from a model; the same skill can
  score a little differently on two runs, so a small change, either way, proves little.
  Run the evaluation again, or use tasks, before relying on it.
- **The improver and the judge are the same model by default.** It is told not to write for the
  evaluator, and the judge is told to treat skill text as data, but a rewrite can still suit
  that model's taste more than a person's. Review the diff.
- **The report is matched by name, not content.** If the skill changed after the report was
  written, the feedback may be about an older version.
- **One step.** `improve` does not evaluate the copy itself or loop until scores stop rising;
  each round is `improve`, review, `evaluate`, and `improve` on the copy (with `--output`) again.
