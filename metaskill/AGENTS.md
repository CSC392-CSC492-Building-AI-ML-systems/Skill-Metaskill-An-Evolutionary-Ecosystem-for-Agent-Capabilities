# metaskill

The plugin's code, one package per operation:

| Package | Entry point (called from `tools.py`) | Design |
|---|---|---|
| `generalize/` | `generalize_skill(skill_path, output_path, *, decisions_path=None)` | `docs/design.md` 3, `docs/generalize-report.md` |
| `personalize/` | `personalize_skill(skill_path, config_path, output_path)` | `docs/design.md` 4, `docs/personalize.md` |
| `evaluate/` | `evaluate_skill(...)`, `rank_skills(...)` | `docs/evaluate.md` |
| `merge/` | none yet | planned |

`links.py` is shared: it tells which paths are symlinks or Windows junctions, which code reading a
skill must never follow.

Entry points return a dict with `status` (`ok`, `partial` or `error`), counts and artifact paths,
and never a detected value (root [AGENTS.md](../AGENTS.md), rule 1). They do not raise for a
refused input: they return `status: "error"`.
