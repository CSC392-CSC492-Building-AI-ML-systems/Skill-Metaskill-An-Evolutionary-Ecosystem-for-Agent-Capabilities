---
name: guide
description: How to run the metaskill tool - find the skill's path, pick generalize, personalize, evaluate, rank or improve, find the config.
metadata:
  hermes:
    requires_tools: [metaskill]
---

# Using the metaskill tool

`metaskill` turns a Hermes skill into a shareable template (**generalize**) or fills a
template with a user's values (**personalize**), scores a skill (**evaluate**), compares
several (**rank**) or rewrites one from its last evaluation's feedback (**improve**). Follow these steps in order.

## 1. Resolve the skill to a path

The tool needs a path, not a name. If the user gave a skill name (for example
`gcp-file-transfer`):

1. Call `skill_view("<name>")`. Its result includes `skill_dir`; pass that as `skill_path`.
2. If `skill_view` cannot find it, call `skills_list` and look for close matches.

If no skill matches, or more than one could be meant, ask the user which one. Do not guess.
If the user gave a path instead of a name, use it as is.

## 2. Confirm the path exists

Check that the directory or file is there before calling the tool. If the tool replies
`skill_path does not exist`, go back to step 1. Do not retry with the same value.

## 3. Choose the operation

- **generalize**: the user wants to share, publish, template or anonymize a skill, or to
  remove their personal values (keys, emails, paths, hostnames, org names) from it.
- **personalize**: the user has a generalized skill (a template with placeholders) and
  wants it filled in with their own values.

- **evaluate**: the user wants one skill scored. **rank**: the user wants several compared;
  pass `skill_path` as a comma separated list. If no skills were named, ask: all installed
  skills, or a set they list. Output defaults to `./evaluation-reports/`. `config_path` is
  optional evaluation settings for these two; without it, the user's saved settings apply.
- **settings**: the user asks what evaluate or rank will use (runs, parallel sessions,
  safety tier, models). It only reads them, with no `skill_path`. To change one, tell the
  user to type `/metaskill settings`; never write a config file to change them.
- **Task runs (evaluate and rank only).** `tasks_path` is a task file of test prompts with
  checks. With it, every skill runs those tasks in a sandbox with and without the skill,
  and quality, robustness and efficiency can be scored. Each task runs several times per
  skill, so it makes **many real model calls**: say so and get the user's OK before
  passing it. Use a task file only the user gave or named; never write one yourself.
  Without `tasks_path`, no task runs and those dimensions are skipped. A response's `hints`
  may name a task file found beside the skill: tell the user, and pass it only if they ask.

- **improve**: the user wants a skill made better, or its evaluation's problems fixed. It
  needs an earlier evaluate or rank report that scored the skill: if the response says there
  is none, offer to evaluate it first. It makes one model call, writes an improved copy
  (`improved-skill/` in the output) and never changes the skill. Tell the user to review
  `CHANGES.md`, then evaluate the copy (the response's `next`): that evaluation shows each
  score before and after in `improvements`.

If the request is unclear, ask the user which one they want.

## 4. For personalize, find the config

`personalize` needs `config_path`, a JSON file with the user's values.

1. Look next to the generalized skill for a filled-in config such as `config.json`.
   `config.example.json` holds only example values, so it is not the user's config.
2. If there is no config, tell the user the generalized skill includes
   `config.schema.json` and `config.example.json`, and ask them to fill in a copy.
   Never invent values.

## 5. Call the tool

```
metaskill(operation="generalize", skill_path="<dir>")
metaskill(operation="personalize", skill_path="<dir>", config_path="<file>")
metaskill(operation="evaluate", skill_path="<dir>")
metaskill(operation="rank", skill_path="<dir1>,<dir2>")
metaskill(operation="rank", skill_path="<dir1>,<dir2>", tasks_path="<task file>")
metaskill(operation="improve", skill_path="<dir>")
```

`output_path` is optional and defaults to `./metaskill-output/<skill>-template`,
`./metaskill-output/<skill>-personalized` or `./metaskill-output/<skill>-improved`. The source skill is never modified. The output
folder must not exist yet (or be empty): to run again, pass a new `output_path`.

**Review decisions (generalize only).** Findings the tool is not sure about are left
unchanged and listed in `unresolved`, each with an `id`, file, line and category (never
the value). To act on them, ask the user, item by item, whether to replace it with a
placeholder (`approve`) or keep it (`skip`). Write their answers to a JSON file mapping
each `id` to `"approve"` or `"skip"`, then run generalize again into a new output folder:

```
metaskill(operation="generalize", skill_path="<dir>", decisions_path="<file>",
          output_path="<new folder>")
```

Only IDs from that skill's `unresolved` (or `findings.json`) are accepted; never decide
for the user.

## 6. Report the result

The response contains counts, artifact paths, `unresolved` items and `warnings`. It never
contains the detected values themselves. Tell the user where the output was written, how
many values were found or substituted, and anything left unresolved. Do not open the
outputs to quote the user's personal values back to them.

If `status` is `partial`, the job did not fully finish. Pass on `message` and `warnings`,
and do not say the skill was generalized or personalized. For generalize, `partial`
usually means the output **was** written but some findings are still in it unchanged
(`unresolved`): say where the output is and how many items await the user's decision,
and offer the review step in section 5. Files listed as copied without being checked
(images, a LICENSE, very large files) were not scanned: tell the user to look at them
before sharing the template.
