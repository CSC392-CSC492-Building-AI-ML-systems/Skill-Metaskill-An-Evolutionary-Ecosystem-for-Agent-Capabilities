# examples/ta-walkthrough

Files for [GUIDE.md](../../GUIDE.md) parts 4 and 5, on the sample skill
`tests/fixtures/personalize/deploy-helper/original`.

| File | Used in | Result |
|---|---|---|
| `decisions.json` | 4.2 | Approves the 6 findings generalize leaves for review |
| `config.json` | 5.1 | Valid; 8 substitutions |
| `bad-missing-field.json` | 5.2a | Refused: `repository_url` missing |
| `bad-email.json` | 5.2b | Refused: invalid email |
| `bad-line-break.json` | 5.2c | Refused: line break in a value |
| `bad-shell-code.json` | 5.2d | Refused: shell code in a value used in a script |

Finding IDs in `decisions.json` are derived from file, position and rule. If the detector or the
fixture changes, regenerate it (run generalize on the fixture and approve every `unresolved` ID),
then rerun GUIDE.md parts 4 and 5 and update the counts they quote.
