# metaskill/evaluate/golden

Golden (hand-checked) inputs and the evaluator-side helpers that use them. See
[docs/evaluation/golden_dataset.md](../../../docs/evaluation/golden_dataset.md).

- `synthetic/` is test data: skills, tasks, inputs and expected answers. Treat it as pinned
  (root [AGENTS.md](../../../AGENTS.md), rule 9). Expected answers never go inside a skill folder
  or a task's fixtures, where the agent could read them.
- `ticket_summary.py`, `pilot_runner.py`: the ticket-summary pilot's verifier and runner adapter.
  They never run candidate code or call a model.
- `clarity.py`, `config_evidence.py`: loaders for the Clarity and Config Cleanliness golden sets.
- `hermes_pilot.py`: the opt-in text-only Quality pilot behind `/metaskill quality-pilot`.
