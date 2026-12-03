# examples

Files a user or tester runs by hand. Nothing here is imported by the plugin.

| Path | What |
|---|---|
| `ta-walkthrough/` | Decisions and configs that [GUIDE.md](../GUIDE.md) parts 4 and 5 use |
| `personalize/`, `personalize_demo.py` | Sample configs and a demo of personalize ([docs/personalize.md](../docs/personalize.md)) |
| `skill-comparison/` | A task file and config to rank two Hermes skills with task runs |
| `config.example.json` | A blank personalize config |
| `laya_demo.py` | A demo of the Laya add-on's detector |

- Every value is invented. Never put a real person's data here.
- `tests/test_personalize_demo.py` runs the personalize demo; GUIDE.md quotes the expected output
  of `ta-walkthrough/`. Change them together.
