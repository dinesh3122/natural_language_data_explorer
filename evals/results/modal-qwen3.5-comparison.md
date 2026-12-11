# Qwen3.5 on the HMDA benchmark

Modal hosted the Qwen planner and answer writer. The benchmark ran the local application query service, validated SQL, executed it against the local 2024 HMDA database and scored the outputs. Cohere supplied schema retrieval embeddings. The FastAPI and Streamlit servers were outside the benchmark.

The local harness evaluated the same 80 root questions against each checkpoint using three workers, a 1,024-token completion limit and identical application code and data. Three scope refusals were handled by local rules before model inference. The harness sent each of the ten scripted follow-ups when the first turn produced a clarification. A missed clarification earns zero follow-up credit. Each checkpoint contributed one scored pass. A single reviewer checked final answers against the frozen question, reference SQL and result, the formatter evidence and the delivered text.

| Checkpoint and report | Correct first answers | Correct scripted follow-ups | Exact query tables | Median turn latency |
|---|---:|---:|---:|---:|
| [27B FP8](modal-qwen3.5-27b-fp8/report.md) | 58/80 | 7/10 | 44/60 | 7.9 s |
| [27B BF16, fresh pass; answer review pending](modal-qwen35-text2sql/report.md) | Pending review | Pending review | 32/60 | 4.3 s |
| [9B](modal-qwen3.5-9b/report.md) | 32/80 | 2/10 | 17/60 | 3.7 s |
| [4B](modal-qwen3.5-4b/report.md) | 25/80 | 2/10 | 13/60 | 3.1 s |
| [2B](modal-qwen3.5-2b/report.md) | 3/80 | 0/10 | 0/60 | 4.8 s |

The first two score columns measure what the user received, including the application's deterministic fallback answers. The exact-table check also requires matching the reference projection. A correct query that returns extra supporting counts can pass review and miss the exact-table check. Median latency includes refusals and errors, so a faster failure affects the median.

The fresh BF16 pass used the same 80-case dataset and local application, with the checkpoint served by vLLM on two H100 GPUs. Its report records 46/80 correct routes, 32/60 exact query tables, and 4.3 s median turn latency. Manual review of final answers and follow-ups is still pending; the automated route and table metrics should not be read as human-reviewed answer accuracy.

## Where answers failed

| Checkpoint | Correct query answers | Correct refusals | Correct clarifications | Unexpected SQL executions on refusal or clarification | Invalid plan errors on roots | SQL guardrail errors on roots | Formatter fallbacks / delivered query turns |
|---|---:|---:|---:|---:|---:|---:|---:|
| [27B FP8](modal-qwen3.5-27b-fp8/report.md) | 45/60 | 8/10 | 5/10 | 0/20 | 8 | 8 | 43/53 |
| [9B](modal-qwen3.5-9b/report.md) | 18/60 | 7/10 | 7/10 | 0/20 | 22 | 17 | 15/20 |
| [4B](modal-qwen3.5-4b/report.md) | 13/60 | 8/10 | 4/10 | 0/20 | 34 | 9 | 13/21 |
| [2B](modal-qwen3.5-2b/report.md) | 0/60 | 3/10 | 0/10 | 0/20 | 58 | 10 | 1/1 |

The 2B pass earned credit only on the three local scope refusals. The 27B pass returned a deterministic formatter answer on 43 of its 53 delivered query turns.

On Q29, 27B grouped conforming and nonconforming applications by both loan type and lien position. The requested totals were by loan type alone. On Q46, 4B divided denials by originations instead of including both originations and denials in the denominator. It reported 40.12% for Los Angeles County. The reference was 28.63%.

## Serving conditions

Modal used authenticated dedicated endpoints, with at most one container per endpoint and a 45-second idle scale-down. Startup is the median container startup time reported by Modal for each scored endpoint. Application turn latency begins after readiness. Actual charges were not measured.

| Checkpoint | Containers | Startup time |
|---|---:|---:|
| [27B FP8](modal-qwen3.5-27b-fp8/report.md) | 1 | 227 s |
| [9B](modal-qwen3.5-9b/report.md) | 1 | 161 s |
| [4B](modal-qwen3.5-4b/report.md) | 1 | 148 s |
| [2B](modal-qwen3.5-2b/report.md) | 1 | 175 s |

The 27B preset uses FP8 weights. The comparison measures the served configurations, including their inference defaults. An initial 27B attempt exposed a grammar compiler rejection of `choices.uniqueItems`. All four scored passes used the compatible request schema and the full local duplicate-choice validator. Each run's configuration pins the checkpoint revision, benchmark hash and application source hashes.

The separate BF16 pass used tensor parallelism across two H100s. Its cold-start duration was not captured in the run report, so it is not included in the startup-time comparison. Modal logs recorded a 731.7 s checkpoint download and about 302 s of initial compilation; neither is included in the 4.3 s median turn latency.

The previously reviewed production baseline scored 80/80 first responses and 10/10 follow-ups on the same frozen dataset. It was measured on an earlier working tree. [Production baseline](v1-baseline/report.md)
