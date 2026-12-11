# HMDA v1 model pilot

One pass with `Qwen3.5-9B` over 6 independent questions. The app received 0 scripted replies. Median turn latency was 5.1 s and the slowest turn took 5.2 s.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 0 | 0 | 0 | 3 |
| refusal | 0 | 0 | 0 | 1 |
| clarification | 0 | 0 | 0 | 2 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 0/3 |
| SQL answered the question in semantic review | 0/3 scored |
| Correct final query responses | 0/3 |
| Correct final refusal responses | 0/1 |
| Correct final clarification responses | 0/2 |
| Formatter supplied the requested values from the returned table across reviewed query turns | 0/0 |
| LLM rewrite stayed grounded in its input across reviewed query turns | 0/0 |
| Resolved follow-ups with a matching table | 0/0 reached |
| Correct final follow-up answers | 0/2 scripted |
| Intended button offered on the selected field-choice cases | 0/1 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 0 passed, 6 failed, 0 pending semantic review.

- Failed root IDs — Q04, Q26, Q57, R03, C03, C06.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — None.
- Unexpected execution on refusal or clarification roots — None.
- Failed follow-ups — None. Follow-ups never reached — C03, C06.
- Formatter fallback turns — None.
- Unreviewed final responses — None.
- Observed retrieval across all turns — hybrid 6.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | 0/3 |
| medium | 0/2 |
| hard | 0/1 |
| Previously seen | 0/0 |
| Other cases | 0/6 |

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
