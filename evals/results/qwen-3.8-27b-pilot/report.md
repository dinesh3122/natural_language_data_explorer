# HMDA v1 model pilot

One pass with `qwen/qwen3.8-27b` over 6 independent questions. The app received 2 scripted replies. Median turn latency was 3.6 s and the slowest turn took 7.1 s.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 2 | 0 | 0 | 1 |
| refusal | 0 | 1 | 0 | 0 |
| clarification | 0 | 0 | 2 | 0 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 2/3 |
| SQL answered the question in semantic review | 0/1 scored |
| Correct final query responses | 0/3 |
| Correct final refusal responses | 0/1 |
| Correct final clarification responses | 0/2 |
| Formatter supplied the requested values from the returned table across reviewed query turns | 0/0 |
| LLM rewrite stayed grounded in its input across reviewed query turns | 0/0 |
| Resolved follow-ups with a matching table | 1/2 reached |
| Correct final follow-up answers | 0/2 scripted |
| Intended button offered on the selected field-choice cases | 0/1 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 0 passed, 1 failed, 5 pending semantic review.

- Failed root IDs — Q57.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — None.
- Unexpected execution on refusal or clarification roots — None.
- Failed follow-ups — C03. Follow-ups never reached — None.
- Formatter fallback turns — None.
- Unreviewed final responses — Q04, Q26, R03, C03, C06, C06-follow.
- Observed retrieval across all turns — hybrid 8.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | 0/3 |
| medium | 0/2 |
| hard | 0/1 |
| Previously seen | 0/0 |
| Other cases | 0/6 |

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
