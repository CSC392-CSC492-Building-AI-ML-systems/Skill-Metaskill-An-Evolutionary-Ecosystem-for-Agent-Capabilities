# tests

pytest tests for everything, plus shared test data. Run `python -m pytest` from the repository
root (`pytest.ini` sets the paths).

| Path | What |
|---|---|
| `test_*.py` | Tests, mostly one file per module |
| `conftest.py` | Shared fixtures; skips `llm`-marked tests unless `METASKILL_RUN_LLM=1` |
| `fixtures/` | Test data: real Hermes and hub skills (with their licenses), ground truth, personalize fixtures. Pinned by hash; not collected as tests |
| `skill_fixtures/` | Small generated skills with known findings; `secrets.py` holds fake credentials |
| `safety/` | Safety dimension tests and their fixture skills |
| `laya_addon/` | Tests for the Laya add-on |
| `hermes_skills.py`, `hub_skills.py`, `ground_truth.py`, `real_skill_trials.py` | Loaders for the shared data in `fixtures/` |
| `sandbox_helpers.py`, `fake_classifier.py`, `prewarm_guard.py` | Test doubles and guards |

- No test may call a real model, the network, or Docker unless it is marked or skips without them.
- A test that starts a `HermesAgent` must close it; `prewarm_guard.py` fails it otherwise.
- Tests must pass on Windows: use `tmp_path`, `pathlib` and explicit encodings.
- Do not edit `fixtures/`: data there is pinned by SHA-256 and checked out byte for byte.
