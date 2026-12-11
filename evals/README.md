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

## Weaknesses reproduced before model generation

On the current local build, preflight misroutes five cases. Q05 asks “May I see how many applications requested preapproval?” and the month rule catches “May.” Q54 asks about costs above $2023 and the year rule catches “2023.” Both have verifiable answers. R01, R02 and R04 correctly identify a coverage limit but return a clarification where the benchmark requires a refusal.

With the lexical fallback and its default prompt budget, seven of the 60 positive questions lose at least one reference field before generation. For example, Q47 loses the fifth primary applicant ethnicity slot even though the question explicitly asks about all five. Three of the four scripted field selections also fall outside the three suggested buttons (C01, C02, C04). An absent button measures how easily a user can resolve a particular interpretation. The initial ambiguous wording can have several reasonable choices.

The button follow-up exposes a second failure mode in C04. Even when the user selects the intended origination-charges field, the rebuilt prompt schema omits `action_taken_label`, which the original “originated loans” filter needs. Score whether the follow-up retains that filter as well as whether it uses the selected measure.

These checks isolate deterministic behavior. End-to-end baseline scoring with the configured model and hybrid retrieval is the remaining Phase 7 milestone. Record model/configuration, retrieval mode and corpus version with each run.
