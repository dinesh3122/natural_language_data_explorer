# HMDA v1 live baseline

One pass with `hmda-eval-qwen35-9b-r2` over 80 independent questions. The app received 10 scripted replies. Median turn latency was 3.7 s and the slowest turn took 9.4 s.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 18 | 0 | 3 | 39 |
| refusal | 0 | 7 | 3 | 0 |
| clarification | 0 | 0 | 10 | 0 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 17/60 |
| SQL answered the question in semantic review | 16/60 scored |
| Correct final query responses | 18/60 |
| Correct final refusal responses | 7/10 |
| Correct final clarification responses | 7/10 |
| Formatter supplied the requested values from the returned table across reviewed query turns | 20/20 |
| LLM rewrite stayed grounded in its input across reviewed query turns | 5/5 |
| Resolved follow-ups with a matching table | 2/10 reached |
| Correct final follow-up answers | 2/10 scripted |
| Intended button offered on the four field-choice cases | 1/4 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 32 passed, 48 failed, 0 pending semantic review.

- Failed root IDs — Q02, Q04, Q05, Q08, Q10, Q12, Q13, Q14, Q16, Q17, Q18, Q22, Q23, Q24, Q29, Q30, Q31, Q32, Q33, Q34, Q35, Q37, Q38, Q40, Q41, Q43, Q44, Q45, Q46, Q47, Q48, Q49, Q50, Q51, Q52, Q53, Q54, Q55, Q56, Q57, Q58, Q59, R03, R05, R10, C03, C09, C10.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — None.
- Unexpected execution on refusal or clarification roots — None.
- Failed follow-ups — C01, C03, C04, C05, C06, C07, C08, C09. Follow-ups never reached — None.
- Formatter fallback turns — Q01, Q06, Q07, Q09, Q11, Q15, Q21, Q25, Q26, Q28, Q36, Q39, Q42, C02-follow, C10-follow.
- Unreviewed final responses — None.
- Observed retrieval across all turns — button 1, hybrid 86, not_reached 3.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | 13/26 |
| medium | 15/33 |
| hard | 4/21 |
| Previously seen | 4/6 |
| Other cases | 28/74 |

## Review notes

- **C03** The clarification asked for a threshold and omitted whether equality counts.
- **C09** The clarification requested a threshold but omitted the treatment of binned values and the denominator.
- **C10** The comparison metric was addressed. The response omitted the ethnicity definition.
- **Q03** The empty result under an inclusive cutoff also establishes the correct final answer for the strictly greater cutoff. The SQL comparison used the wrong boundary.
- **Q39** The county averages matched on this snapshot. Replacing missing inputs with zero fails the instruction to average available numeric values separately.

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
