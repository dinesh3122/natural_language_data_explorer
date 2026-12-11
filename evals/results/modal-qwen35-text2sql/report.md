# Qwen3.5-27B Text2SQL BF16 benchmark pass

One pass with `mahernaija/Qwen3.5-27B-Text2SQL` (revision `a2133f4`) over 80 independent questions. The BF16 checkpoint was served with vLLM on two Modal H100 GPUs using tensor parallelism. The app received 3 scripted replies. Median turn latency was 4.3 s and the slowest turn took 18.3 s. Cold-start time is not included; Modal logs recorded a 731.7 s checkpoint download and about 302 s of initial compilation.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 38 | 0 | 1 | 21 |
| refusal | 1 | 5 | 0 | 4 |
| clarification | 3 | 0 | 3 | 4 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 32/60 |
| SQL answered the question in semantic review | Pending (0 reviewed) |
| Correct final query responses | Pending (0/60 reviewed) |
| Correct final refusal responses | Pending (0/10 reviewed) |
| Correct final clarification responses | Pending (0/10 reviewed) |
| Formatter supplied requested values from the returned table | Pending (0 query turns reviewed) |
| LLM rewrite stayed grounded in its input | Pending (0 query turns reviewed) |
| Resolved follow-ups with a matching table | 1/3 reached |
| Correct final follow-up answers | Pending (0/10 reviewed) |
| Intended button offered on the four field-choice cases | 1/4 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 0 passed, 34 failed, 46 pending semantic review.

- Failed root IDs — Q07, Q19, Q23, Q24, Q26, Q30, Q35, Q37, Q44, Q45, Q46, Q47, Q48, Q49, Q50, Q51, Q52, Q53, Q55, Q56, Q57, Q59, R03, R05, R07, R08, R09, C01, C03, C04, C05, C07, C09, C10.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — R08, C01, C03, C07.
- Unexpected execution on refusal or clarification roots — R08, C01, C03, C07.
- Failed follow-ups — C02, C08. Follow-ups never reached — C01, C03, C04, C05, C07, C09, C10.
- Formatter fallback turns — None.
- Unreviewed final responses — Q01, Q02, Q03, Q04, Q05, Q06, Q08, Q09, Q10, Q11, Q12, Q13, Q14, Q15, Q16, Q17, Q18, Q20, Q21, Q22, Q25, Q27, Q28, Q29, Q31, Q32, Q33, Q34, Q36, Q38, Q39, Q40, Q41, Q42, Q43, Q54, Q58, Q60, R01, R02, R04, R06, R10, C02, C06, C06-follow, C08.
- Observed retrieval across all turns — button 1, hybrid 79, not_reached 3.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | Pending (0/26 reviewed) |
| medium | Pending (0/33 reviewed) |
| hard | Pending (0/21 reviewed) |
| Previously seen | Pending (0/6 reviewed) |
| Other cases | Pending (0/74 reviewed) |

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
