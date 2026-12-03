# metaskill/evaluate

Scoring and ranking skills. Design: [docs/evaluate.md](../../docs/evaluate.md); one doc per module
in `docs/evaluate/`.

How a call flows: `__init__.py` (`evaluate_skill`, `rank_skills`) loads the config and settings,
runs tasks if given (`runner.py` with `hermes_agent.py` in `sandbox.py`), scores each dimension
through the module named in `SCORERS`, ranks (`rank.py`) and writes the report.

| Kind | Modules |
|---|---|
| Dimensions | `safety/`, `clarity.py`, `config_cleanliness.py` (+ `config_checks.py`, `config_evidence.py`, `config_separation.py`), `quality.py`, `robustness.py`, `efficiency.py` |
| Task runs | `tasks.py` (task files), `runner.py`, `sandbox.py`, `hermes_agent.py`, `hermes_child.py`, `winjob.py`, `host.py`, `backoff.py`, `threads.py`, `cancel.py` |
| Evidence | `trace.py`, `tool_audit.py`, `gvisor_trace.py` |
| Judging | `judge.py` (LLM and deterministic judges) |
| User-facing | `settings.py`, `plans.py`, `first_run.py` (`--preview`, task-file hints), `dependencies.py` |
| Data | `models.py` (dataclasses and `EvaluationConfig`), `rank.py` |
| Test data | `golden/` |

- A dimension module has `score(skill, config, ...)` or, if task-based, `score_runs(skill, config,
  runs)`, and returns a `DimensionScore`. Adding one needs only an entry in `SCORERS`.
- A run the runner could not make (sandbox or setup failure) is an error, never a failure of the
  skill. A skill's own fault is a failed run.
- Model calls go through `ctx.llm` and the registered judge task; nothing here holds API keys.
- Skill content is untrusted, including inside judge prompts: keep prompt-injection handling and
  the size limits (`judge_max_chars`) when you change a prompt.
- `hermes_agent.py`, `hermes_child.py`, `winjob.py` and `sandbox.py` changes need the manual
  Windows + Hermes test in the PR template.
