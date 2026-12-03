# examples/skill-comparison

A task file (`tasks.json`) and evaluation config (`eval-config.json`) for ranking two skills that
ship with Hermes. See [README.md](README.md) for how to run it, its cost and what to expect.

- The task file must stay outside every skill it tests: evaluate refuses one inside a skill.
- Checks are deterministic `exit_code` commands run in the sandbox. An LLM checklist cannot see
  files the agent wrote, so do not add one about `actions.md`.
- `GUIDE.md` part 8 uses these files and quotes the session count (16): update it if tasks or
  `runs_per_task` change.
