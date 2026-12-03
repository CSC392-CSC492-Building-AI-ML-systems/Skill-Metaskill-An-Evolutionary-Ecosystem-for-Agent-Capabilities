# docs/evaluate

One doc per `metaskill/evaluate/` module or feature, named after it (`runner.md` for
`runner.py`). The overall design is `../evaluate.md`; each scoring dimension is
`../evaluate-<dimension>.md`.

- Module docstrings cite these docs by file and section; keep section numbers stable.
- `dependencies.md` lists what evaluate needs that the plugin does not install. Update it when a
  new external requirement appears.
- `settings.md` lists every setting with its default and bounds; keep it in step with
  `EvaluationConfig` in `models.py` and with `settings.py`.
