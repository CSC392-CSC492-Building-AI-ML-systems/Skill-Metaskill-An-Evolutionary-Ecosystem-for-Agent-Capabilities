# metaskill/generalize

Copies a skill with personal and configuration values replaced by `{{config.<key>}}`
placeholders. Design: `docs/design.md` section 3; accuracy and limits:
`docs/generalize-report.md`.

Pipeline (`pipeline.generalize_skill`): `inventory.py` (bounded file discovery) → `detect.py`
(regex layer) → `extras.py` (add-on detectors such as Laya) → optional `classify.py` (LLM
suggestions for review findings) → `config.py` (placeholder names, schema) → `transform.py`
(span-exact replacement) → write and rescan.

- Findings have an `action`: `replace` (done automatically) or `review` (left unchanged unless a
  decisions file approves its ID). Do not turn a `review` rule into `replace` without updating
  the ground truth in `tests/fixtures/ground-truth/` and the report's accuracy figures.
- Finding IDs are derived from file, position and rule, never the value, so decisions files stay
  valid across runs. Changing the ID scheme breaks users' saved decisions.
- The output's `config.schema.json` is what `personalize` reads. Change both sides together; the
  round-trip tests (`tests/test_round_trip.py`) cover it.
