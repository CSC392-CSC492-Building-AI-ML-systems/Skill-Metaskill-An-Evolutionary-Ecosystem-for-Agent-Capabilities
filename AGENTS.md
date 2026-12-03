# AGENTS.md

Instructions for coding agents (and people) working in this repository. Folders have their own
`AGENTS.md` with what is specific to them; read the one in the folder you are changing, and its
parents, before editing.

## What this is

Metaskill is a [Hermes Agent](https://hermes-agent.nousresearch.com/) plugin. Hermes loads this
folder as a Python package and calls `register(ctx)` in `__init__.py`, which registers:

- the `metaskill` tool (schema in `schemas.py`, handler `tools.metaskill`), called by the model;
- the `/metaskill` command (`tools.make_command_handler`), typed by the user;
- the `metaskill:guide` skill (`skills/guide/SKILL.md`), the model's how-to for the tool;
- the "Metaskill judge" auxiliary task, the model used for LLM judging.

The work is in `metaskill/`: `generalize/`, `personalize/`, `evaluate/` (and `merge/`, not built).
User-facing docs: [README.md](README.md). Hand-test walkthrough: [GUIDE.md](GUIDE.md). Design and
behaviour of each part: [docs/](docs/).

## Commands

```bash
python -m pip install pytest     # the only test dependency
python -m pytest                 # whole suite, about 5 minutes; CI runs it on Linux and Windows
python -m pytest tests/test_personalize.py -q   # one file
```

- Tests marked `llm` call a real model and are skipped unless `METASKILL_RUN_LLM=1`.
- Docker and live-Hermes tests skip when those are missing. The Windows + Hermes integration test
  is `METASKILL_HERMES_IT=1 python -m pytest tests/test_hermes_agent.py`
  ([docs/evaluate/hermes_agent.md](docs/evaluate/hermes_agent.md) 5).
- `evaluate` cannot run outside Hermes: it reads YAML frontmatter with Hermes' own loader
  (`hermes_yaml`). Test it through the test suite or inside Hermes.

## Rules that are easy to break

1. **No detected values in anything the model sees.** The tool's response goes into the agent's
   context, so it holds counts, IDs, file and line, never an email, key, path or quote from a
   skill. The same goes for exception text: report `type(exc).__name__`, not the message, which
   may echo file contents. Values and quotes belong only in files on disk (reports,
   `findings.json`).
2. **Handlers return JSON and never raise.** `tools.metaskill` returns a JSON string on every path;
   the command handler returns text on every path.
3. **Relative paths mean the user's session folder**, `ctx.session_cwd()`, not `os.getcwd()`:
   the plugin runs in the Hermes gateway, whose folder is the Hermes install.
4. **Never modify a source skill.** Outputs are staged beside their destination and moved into
   place when complete, so a failure leaves nothing behind. An existing output is never
   overwritten.
5. **Treat skill files as hostile.** Bound file counts, sizes and regex work; never follow
   symlinks or Windows junctions (`metaskill/links.py`); never execute a skill's code outside the
   Docker sandbox.
6. **Older Hermes must still load the plugin.** Guard newer `ctx` APIs with `hasattr` (see
   `register`). An exception in `register` makes Hermes drop the whole plugin.
7. **No new runtime dependencies.** `plugin.yaml` declares none on purpose. Heavy or optional
   packages go in an add-on under `plugins/`, imported lazily, with the plugin working without it.
8. **Windows is supported.** Use `pathlib`, `encoding="utf-8"` on every text read and write, and
   no POSIX-only calls without a Windows path (`winjob.py` is the Windows process-tree handling).
9. **Test data is pinned.** Files under `tests/fixtures/` and
   `metaskill/evaluate/golden/synthetic/` are checked by hash or by exact expected results, and
   checked out byte for byte (`.gitattributes`). Do not edit or add files there unless the change
   is the point, and update the expectations with it.
10. **`schemas.py` is sent to the model every turn.** Keep it short; guidance goes in
    `skills/guide/SKILL.md`.

## Style

- Match the surrounding code. Module docstrings say what the module is for and point to the doc
  section it implements (`docs/evaluate.md 4.3`). Comments say why, not what.
- Docs are plain, specific prose: what happens, what the user sees, what is not done. Keep the
  doc that describes a behaviour in step with the code that changes it (the PR template asks).
- When a user-visible command, message or step changes, update [GUIDE.md](GUIDE.md) and
  [README.md](README.md) too.

## Commits and pull requests

- Branch from `main`; open a pull request. CI must pass.
- Commit and PR titles: `MET-<ticket>: <what changed>` when there is a ticket, otherwise a plain
  imperative summary (`Personalize: refuse values that change a script's code`).
- Fill in `.github/pull_request_template.md`.
