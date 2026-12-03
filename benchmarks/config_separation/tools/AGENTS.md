# benchmarks/config_separation/tools

Helpers that built the labelled sets for `../measure.py`.

| Script | Does |
|---|---|
| `fetch_skills.py` | Samples and downloads public skills via GitHub code search (needs network and a token) |
| `summary.py` | Labelling aid: each skill's description and candidate values |
| `inject.py` | Copies clean skills with invented user-specific values written in, so the answer is known |
| `hermes_run.py` | Runs a script on Hermes' own Python, as the evaluate agent adapter does |

Downloaded skills are untrusted: never execute them, only read them.
