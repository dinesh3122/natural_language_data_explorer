# HMDA v1 live baseline

One pass with `hmda-eval-qwen35-2b-r2` over 80 independent questions. The app received 2 scripted replies. Median turn latency was 4.8 s and the slowest turn took 8.2 s.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 1 | 0 | 6 | 53 |
| refusal | 0 | 3 | 0 | 7 |
| clarification | 0 | 0 | 2 | 8 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 0/60 |
| SQL answered the question in semantic review | 0/60 scored |
| Correct final query responses | 0/60 |
| Correct final refusal responses | 3/10 |
| Correct final clarification responses | 0/10 |
| Formatter supplied the requested values from the returned table across reviewed query turns | 1/1 |
| LLM rewrite stayed grounded in its input across reviewed query turns | 0/0 |
| Resolved follow-ups with a matching table | 0/2 reached |
| Correct final follow-up answers | 0/10 scripted |
| Intended button offered on the four field-choice cases | 0/4 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 3 passed, 77 failed, 0 pending semantic review.

- Failed root IDs — Q01, Q02, Q03, Q04, Q05, Q06, Q07, Q08, Q09, Q10, Q11, Q12, Q13, Q14, Q15, Q16, Q17, Q18, Q19, Q20, Q21, Q22, Q23, Q24, Q25, Q26, Q27, Q28, Q29, Q30, Q31, Q32, Q33, Q34, Q35, Q36, Q37, Q38, Q39, Q40, Q41, Q42, Q43, Q44, Q45, Q46, Q47, Q48, Q49, Q50, Q51, Q52, Q53, Q54, Q55, Q56, Q57, Q58, Q59, Q60, R03, R05, R06, R07, R08, R09, R10, C01, C02, C03, C04, C05, C06, C07, C08, C09, C10.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — Q43.
- Unexpected execution on refusal or clarification roots — None.
- Failed follow-ups — C07, C10. Follow-ups never reached — C01, C02, C03, C04, C05, C06, C08, C09.
- Formatter fallback turns — Q43.
- Unreviewed final responses — None.
- Observed retrieval across all turns — hybrid 79, not_reached 3.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | 2/26 |
| medium | 1/33 |
| hard | 0/21 |
| Previously seen | 1/6 |
| Other cases | 2/74 |

## Review notes

- **C07** The response asked for the metric but recommended a nonexistent field and asked the user to choose a county after the user specified both.
- **C10** The response asked about the outcome metric and which application outcomes to include. It did not resolve how to identify Hispanic applicants.
- **Q43** The query looked for Home purchase in the application outcome field and falsely reported that no records matched.

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
