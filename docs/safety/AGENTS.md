# docs/safety

The Safety dimension of evaluate. Start with [README.md](README.md).

| Doc | Code |
|---|---|
| `checks.md` | `metaskill/evaluate/safety/checks.py`: the built-in checks for careless skills |
| `cisco.md` | `safety/cisco.py`: the optional Cisco scanner backend |
| `review.md` | `safety/review.py`: the LLM review, deep tier only |
| `findings.md`, `score.md` | `safety/findings.py`: merging backends and the score |
| `severity-scale.md` | The CVSS-based severity bands scores rest on |
| `local.md` | `safety/local.py`: warnings about this machine, never scored |

A new check needs a rule here, a fixture skill in `tests/safety/fixtures/skills/`, and tests.
