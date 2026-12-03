# benchmarks/config_separation

How Config Cleanliness' Separation part (`metaskill/evaluate/config_separation.py`) was measured
on skills with no hand-written evidence. See [README.md](README.md); results are in
[RESULTS.md](RESULTS.md).

- `measure.py` calls a real judge model through Hermes' Python (`tools/hermes_run.py`): it costs
  money and needs a configured Hermes.
- `report.py` only reads a results file; it is safe to run anywhere.
- Update `RESULTS.md` with a new run when the scorer or its prompt changes.
