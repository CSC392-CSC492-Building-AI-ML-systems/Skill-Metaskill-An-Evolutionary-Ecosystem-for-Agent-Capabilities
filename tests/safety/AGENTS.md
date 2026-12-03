# tests/safety

Tests for `metaskill/evaluate/safety/`.

- `fixtures/skills/`: small skills, one per behaviour (`clean`, `destructive`, `confirmed`, and
  others). GUIDE.md part 6 uses `clean` and `destructive`.
- `fixtures/cisco/`: recorded Cisco scanner output, so tests do not need the scanner.
- `hermes_expected.json`, `hub_expected.json`: expected findings on the real skills in
  `tests/fixtures/`. After a deliberate change to the checks, regenerate them with
  `update_hermes_snapshot.py` and review the diff line by line.
