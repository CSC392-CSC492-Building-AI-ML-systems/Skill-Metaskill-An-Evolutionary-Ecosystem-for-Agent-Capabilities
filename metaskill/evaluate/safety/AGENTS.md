# metaskill/evaluate/safety

The Safety dimension. Docs: [docs/safety/](../../../docs/safety/README.md) and
[docs/evaluate-safety.md](../../../docs/evaluate-safety.md).

| Module | Role |
|---|---|
| `__init__.py` | `score(skill, config)`: runs the backends for the tier and merges them |
| `checks.py` | Built-in deterministic checks for careless skills |
| `cisco.py`, `hermes_bridge.py` | Cisco's scanner, if the metaskill-cisco add-on installed it; its LLM analyzer goes through Hermes |
| `review.py` | LLM review, `deep` tier only |
| `findings.py` | Backend interface, merging and the score |
| `local.py` | Warnings about this machine; never part of the score |

- Checks must stay linear on hostile input (huge lines, deep nesting): there are tests for it.
- Cisco is optional. Import it lazily; without it Safety is `partial`, not an error.
- A new check needs a rule in `docs/safety/checks.md` and a fixture skill in
  `tests/safety/fixtures/skills/`.
