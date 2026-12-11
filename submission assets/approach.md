# Approach and tradeoffs

## Chosen approach

I chose a lightweight pipeline built around SQLite, FastAPI, and hosted models. SQLite keeps the data layer simple and local, while FastAPI separates the Streamlit interface from query processing.

## Query flow

1. A user submits a natural-language question through the Streamlit UI.
2. The UI sends the question to the backend through FastAPI.
3. Deterministic preflight checks confirm the request fits the dataset's scope: 2024 applications in Los Angeles and Santa Barbara counties.
4. Schema retrieval ranks individual columns using embeddings and BM25, then combines the rankings with reciprocal rank fusion.
5. OpenAI GPT-6.1 Terra generates a structured query plan and SQL.
6. SQLGlot validates the query against the schema catalog and read-only policy, rejecting writes, unsupported identifiers, and adversarial query patterns. User-provided filter values are passed as bound parameters.
7. The validated query runs against SQLite through a read-only connection.
8. A result formatter summarizes the verified rows. Terra then receives the question and formatted result to draft a grounded response, which is returned with the result table and SQL.

## Model choice and next steps

I chose GPT-6.1 Terra because it stayed closest to the GPT-6.1 Sol baseline among the alternative models in the completed, reviewed runs. The table compares final first-turn responses and scripted follow-ups; deltas are changes in correct responses relative to the baseline. Exact-table scores count the 60 answerable query cases. I later ran the Hugging Face Qwen3.5 27B checkpoint in BF16 on Modal. It matched 32/60 exact query tables, compared with 44/60 for the earlier FP8 pass. I have not manually reviewed its final answers or follow-ups, so those scores remain pending and I do not use this pass to claim a user-facing accuracy improvement.

| Model | First-turn responses (Δ) | Follow-ups (Δ) | Exact query tables |
|---|---:|---:|---:|
| GPT-6.1 Sol — baseline ([report](../evals/results/v1-baseline/report.md)) | 80/80 (baseline) | 10/10 (baseline) | 54/60 |
| GPT-6.1 Sol — comparison pass | 80/80 (+0) | 10/10 (+0) | 55/60 |
| GPT-6.1 Terra | 79/80 (−1) | 10/10 (+0) | 55/60 |
| GPT-6 Luna | 68/80 (−12) | 9/10 (−1) | 49/60 |
| Qwen3.5 27B FP8 ([report](../evals/results/modal-qwen3.5-27b-fp8/report.md)) | 58/80 (−22) | 7/10 (−3) | 44/60 |
| Qwen3.5 27B BF16, fresh Modal pass ([report](../evals/results/modal-qwen35-text2sql/report.md)) | Pending review | Pending review | 32/60 |
| GPT-5.4 mini | 56/80 (−24) | 4/10 (−6) | 39/60 |
| GPT-5.4 nano | 44/80 (−36) | 3/10 (−7) | 26/60 |
| Qwen3.5 9B ([report](../evals/results/modal-qwen3.5-9b/report.md)) | 32/80 (−48) | 2/10 (−8) | 17/60 |
| Qwen3.5 4B ([report](../evals/results/modal-qwen3.5-4b/report.md)) | 25/80 (−55) | 2/10 (−8) | 13/60 |
| Qwen3.5 2B ([report](../evals/results/modal-qwen3.5-2b/report.md)) | 3/80 (−77) | 0/10 (−10) | 0/60 |

These are single-pass results. The Qwen runs used Modal-hosted checkpoints; cost is omitted because serving conditions differ. The fresh BF16 pass is listed separately: manual review of its final responses and follow-ups is pending, while its automatic exact-table score is available. The reviewed FP8 run remains the comparable Qwen result for final-answer accuracy. I considered fine-tuning an open model on natural-language-to-SQL tasks, but did not have time to complete that work.
