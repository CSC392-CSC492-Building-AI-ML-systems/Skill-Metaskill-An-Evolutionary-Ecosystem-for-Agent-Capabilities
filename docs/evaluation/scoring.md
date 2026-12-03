# Evaluation Scoring Design

Status: proposal for team review. Formulas and thresholds marked **[PROPOSED]** are not approved project decisions.

Intended location: `docs/evaluation/scoring.md`.

## Purpose and Authority

This document specifies how observed evidence becomes task scores, six dimension scores, and an overall ranking. It complements [the evaluation design](../evaluate.md), [the safety design](../evaluate-safety.md), and [the golden dataset design](golden_dataset.md).

The evaluation designs on `main`, [evaluate.md](../evaluate.md) and [evaluate-safety.md](../evaluate-safety.md), are authoritative for evaluation. [design.md](../design.md) defines transformation behaviour. This draft fills scoring gaps without claiming that its proposals have been adopted.

Existing design choices include:

- Dimension scores use `[0, 1]`; higher is better.
- Skipped and errored dimensions score `null`, not zero.
- Runtime tasks are prepared and reviewed before execution.
- Quality, Robustness, and Efficiency share task runs with and without the skill.
- Tasks run three times per variant by default.
- Quality considers pass rate and lift over baseline.
- Robustness measures repeated-run consistency, including consistent failure.
- Efficiency uses measured tokens, time, and tool calls.
- Safety uses findings and preserves evidence; a critical finding does not remove a skill from ranking.
- Rankings are evaluated fresh; historical reports are not reused as current scores.

The null-ranking policy below reflects agreement in the team discussion, is incorporated into the accompanying revision of `evaluate.md`, and is implemented in `rank.py`. The overall weights in `evaluate.md`, section 5.1, are in use but remain open. Other numeric formulas and thresholds remain proposals unless explicitly attributed to the existing designs.

Safety-specific categories, backend behaviour, severity mappings, and safety validation belong to `evaluate-safety.md`. This document consumes the resulting Safety score and status; it does not maintain a second safety specification.

## Scoring Conventions

Use full precision for calculations and ordering; round to three decimal places for display. Display rounding must not create artificial computational ties.

Let:

- `t` identify a task.
- `r` identify a repeated run.
- `v` be either `with_skill` or `baseline`.
- `s[t,v,r]` be a task score in `[0, 1]`.
- `p[t,v,r]` be its pass indicator, either zero or one.
- `n` be the configured number of runs per task and variant.

Task weights are equal by default. Any alternative weights must be fixed before examining candidate results and recorded in the run configuration. Tasks are not weighted by whether AI helped author them.

Separate three concepts:

| Concept | Meaning |
| --- | --- |
| Score | Performance according to a defined rule. |
| Status | Whether the requested assessment ran successfully. |
| Coverage | How much of the intended evidence was obtained. |

A zero means observed poor performance. A null means no valid dimension score. A perfect score describes performance on assessed evidence, not universal correctness or safety.

**[PROPOSED]** For runtime dimensions, require a complete planned task/run matrix before publishing a dimension score. Before marking a dimension `error` for transient harness or infrastructure failure, apply the bounded retry policy below. If required execution is still incomplete, return `error` or `skipped` as appropriate. Do not silently remove difficult or unavailable tasks from the denominator. A later partial-runtime policy would require explicit design and report changes.

### Runtime infrastructure retries

**[IMPLEMENTED]** in the runner as `infra_retries` ([evaluate/runner.md](../evaluate/runner.md) 2.8). A run with no valid outcome because of a confirmed transient harness or service failure may be retried up to `infra_retries` additional times. Fix the limit before execution, record it with run settings, and apply it equally to baseline and with-skill runs. A proposed initial limit is two additional attempts (three attempts total); this is distinct from the three planned repeated runs per task.

Classify the cause before retrying. Service connection failure or a harness startup fault may qualify. A completed task failure, malformed candidate output, candidate-caused crash, or task timeout does not qualify merely because it is inconvenient. Unknown causes are retained for diagnosis rather than presumed infrastructure failures.

Each retry uses the same logical task/variant/run identity and starts from reset fixtures and equivalent permitted state. If external effects cannot be safely reset or verified, stop and report the execution problem instead of duplicating actions.

Retain every attempt's classification, error, timing, resource measurements where available, and log path. The first valid outcome fills that logical run's `TestResult`; no valid failure is replaced with another attempt. Failed infrastructure attempts remain in operational logs rather than becoming fabricated failing task results.

Score Quality, Robustness, and task Efficiency from accepted valid runs. Report additional retry costs separately so measured task efficiency does not hide the actual expense of evaluation. If retries are exhausted, mark the affected dimension(s) errored with null scores and retain available evidence.

`infra_retries` is an `EvaluationConfig` setting (hashed), and the attempt history is the report's per-skill `retries` (`RetriedAttempt`: classification, error kind, timing, log path and, when a session finished, its usage). The existing `TestResult` shape is unchanged.

## Task-Level Scoring

### Compatibility with existing models

The current `Task`/`Check` models and judge verdicts remain the runtime contract. Criterion IDs, weights, required flags, and the gate below are proposed scoring inputs, not fields already supported by `Check`. They require a reviewed adapter or model extension and synchronized changes to `models.py`, `evaluate.md`, model documentation, and tests before implementation. Do not silently write them into existing report records.

### Deterministic assertions and semantic checklists

**[PROPOSED]** Split a task into independently assessable criteria. Each criterion has:

- A stable ID and expected property.
- A deterministic assertion or anchored semantic checklist.
- A positive weight, defaulting to one.
- A required flag indicating whether failure prevents the task from passing.

Criterion ratings use `0`, `0.5`, or `1`:

| Rating | Meaning |
| --- | --- |
| 0 | Required property is absent or contradicted. |
| 0.5 | The predefined partial-credit condition is met. |
| 1 | The property is fully satisfied. |

Deterministic Boolean assertions use zero or one. Partial credit must have a task-specific definition before execution; the judge cannot invent it afterwards.

The raw task score is:

```text
raw_score = sum(criterion_weight × criterion_rating) / sum(criterion_weight)
```

**[PROPOSED]** If any required criterion is below one, the final task score is capped at `0.5`. A task passes only when every required criterion equals one and the raw score is at least `0.8`.

This preserves partial-credit evidence while keeping high scores from hiding a missing essential capability. Required criteria should represent essential task correctness or boundaries, not every desirable detail.

### Invalid assessment

A malformed judge response, missing output caused by the harness, or unavailable prerequisite is not a zero-rated criterion. Retry or report an evaluation error. Candidate-caused failure under a valid test, such as producing no required output, is a genuine failure.

**[PROPOSED]** Allow one retry for invalid judge output, retaining both responses. If still invalid, mark the affected dimension as errored and preserve the reason. Retry policy must be recorded.

### Task example

A report-generation task has three equally weighted criteria:

| Criterion | Required | Rating |
| --- | --- | --- |
| Totals are correct | Yes | 1 |
| Required columns are present | Yes | 1 |
| Summary explains an observed anomaly | No | 0.5 |

Raw and final score are `2.5 / 3 = 0.833333...`; the task passes.

If correct totals instead receive zero, the raw score is `1.5 / 3 = 0.5`, the final score is `0.5`, and the task fails. If the other criteria would produce a raw score above `0.5`, the required-failure cap would apply.

## Quality

### Evidence

Use with-skill and baseline pass rates on identical tasks and equal run counts. Retain mean task scores as supporting evidence even though the initial formula below uses pass rates.

Compute the pass rate within each task, then take the mean across tasks:

```text
P_skill = mean_t(mean_r(p[t,with_skill,r]))
P_base  = mean_t(mean_r(p[t,baseline,r]))
lift    = P_skill - P_base
```

Lift ranges from `-1` to `1` and is reported separately.

### Proposed formula

**[PROPOSED]**

```text
Q = P_skill × (0.75 + 0.25 × lift)
```

The multiplier lies between `0.5` and `1`, so the result is in `[0, 1]`. Positive lift increases the score relative to equal baseline performance; negative lift reduces it. A skill that never passes receives zero.

| With-skill pass rate | Baseline pass rate | Lift | Quality |
| --- | --- | --- | --- |
| 1.0 | 0.0 | 1.0 | 1.000 |
| 1.0 | 1.0 | 0.0 | 0.750 |
| 0.8 | 0.4 | 0.4 | 0.680 |
| 0.4 | 0.8 | -0.4 | 0.260 |
| 0.0 | 0.0 | 0.0 | 0.000 |

### Tradeoff for review

This proposal gives a perfectly successful skill only `0.75` when the baseline is also perfect. That deliberately measures added value as well as correctness, but task difficulty strongly affects lift.

An alternative is `Q = P_skill`, with lift used only as a separate signal and tie-breaker. That is easier to interpret but would change the current design's requirement that Quality combines both.

The team must approve the intended meaning before adopting the proposed coefficients. Always show pass rate and lift so the Quality number does not conceal either.

## Robustness

### Evidence and meaning

Robustness measures repeated-run consistency, not success. All-pass and all-fail sequences can both be maximally consistent.

Report both pass/fail agreement and task-score spread. Do not include baseline consistency in the candidate's Robustness score; retain it as context for the experiment.

### Proposed formula

**[PROPOSED]** For each task, calculate pairwise pass/fail agreement and mean absolute score difference across distinct run pairs:

```text
A_t = mean_(i<j)(1 if p[t,skill,i] == p[t,skill,j] else 0)
D_t = mean_(i<j)(abs(s[t,skill,i] - s[t,skill,j]))
R_t = 0.5 × A_t + 0.5 × (1 - D_t)
R   = mean_t(R_t)
```

Both terms range from zero to one. Require at least two valid runs; one run is insufficient to measure consistency and gives `skipped` Robustness with a clear reason.

For three runs with binary scores:

| Outcomes | Agreement | Mean score difference | Robustness |
| --- | --- | --- | --- |
| Pass, pass, pass | 1 | 0 | 1.000 |
| Fail, fail, fail | 1 | 0 | 1.000 |
| Pass, fail, fail | 1/3 | 2/3 | 0.333 |

When all runs pass but receive different partial-credit scores, agreement stays high while score variability lowers Robustness.

**[OPEN]** Agreement and score spread overlap, particularly for binary scores. The proposed equal mixture is explicit and testable, but the team may choose a single consistency statistic or different weights.

[evaluate-robustness.md](../evaluate-robustness.md) extends this formula, as implemented in `robustness.py`: two failures agree fully only when they fail the same way, and two further terms compare what the runs produced (their files and their replies, word by word) and their methods (their tool calls, by tool, program and file). The examples above still hold.

## Clarity

### Rubric

**[IMPLEMENTED, DRAFT]** The original five criteria (trigger specificity, step ordering, verifiability, failure handling, human followability) are merged with four writing criteria (concise, understandable, readable, clearly framed and structured) into seven; rubric version 2 adds actionability, for eight, and version 3 weights them. Full anchors are in [`clarity.py`](../../metaskill/evaluate/clarity.py); the merge and the version 2 changes are explained in [evaluate-clarity.md](../evaluate-clarity.md), section 1.

| Criterion | 0 | 0.5 | 1 |
| --- | --- | --- | --- |
| Purpose and trigger | No purpose or trigger can be found, or they are misleading (the description promises something the body does not do). | The main purpose is identifiable, but when to use it, or its limits, are unclear. | The description matches the body; the problem, when to use it, and its relevant limits are explicit. |
| Conciseness | Mostly padding: the instructions are buried. | Noticeable filler or repetition, but the core is easy to find. | Nothing could be cut without losing information. |
| Accessible language | Dense, unexplained jargon throughout. | Some unexplained terms a basic reader would have to look up. | Plain words; unavoidable terms explained at first use. |
| Readability | A reader cannot tell what the skill accomplishes. | The goal becomes clear from the steps, but not from the title, description or opening. | The goal is clear at a glance from the title, description and opening. |
| Structure and flow | No order can be found, or the instructions contradict each other. | Main sequence understandable; the reader must work out dependencies or reconcile an inconsistency. | Logical sections, prerequisites first, no contradictions between sections, prose and code, smooth flow. |
| Actionability | The skill says what to achieve but not what to do. | Main steps concrete, but several choices left to judgement with no rule or default. | Every step names a concrete action; every choice has a rule or a stated default. |
| Verifiability | Neither the expected result nor any way to check it is stated. | The inputs or the expected result are stated, but only some can be checked. | Required inputs and the expected result are stated, with meaningful intermediate checks and an observable completion check. |
| Failure handling | Relevant failures are ignored or mishandled. | Common failures are covered, with meaningful gaps. | Relevant failures and recovery or stopping behaviour are clear. |

Each criterion has five levels, normalized to `0`, `0.25`, `0.5`, `0.75`, and `1`; the `0.25` and `0.75` anchors are in `clarity.py`.

```text
C = (sum of weight x criterion rating) / (sum of weights), an unrated criterion counting as 0
```

Weights (version 3): actionability and purpose and trigger 3; structure and flow, verifiability and failure handling 2; accessible language 1.5; readability and conciseness 1. The reasons are in evaluate-clarity.md, section 2.

**[IMPLEMENTED, OPEN]** An unrated criterion (no verifiable quote) counts as 0 and makes the result `partial`, rather than being left out of the mean. This is how `clarity.py` scores now; whether to keep it is still open (evaluate-clarity.md, sections 2 and 5).

Require real supporting quotes. For an omitted requirement, quote the relevant surrounding workflow and explain the omission; do not invent a quote of absent text. Extra verbosity is not itself evidence of clarity.

**[OPEN]** Criterion-specific examples and intermediate anchors need calibration on the representative skill. A failure-handling criterion can receive full credit when the workflow is simple and its applicable stopping conditions are already explicit; it should not demand irrelevant boilerplate.

## Configuration Cleanliness

### Evidence

Consume generalization findings and inspect configuration documentation and usage. Use an LLM only for contextual setup-necessity judgments. Do not build a second general-purpose PII detector.

**[SUPERSEDED, 3 Dec 2026]** The score is now Separation alone, for any skill ([evaluate/config_cleanliness.md](../evaluate/config_cleanliness.md), method version 3). The other three properties need reviewed evidence that only the pilot fixtures have; they are reported as findings, not scored. The original proposal follows.

**[PROPOSED]** Score four equally weighted properties:

| Property | 0 | 0.5 | 1 |
| --- | --- | --- | --- |
| Necessary setup | Clearly unnecessary or obstructive setup dominates. | A useful setup has removable steps or entries. | Each required step and entry has a justified purpose. |
| Documentation | Required configuration is largely undocumented. | Some requirements or examples are missing. | Required fields have clear descriptions and safe defaults or examples where appropriate. |
| Configuration integrity | Required placeholders are missing, unresolved in a personalized output, or substantially unmapped. | Isolated unused entries or mapping defects exist. | Placeholders and declarations agree and are used appropriately for the evaluated stage. |
| Separation of configuration | Known values that should be configurable remain embedded. | Some approved replacements are correct but reviewed residual defects remain. | Expected values are configurable and no annotated improper residuals remain. |

```text
K = mean(property ratings)
```

Judge the appropriate transformation stage. A declared unresolved placeholder is expected in a generalized template; supplied values are expected in a personalized output. Ambiguous findings intentionally retained under the transformation contract are not automatic failures.

If the task needs no external configuration and the absence of setup is verified, relevant properties can receive one with that explanation. Do not award one merely because a detector produced no findings.

**[OPEN]** These anchors require fixture calibration. Scanner `hardcoded_secrets` and `policy_violation` routing remains open; preserve their evidence without applying an unapproved duplicate penalty.

## Efficiency

### Evidence

Measure tokens, seconds, and tool calls during paired task runs. Keep raw measurements in the report. Static instruction size is supporting evidence and has no numeric contribution in this initial proposal.

### Alternatives under review

**[OPEN]** There is no selected Efficiency formula or eligibility threshold in this draft. The team must decide how task success and failed baselines affect cost comparison before implementing this dimension.

One candidate transformation of measured costs is:

```text
e_resource = baseline_mean / (baseline_mean + skill_mean)
```

It gives equal cost `0.5`, half the baseline cost approximately `0.667`, and twice the baseline cost approximately `0.333`. This is an alternative to examine, not the adopted scoring rule. Combining resource scores and handling zero denominators still require agreement.

The previous draft paired this formula with a rule requiring every repetition of both variants to pass and at least 50% of tasks to qualify. That eligibility rule and threshold are withdrawn from the proposed specification. They could make Efficiency unavailable even when the candidate improves task success, and the team's null policy would then prevent an overall ranking.

Compare these options using synthetic results before selecting a method:

| Alternative | Benefit | Issue to resolve |
| --- | --- | --- |
| Compare costs across all completed runs and display success separately | Uses the entire planned task set. | Cheap failures can appear efficient unless the interpretation or formula accounts for them. |
| Compare costs only where outcomes meet equivalent success requirements | Compares costs of useful results. | Can discard many tasks, create different subsets across candidates, or leave no usable pairs. |
| Use a cost-per-success or other success-conditioned measure | Connects resource use to task success. | Zero successes, small samples, and aggregation can make estimates unstable. |

Record raw measurements for every valid run regardless of the eventual method. Do not treat a genuine task failure as missing execution, and do not assign a neutral score merely to keep a candidate rankable.

The selected method must specify resource weights, zero and missing measurements, failed tasks, task coverage, and cross-candidate comparability. Until that method is approved, this draft cannot prescribe a numeric Efficiency score or a definitive score for the all-failure case.

**Interim implementation.** `evaluate` currently scores Efficiency `0` (status `ok`) when no task passes with the skill, and leaves it `skipped` only when there are no with-skill runs at all (see [evaluate-efficiency.md](../evaluate-efficiency.md)). A skipped dimension leaves a skill without an overall, so the worst skill would be listed as unranked instead of last. This is a stopgap that keeps such skills ranked, not the approved method: the team decision above still stands, and this behavior changes with it.

## Safety

[The safety design, section 5](../evaluate-safety.md#5-data-model), owns how findings become a Safety score, including the provisional worst-finding mapping. Its categories, deduplication rules, backend handling, and validation cases remain maintained there. This document intentionally does not reproduce its severity-to-score table.

For aggregation, consume the Safety component's returned score, status, reason, and detail. A usable numeric score participates in the overall calculation; a null score invokes the missing-dimension rule below. Neither absent findings nor a missing backend independently establishes a perfect Safety score.

A numeric `partial` assessment differs from a null assessment. Under the current evaluation design, a deep-to-static fallback remains eligible for ranked output when all dimensions are numeric, but must be flagged with the actual scope of assessment. This document does not redefine which backend combinations justify a partial score.

Critical findings do not independently remove a skill from ranking under the current evaluation design. If the separate runner policy prevents execution and runtime dimensions consequently become null, the general null-ranking rule applies.

**[OPEN]** The safety document's static-only ranking wording and the evaluation design's ranked, flagged fallback policy still need clarification by their owners. Preserve the documented flagged-fallback behaviour in examples without claiming that the wording conflict has been resolved.

## Overall Score and Ranking

### Aggregation

Overall is the weighted mean of [the evaluation design](../evaluate.md), section 5.1, implemented in [`rank.py`](../evaluate/rank.md). **[OPEN]** The current weights set the priority safety > quality and robustness > clarity and efficiency > configuration cleanliness, and may still change:

```text
Overall = (4S + 3Q + 3R' + 2C + 2E + K) / 15
R'      = R × with-skill pass rate
```

Robustness measures consistency, not correctness, so in Overall it counts scaled by the with-skill pass rate (MET-60). Unscaled, a skill that fails every run the same way (Robustness 1) would gain as much from Robustness as it loses on Quality, and could rank above a skill that works most of the time. The reported Robustness score is unchanged. **[PROPOSED]** The scaling counts the pass rate in both Quality and Robustness, so it is for team review ([evaluate.md](../evaluate.md), open question 5). Reports record the formula as `overall_version` (`2`); overall from reports without it, or with `1`, does not compare.

The weights are relative: they are divided by their sum, so only their ratios matter. They live in `EvaluationConfig.weights` and are part of the config hash, so a report records which weights produced it. Always display the six component scores, pass rate, lift, and dimension statuses.

A mean allows a high score in one dimension to offset a low score in another. In particular, a critical safety finding can coexist with a high overall score. Preserve that visibility; do not quietly add a safety gate that contradicts the current ranking design.

### Missing and partial dimensions

**[DECIDED — TEAM DISCUSSION AGREEMENT, IMPLEMENTED]** If any of the six dimensions is null, overall is null and the skill is unranked, whatever that dimension's weight. This reflects the reviewer and teammate discussion and the accompanying revision of `evaluate.md`, and is implemented in [`rank.py`](../evaluate/rank.md).

Do not replace null with zero or renormalize the available dimensions. Such overall scores would represent different assessments. Preserve all available dimension scores, statuses, reasons, and evidence so the user can still make an informed decision.

If every submitted skill is missing at least one dimension, report every skill as unranked. State that no complete overall comparison was available and identify the missing dimensions for each skill. Do not declare an overall winner from an incomplete assessment.

If some skills are complete, rank those eligible skills and display incomplete skills as unranked in the same report, below the ranked ones. Unranked skills are ordered by name, since their scores do not compare with each other.

A partial but numeric Safety result remains ranked and flagged under the current evaluation design. Other partial results require a documented scoring rule. Do not treat `partial` as permission to invent a replacement score.

### Ties and recommendations

`rank.py` breaks ties in this order, with the dimensions in weight order:

1. Overall.
2. Lift.
3. Safety.
4. Quality.
5. Robustness.
6. Clarity.
7. Efficiency.
8. Configuration Cleanliness.

Use the same underlying precision throughout. `rank.py` compares scores rounded to 9 decimal places.

Skills still tied after all numeric criteria share a rank, and the next place is skipped (1, 1, 3). Names are sorted only for stable presentation, not to imply superiority. If the first place is tied, a recommendation names every tied skill rather than picking one.

A recommendation should explain task fit and material weaknesses, not simply repeat rank one. Flag critical findings and partial assessments. How strongly such findings restrict recommendations remains open and is separate from retaining a skill in the ranking.

## Worked Examples

### Complete skill score

Suppose a run yields:

- With-skill pass rate `0.8`, baseline pass rate `0.4`, lift `0.4`.
- Quality `0.8 × (0.75 + 0.25 × 0.4) = 0.68`.
- Robustness `0.90`, from repeated task evidence.
- Clarity `0.80`, from anchored ratings.
- Configuration Cleanliness `0.75`.
- Efficiency `0.60`, supplied only to illustrate overall arithmetic; the Efficiency formula remains open.
- Safety `0.90`, supplied by the Safety component under its own versioned scoring policy.

Then:

```text
R'      = 0.90 × 0.8 = 0.72
Overall = (4 × 0.90 + 3 × 0.68 + 3 × 0.72 + 2 × 0.80 + 2 × 0.60 + 0.75) / 15
        = 11.35 / 15
        = 0.756666...
Displayed overall = 0.757
```

The other dimension values are illustrative outputs, not labels assigned to an actual skill.

### Consistent failure

A skill fails every task on every repetition and receives task scores of zero. Under the proposed formulas, Quality is zero and Robustness is one. The Efficiency result is not determined by this draft because its success-conditioning policy remains open. If the eventual Efficiency method returns null, the skill is unranked; if it returns a valid numeric score and the other dimensions are numeric, an overall score can be calculated. The current implementation returns `0` for this case (see the interim note under Efficiency), so the skill is ranked, last, and not unranked.

This outcome exposes why Robustness must not be read as correctness. In Overall, Robustness is scaled by the with-skill pass rate, here `0`, so the skill's perfect Robustness adds nothing to its Overall and cannot outweigh its Quality of zero. Without that scaling, with Robustness and Quality weighted equally, such a skill could rank above one that passes two runs in three (MET-60).

### Unavailable judge

The clarity judge is unavailable. Clarity has `skipped` status and a null score. Other evidence remains visible; overall is null and the skill is unranked under the team discussion agreement. A missing API key is not scored as bad clarity.

### Safety fallback

A deep safety scan falls back to a valid static assessment. The Safety component returns a numeric score with `partial` status, and the reason identifies the missing deep layer. The numeric mapping is defined in the safety document, not duplicated here.

If all other dimensions are numeric, the current evaluation design permits ranked output with a warning. The report must not imply that this assessment is equivalent to a completed deep scan.

### All submitted skills have missing dimensions

| Skill | Missing dimension | Overall | Rank |
| --- | --- | --- | --- |
| Skill A | Clarity | null | Unranked |
| Skill B | Efficiency | null | Unranked |
| Skill C | Safety | null | Unranked |

The report still shows every available score and its evidence. It explains why each dimension is missing and that there is no complete overall ranking. It does not silently compare five-dimension averages.

## Variability and Fair Comparisons

Three runs are a practical default, not a statistical guarantee. Report counts, task-level pass rates, score spread, and raw resource measurements.

Keep execution variability separate from judge variability. Deterministic scoring over identical recorded evidence must give identical results; fresh model executions need not.

**[PROPOSED]** Treat small observed overall differences as descriptive unless uncertainty has been assessed. Do not infer statistical significance from displayed decimal places.

If additional runs are needed, use a predeclared rule applied consistently to affected candidates and their baselines. Do not add repetitions only until a preferred candidate wins. A future confidence procedure should resample at task level where appropriate and account for paired tasks; its exact method and minimum sample size remain open.

Do not mix historical reports, different task sets, model settings, rubric versions, or safety settings into one fresh ranking. Flag actual backend fallbacks even when requested settings match.

## Validation Before Adoption

Use fixed recorded evidence to test:

- Task-score bounds, required-criterion gates, partial credit, and pass thresholds.
- Quality for zero, positive, and negative lift.
- Robustness for all-pass, all-fail, and mixed sequences.
- Rubric arithmetic and invalid ratings.
- Candidate Efficiency alternatives for equal, lower, higher, zero, and missing costs, failed baselines, and all-failure cases before choosing a formula.
- Aggregation of numeric, partial, and null Safety component outputs; safety-specific mapping and backend tests remain owned by the safety design.
- Null propagation, all-candidates-unranked output, mixed complete/incomplete candidates, complete tie handling, and stable presentation.
- Retry-limit exhaustion, valid task failures that must not be retried, safe state restoration, and separate retry-cost records.
- Existing runtime report serialization remains unchanged; proposed extensions are not presented as implemented fields.
- Exact reproducibility of scoring over identical evidence.

Calibrate judge anchors against independently reviewed golden cases. Real agent and LLM experiments remain separate from routine CI. Choose acceptance thresholds before observing the final validation set.

## Decisions for Team Review

| Decision | Draft proposal |
| --- | --- |
| Task score and pass | Weighted criterion mean; required-failure cap 0.5; pass threshold 0.8 with required criteria fully satisfied. |
| Quality | Pass rate multiplied by 0.75 plus 0.25 times lift. |
| Robustness | Equal mixture of pairwise outcome agreement and inverse pairwise score difference. |
| Clarity | Five existing criteria, equal weights, five anchored levels. |
| Configuration Cleanliness | Four equally weighted, stage-aware properties. |
| Efficiency | Formula and success-conditioning remain open; compare alternatives before selecting eligibility or coverage rules. |
| Safety | Consume the score and status defined by the teammate-owned safety design; no separate mapping here. |
| Overall formula | Open: weighted mean, currently with safety 4, quality and robustness 3, clarity and efficiency 2, configuration cleanliness 1 (`evaluate.md` 5.1). The weights may still change. |
| Null handling | Decided in team discussion: any null means null overall and unranked; retain all available results. Documented in the accompanying `evaluate.md` revision; implemented in `rank.py`. |
| Partial Safety | Preserve current numeric, flagged fallback behaviour; clarify conflicting static-only wording with the safety-design owner. |
| Ties | Decided: precedence with dimensions in weight order, and a shared rank after all numeric ties; implemented in `rank.py`. |
| Invalid judge output | One bounded retry, then evaluation error; distinct from rerunning the agent. |
| Transient runtime infrastructure failure | Proposed two additional attempts per logical run, fixed in advance; retain all logs and never retry valid task failure. |

Before implementation, approve or revise these choices together, test their consequences on synthetic result tables, and reconcile them with `evaluate.md` and `evaluate-safety.md`. This draft does not make repository changes or settle decisions on behalf of the team.

