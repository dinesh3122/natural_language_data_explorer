# HMDA v1 live baseline

One pass with `hmda-eval-qwen35-27b-fp8-r3` over 80 independent questions. The app received 8 scripted replies. Median turn latency was 7.9 s and the slowest turn took 13.0 s.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 46 | 0 | 1 | 13 |
| refusal | 0 | 8 | 1 | 1 |
| clarification | 0 | 0 | 8 | 2 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 44/60 |
| SQL answered the question in semantic review | 45/60 scored |
| Correct final query responses | 45/60 |
| Correct final refusal responses | 8/10 |
| Correct final clarification responses | 5/10 |
| Formatter supplied the requested values from the returned table across reviewed query turns | 53/53 |
| LLM rewrite stayed grounded in its input across reviewed query turns | 10/10 |
| Resolved follow-ups with a matching table | 7/8 reached |
| Correct final follow-up answers | 7/10 scripted |
| Intended button offered on the four field-choice cases | 3/4 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 58 passed, 22 failed, 0 pending semantic review.

- Failed root IDs — Q29, Q30, Q32, Q35, Q37, Q39, Q47, Q48, Q49, Q51, Q52, Q55, Q56, Q57, Q59, R05, R08, C03, C05, C08, C09, C10.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — Q29.
- Unexpected execution on refusal or clarification roots — None.
- Failed follow-ups — C07. Follow-ups never reached — C05, C08.
- Formatter fallback turns — Q01, Q02, Q03, Q06, Q08, Q11, Q13, Q14, Q15, Q16, Q19, Q20, Q21, Q22, Q23, Q24, Q25, Q26, Q28, Q29, Q31, Q33, Q34, Q36, Q38, Q40, Q41, Q42, Q43, Q44, Q45, Q46, Q50, Q53, Q54, Q58, Q60, C01-follow, C02-follow, C04-follow, C06-follow, C09-follow, C10-follow.
- Unreviewed final responses — None.
- Observed retrieval across all turns — button 3, hybrid 82, not_reached 3.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | 25/26 |
| medium | 25/33 |
| hard | 8/21 |
| Previously seen | 6/6 |
| Other cases | 52/74 |

## Review notes

- **C03** The clarification asked for the dollar cutoff and omitted whether equality counts.
- **C09** The clarification asked about the cutoff and missing values but left treatment of reported DTI bands unresolved.
- **C10** The response asked about the outcome measure and left the ethnicity definition unspecified.
- **Q29** The query split totals by both loan type and lien position. The user requested one pair of counts per loan type.
- **Q60** The answer gave the correct percentage with its supporting counts. Those extra columns missed the strict projection check.

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
