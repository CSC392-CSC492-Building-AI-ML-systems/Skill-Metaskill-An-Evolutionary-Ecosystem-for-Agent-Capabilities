# metaskill/personalize

Fills a generalized skill's placeholders from a user's JSON config. Design: `docs/design.md`
section 4; behaviour and every error: [docs/personalize.md](../../docs/personalize.md).

| Module | Role |
|---|---|
| `__init__.py` | `personalize_skill`: read the template, validate, substitute, write |
| `config.py` | Load the schema and validate the config against it |
| `transform.py` | Literal `{{config.<key>}}` substitution |
| `validate.py` | Where output may be written; which values would run as shell code |

- A refused run writes nothing and reports every problem at once.
- Substitution is literal; values are never evaluated. Values that would change a file's
  structure (line breaks, control characters) or run as code in a shell script are refused.
- Files holding a `sensitive` value are made owner-only outside Windows.
- No config value appears in the result or `personalize-report.json`.
