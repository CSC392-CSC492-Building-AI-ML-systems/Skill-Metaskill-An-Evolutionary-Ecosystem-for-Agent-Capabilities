# docs

Design, behaviour and limits of each part. These are the specification: code points to sections
here (`docs/evaluate.md 4.3`), so keep section numbers stable and update the doc in the same change
as the behaviour.

| Doc | Covers |
|---|---|
| `design.md` | Overall design; generalize (section 3) and personalize (section 4) |
| `generalize-report.md`, `generalize/` | What generalize finds and misses; the optional classifier |
| `personalize.md` | Config format, errors and guarantees of personalize |
| `evaluate.md` | Evaluate and rank: dimensions, task runs, ranking, tool surface |
| `evaluate-*.md` | One scoring dimension each (clarity, efficiency, robustness, safety) |
| `evaluate/` | Evaluate's modules: runner, Hermes agent, judge, plans, settings, tool audit and others |
| `evaluation/` | The golden dataset and scoring method |
| `safety/` | The Safety dimension's checks, backends, severity scale and score |
| `real-skill-trials.md` | Generalize and personalize tried on real Hermes skills |

Style: plain, specific prose about what happens and what the user sees. Mark what is not built
or not guaranteed as such. User-facing steps also go in the root `README.md` and `GUIDE.md`.
