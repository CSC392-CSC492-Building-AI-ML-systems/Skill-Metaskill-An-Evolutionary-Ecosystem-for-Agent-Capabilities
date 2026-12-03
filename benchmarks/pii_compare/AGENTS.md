# benchmarks/pii_compare

Compares PII detectors on a labelled corpus of skill-like files. See [README.md](README.md).

- `cases.py`: the labelled cases. All values are invented; keep it that way.
- `run_detector.py`: runs one detector over the cases and writes its findings as JSON.
- `compare.py`: scores detector outputs against the labels and prints a side-by-side report.

The regex layer needs nothing extra; other detectors (Laya and others) need their own packages,
which are not project dependencies.
