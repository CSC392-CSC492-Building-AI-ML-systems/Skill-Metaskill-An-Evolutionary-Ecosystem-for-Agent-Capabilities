# Real-skill trials (MET-17)

Generalize, then personalize, run on the four real Hermes skills that have reviewed ground truth (`tests/fixtures/ground-truth`, Hermes commit `78c7b9fda`). Each run goes through `tools.metaskill`, the handler Hermes calls.

Reproduce: `python tests/real_skill_trials.py` (add `--json` for raw numbers). `tests/test_real_skill_trials.py` pins these results.

## Method

1. Generalize the skill into a temporary directory.
2. Write a config that gives each placeholder the value it replaced.
3. Personalize the template with that config.
4. Compare every file of the personalized skill with the original byte for byte (scanned or not, so a lost image or `LICENSE` would count), and parse the original, generalized and personalized `SKILL.md` with Hermes's own loader (`agent.skill_utils.parse_frontmatter`).
5. Score the findings against the ground truth (see `tests/fixtures/ground-truth/README.md`).

A byte-identical round trip means generalization changed no formatting and no behaviour: the only edits were placeholders, and they map back exactly.

## Results per skill

| Skill | Categories detected | Replaced | Left for review | False replacements | Unexpected reviews | Missed | Round trip | Hermes loads |
|---|---|---|---|---|---|---|---|---|
| `email/himalaya` | repository 1 | 0 | 1 | 0 | 1 | 0 | identical | same |
| `productivity/google-workspace` | email 4, repository 1, environment variable 2 (kept) | 0 | 5 | 0 | 5 | 0 | identical | same |
| `productivity/maps` | email 1 | 1 | 0 | 0 | 0 | 0 of 1 | identical | same |
| `social-media/xurl` | repository 5 | 0 | 5 | 0 | 5 | 0 | identical | same |
| **Total** | | 1 | 11 | 0 | 11 | 0 of 1 | 4 of 4 | 4 of 4 |

Generalize returns `partial` for himalaya, google-workspace and xurl, because findings are left for review; its `message` says the template was written and what awaits a decision. maps returns `ok`.

- **False positives.** No false replacements. The 11 unexpected reviews are public upstream repository URLs (7) and stand-in addresses on `company.com` and `co.com` (4). Since main's detector change for `company.com` (#87), those addresses are left for review instead of being replaced, which removed the two false replacements an earlier run recorded and added one review. A review never changes the skill: it waits for a decision.
- **False negatives.** None: the one expected value (maps) was replaced. These public skills hold almost no user-specific values, so this set cannot give a recall figure (see the ground-truth README).
- **Formatting and behaviour changes.** None. All four round trips are byte-identical, and Hermes reads the same name, description and body from the original, generalized and personalized `SKILL.md`. No placeholder landed in frontmatter.

## Gaps found and fixed

| Gap | Fix |
|---|---|
| The MET-12 pipeline (#34) and main's detection-only pipeline conflicted, and #34 dropped the add-on detectors (metaskill-laya). | Fixed in #34 as merged: the pipeline writes the template and runs registered extra detectors after the regex layer, once, within their time limit. Their findings are always left for review. |
| Every review finding left in the output on purpose was also counted as an unexpected residual, so each run warned about residuals (14 across the four skills). | Fixed in #34 as merged: a residual overlapping a finding left in on purpose is expected; only a new one is reported. |
| Files the inventory could not scan (images, `LICENSE`, files over 1 MiB) were dropped from the template, and a skill whose `SKILL.md` was too large came out empty with status `ok`. | Unscanned supporting files are copied unchanged and listed as `copied_unchecked` with a warning; links and unreadable files are not copied. A skill with a missing or unreadable `SKILL.md` (or no readable supported source files) is refused with status `error` (#108). |
| `partial` gave no message, though four artifacts were written, and the guide said `partial` meant nothing was done. | The result carries a `message` saying the template was written and what is left; the guide says so too. |
| Review decisions could only be given from Python. | `decisions_path` on the tool and `/metaskill generalize <skill> --decisions <file>`; the guide says how to write the file. |
| Literal `{{config.x}}` text in a skill became a required config field, so personalize refused a blank value or replaced documentation text. | It is left as it is and kept out of the schema, with a warning; new placeholder names still avoid it. |
| A file pushed over 1 MiB by its placeholders was copied unchanged by personalize, so its values were never filled. | Such a file, or a template over personalize's 500-file or 25 MiB limit, makes generalize `partial` with a warning. |
| Public mail endpoints in provider setup guides (`imap.gmail.com`, `smtp.mail.me.com`) were flagged as configuration (4 reviews in himalaya). | Known provider IMAP/SMTP hosts are not configuration values (`detect.py`, `_PROVIDER_HOSTS`). |

Unexpected reviews went from 14 to 10 before #87 (11 after #87 moved `company.com` addresses from replace to review), and the false residual warnings went from 14 to 0.

## Token cost

Estimated at about 4 characters per token.

| | himalaya | google-workspace | maps | xurl |
|---|---|---|---|---|
| `SKILL.md`, original → generalized | 1814 → 1814 | 3542 → 3542 | 1665 → 1665 | 4074 → 4074 |
| generalize tool result | 516 | 779 | 369 | 772 |
| personalize tool result | 106 | 106 | 106 | 106 |
| `findings.json` (only if the agent reads it) | 446 | 1835 | 278 | 1450 |

Fixed costs: the `metaskill` tool schema is about 174 tokens on every turn, and the bundled `metaskill:guide` skill is about 1350 tokens when loaded. One generalize-then-personalize run adds about 475–885 tokens of tool results to the context; the generalize result grew because it now lists each finding left for review (by file, line and category) and carries a `message`. In these four skills no placeholder landed in `SKILL.md`, so the skill an agent loads is the same size after generalizing.

## Known limitations

- **Stand-in addresses are left for review.** Documentation addresses on `company.com` and `co.com` are left for review rather than replaced; the user skips them with a decisions file.
- **Public repository URLs are left for review.** An upstream link (`homepage: https://github.com/pimalaya/himalaya`) looks the same as a user's own repository, so both are left for review rather than guessed at.
- **Add-on detection not trialled.** These runs used the regex layer only. metaskill-laya was not installed, so its false positives on these skills are not measured.
- **Not run by a live agent.** The trials call the tool handler and Hermes's skill loader directly. They do not run a Hermes chat session, so how the model reads the result, and the model's own token use, are not measured.
