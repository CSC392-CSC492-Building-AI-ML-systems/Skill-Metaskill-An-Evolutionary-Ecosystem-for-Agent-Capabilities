# plugins/metaskill-laya

An add-on that registers a PII detector for `generalize` using the Laya Experts model, run
locally. See [README.md](README.md). Licensed Apache 2.0 (`LICENSE`, `NOTICE`), unlike the rest of
the repository.

| File | Role |
|---|---|
| `__init__.py` | `register(ctx)`: the `laya` detector entry and, where Hermes supports it, the CLI command |
| `detector.py` | Runs the model over a skill's files; returns findings in metaskill's format |
| `cli.py` | `hermes metaskill-laya status` and `download` |
| `pii_demo.py` | Standalone demo |
| `skills/setup/` | A bundled skill that walks the user through setup |

- The detector receives the spans the regex layer already claimed; do not report them twice.
- It must respect generalize's time limit and fail soft: a warning, never an exception.
- Tests: `tests/laya_addon/`. The ones that run the real model need `METASKILL_RUN_SLOW=1`.
