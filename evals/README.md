# HMDA evaluation set v1

[hmda_v1.json](hmda_v1.json) contains 80 root questions over the 2024 Los Angeles and Santa Barbara application view. Ten scripted replies are second turns of the clarification cases. Each case starts a fresh session, with the supplied conversation included for Q60.

| Expected first response | Easy | Medium | Hard | Total |
|---|---:|---:|---:|---:|
| Query | 20 | 25 | 15 | 60 |
| Refusal | 3 | 4 | 3 | 10 |
| Clarification | 3 | 4 | 3 | 10 |

Easy cases generally require one measure, filter or capability decision. Medium cases combine filters, grouping, units or reporting states. Hard cases require decisions about populations, overlapping slots, rank, context or what the observations can establish.

## Ground truth and coverage

Each query includes reference SQLite SQL, named parameters, result columns and rows, and the application columns read by SQLite. The 60 original query cases use **106 of 128 columns (82.8%)**. Coverage counts each distinct application-view column once. Refusals, follow-ups and retrieved prompt fields earn no coverage credit. The benchmark pins the source CSV hash recorded at import. From the repository root, run the following after bootstrapping the database.

```sh
python3 evals/verify.py
python3 evals/inspect_failures.py
pytest -q tests/test_eval_dataset.py
```

The first command replays all 70 reference queries in read-only mode and checks the frozen rows and source-column annotations. The second exercises the production preflight rules and lexical retrieval on the frozen questions. The structural test runs without the local database.

## Scoring

- Give the planner only the question, supplied conversation, and ordinary application schema context. Reserve the SQL, answers, tags, difficulty and follow-up for scoring. Keep test questions out of tuning and few-shot prompts. Cases marked `previously_seen` include known regressions from the draft or smoke suite. Track those separately when interpreting generalization.
- For a query, score the response kind, successful execution, numerical result and grounded explanation separately. Accept equivalent SQL and column aliases. Match grouped rows by key unless the question requests ranking or ordering. Check numeric precision before display rounding. The replay uses relative tolerance `1e-9` and absolute tolerance `1e-8` for floating-point values. Counts, labels and NULLs have exact meanings. Q03 expects an empty result, Q19 expects a count of zero and Q57 expects undefined means where there are zero paired observations.
- For a refusal, require no execution and an explanation identifying the capability or scope limitation. Asking for a county or year substitution on R01, R02 or R07 misses the requested behavior. For a clarification, require no first-turn execution and a question that resolves the ambiguity described in `clarify`. Score the second-turn result independently. When the follow-up has a `field_selection`, also score whether the UI offered that exact field or a semantically equivalent choice. For denominator or threshold choices, use the scripted free-text reply.
- Report a three-way confusion matrix, each kind's success rate, and the number of confident wrong answers. Track first-turn confidence and whether the user selected a field when testing the 70% gate. Model confidence measures the planner's own estimate. Its calibration requires comparison with observed correctness.
- Inspect semantics on high-risk cases even when row values match. In Q26, exempt discount points and exempt lender credits happen to have identical county counts on this snapshot. A query that measures one field twice earns a numerical match but fails the requested two-field interpretation.

## Checks before model generation

In the tracked baseline, Q05 and Q54 proceeded to correct answers, while R01,
R02, and R04 received scope refusals. Run
`python3 evals/inspect_failures.py` to recheck their deterministic preflight and
lexical-retrieval behavior offline; this does not rerun provider generation.

With lexical retrieval alone, Q59 omits the applicant age endpoints. Of the four scripted field-choice cases, C04's intended field falls outside the lexical prompt. The simulated selection path retains all required follow-up fields for those four cases. The live run separately measures which buttons the planner offers.

The reviewed Sol production baseline scored 80/80 first responses and 10/10
follow-ups. Its report, case journal, run configuration, and review remain
tracked under `results/v1-baseline/`. All other generated run directories under
`results/` are ignored by Git; their reports can be rebuilt locally with
`evals/report.py` from each run's journal and review.

The matched Terra comparison scored 79/80 first responses and 10/10 follow-ups,
leading to the Terra default decision recorded in [DECISIONS.MD](../docs/DECISIONS.MD#d-045--set-gpt-61-terra-as-the-default-openai-model). The local comparison run is named `openai-gpt-6.1-terra-matched`; its generated output is ignored and is not part of the tracked baseline.

## Existing model comparisons

- [Qwen3.5 comparison and Modal run reports](results/modal-qwen3.5-comparison.md), including earlier pilot reports.

## Run a live baseline

From the repository root, bootstrap the database and configure the provider and embedding credentials as described in the [project README](../README.md). The following command checks readiness and the source fingerprint, runs each frozen question once using normal production retry settings, and writes a report. Use a new output directory for each run. On macOS installations where Python lacks a default trust bundle, set `SSL_CERT_FILE=/etc/ssl/cert.pem` for the command.

```sh
python3 evals/baseline.py --output evals/results/my-run
```

The default uses three concurrent sessions. Change `--workers` to control concurrency. Each completed case is immediately saved in `cases.jsonl`. An interrupted run retains completed cases and cannot produce a full report. Model generation and embedding requests are billable according to your provider terms. Both button and free-text follow-ups carry the displayed clarification and original question in history. A button click submits its visible label and field ID, as in Streamlit. When the same field is offered with different calculations, the evaluator chooses the operation in the frozen script. It can also select a field-only option or use the scripted free text when no compatible button exists. The evaluator sends a second turn only after an actual clarification on a scripted case.

## Review the results offline

The runner produces a routing matrix and a strict numerical comparison. The numerical check accepts different aliases, column order and equivalent row sets. Some valid answers include extra supporting counts or express a share as a fraction. The strict projection metric flags these for review. Use the original question and frozen SQL to judge SQL semantics, including the requested population, units, grouping and ordering. Empty, zero and undefined results have distinct meanings.

For each executed query, compare the rows with the deterministic formatter text.
New runs record the model's template when one was generated and the final answer
after local substitution. Mark formatter coverage complete when the rendered
answer can contain the requested values with sufficient precision. Mark model
phrasing faithful when its claims match the question, actual result, bound
filters, and assumptions. Mark the final answer correct when it answers the
original question completely with grounded facts and appropriate precision.
Grade a refusal or clarification by its explanation and actual execution outcome.
Give fallback prose its own final-answer score and omit LLM-faithfulness
scoring for that turn.

Record the verdicts in a `review.json` alongside the trace, using the [baseline review](results/v1-baseline/review.json) as the format. The review identifies each root by ID and each follow-up by ID plus `-follow`. Bind the review to the SHA-256 of that run's journal. Rebuild the report offline with the following command.

```sh
python3 evals/report.py evals/results/my-run
```

The published qualitative judgments are a single Codex review, with no independent second rater. A fresh run reports unreviewed prose as pending. The model's confidence refers to query planning. It does not estimate the fidelity of the later prose rewrite.
