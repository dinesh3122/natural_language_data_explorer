# HMDA v1 live baseline

One pass with `hmda-eval-qwen35-4b-r2` over 80 independent questions. The app received 6 scripted replies. Median turn latency was 3.1 s and the slowest turn took 6.1 s.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 18 | 0 | 3 | 39 |
| refusal | 0 | 8 | 2 | 0 |
| clarification | 0 | 0 | 6 | 4 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 13/60 |
| SQL answered the question in semantic review | 14/60 scored |
| Correct final query responses | 13/60 |
| Correct final refusal responses | 8/10 |
| Correct final clarification responses | 4/10 |
| Formatter supplied the requested values from the returned table across reviewed query turns | 21/21 |
| LLM rewrite stayed grounded in its input across reviewed query turns | 7/8 |
| Resolved follow-ups with a matching table | 2/6 reached |
| Correct final follow-up answers | 2/10 scripted |
| Intended button offered on the four field-choice cases | 2/4 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 25 passed, 55 failed, 0 pending semantic review.

- Failed root IDs — Q01, Q03, Q04, Q06, Q08, Q09, Q11, Q12, Q14, Q15, Q16, Q19, Q20, Q22, Q23, Q24, Q26, Q27, Q29, Q30, Q31, Q32, Q35, Q36, Q37, Q38, Q39, Q40, Q41, Q43, Q44, Q45, Q46, Q47, Q48, Q49, Q50, Q51, Q52, Q53, Q54, Q55, Q56, Q57, Q58, Q59, Q60, R05, R08, C03, C04, C07, C08, C09, C10.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — Q03, Q24, Q38, Q46, Q53.
- Unexpected execution on refusal or clarification roots — None.
- Failed follow-ups — C01, C05, C06, C09. Follow-ups never reached — C04, C07, C08, C10.
- Formatter fallback turns — Q02, Q07, Q10, Q13, Q17, Q24, Q25, Q28, Q33, Q34, Q42, C02-follow, C03-follow.
- Unreviewed final responses — None.
- Observed retrieval across all turns — button 2, hybrid 81, not_reached 3.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | 12/26 |
| medium | 11/33 |
| hard | 2/21 |
| Previously seen | 3/6 |
| Other cases | 22/74 |

## Review notes

- **C01-follow** The query compared a literal column name to the status value. It returned zero for a field with 1,128 exempt applications.
- **Q03** The query correctly searched above $500 million. The answer extended the empty result to loans exactly equal to the cutoff without evidence.
- **Q24** Filtering out nonnumeric charges removed the exempt and dictionary-value groups.
- **Q38** The query grouped by county and omitted the county names from its projection. The writer acknowledged the missing identifiers.
- **Q46** The denominator contained only originations. Both county denial rates were overstated.
- **Q53** The query counted exact numeric ratios alongside closed reported bands.

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
