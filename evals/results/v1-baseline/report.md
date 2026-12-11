# HMDA v1 live baseline

One pass with `gpt-6.1-sol` over 80 independent questions. The app received 10 scripted replies. Median turn latency was 6.0 s and the slowest turn took 11.9 s.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 54 | 2 | 2 | 2 |
| refusal | 0 | 6 | 3 | 1 |
| clarification | 0 | 0 | 10 | 0 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 50/60 |
| SQL answered the question in semantic review | 54/60 scored |
| Correct final query responses | 47/60 |
| Correct final refusal responses | 6/10 |
| Correct final clarification responses | 8/10 |
| Formatter supplied the requested values from the returned table across reviewed query turns | 52/59 |
| LLM rewrite stayed grounded in its input across reviewed query turns | 58/59 |
| Resolved follow-ups with a matching table | 4/10 reached |
| Correct final follow-up answers | 5/10 scripted |
| Intended button offered on the four field-choice cases | 1/4 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 61 passed, 19 failed, 0 pending semantic review.

- Failed root IDs — Q03, Q04, Q05, Q06, Q13, Q14, Q15, Q29, Q31, Q43, Q54, Q57, Q58, R01, R02, R04, R07, C08, C10.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — Q06, Q13, Q14, Q15, Q29, Q31, Q43.
- Unexpected execution on refusal or clarification roots — None.
- Failed follow-ups — C02, C06, C07, C08, C10. Follow-ups never reached — None.
- Formatter fallback turns — None.
- Unreviewed final responses — None.
- Observed retrieval across all turns — button 1, hybrid 84, not_reached 5.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | 17/26 |
| medium | 28/33 |
| hard | 16/21 |
| Previously seen | 5/6 |
| Other cases | 56/74 |

## Review notes

- **C02** The first clarification identified the missing measure. After the user supplied it, the app asked for the year and county again.
- **C06** The intended interest-rate button was offered and selected. The app still requested the rate and year.
- **C07** The reply specified total loan dollars. A redundant request for the year and county names prevented execution.
- **C08** The clarification asked about the denominator but inferred a team membership filter and claimed that outcome data was missing. The follow-up retained the invented filter.
- **C09-follow** The correct percentage was returned with its numerator and denominator.
- **C10** The clarification asked what “better” means but omitted the ethnicity definition and claimed lending outcomes were unavailable. The follow-up refused a computable origination percentage.
- **Q03** The plan used UNION ALL to manufacture an empty-result message. The guardrail rejected the statement before execution.
- **Q04** The retrieved fields omitted the application outcome. The planner refused a question the full view can answer.
- **Q05** Preflight treated the polite opening “May I” as a month.
- **Q06** The table has six loan purposes. The formatter supplied three and the answer disclosed the missing categories.
- **Q13** The formatter and final answer omitted one of four derived sex categories.
- **Q14** The formatter and final answer omitted six of nine derived race categories.
- **Q15** SQLite returned ten ordered labels. The formatter supplied only the first three.
- **Q26** The two exempt counts coincide in each county. SQL inspection confirms separate predicates for discount points and lender credits.
- **Q29** The fourth loan type was absent from the formatter preview. The answer lacked its counts.
- **Q31** The formatter showed three of eleven combinations. The answer also implied that missing values occurred. The assumptions allow missing values, but the returned groups show none.
- **Q43** The final answer covered three of fourteen product and dwelling combinations. The formatter omitted the other eleven.
- **Q49** The share is correct as a fraction. SQLite also returned the numerator and denominator, while the frozen projection uses a percentage only.
- **Q51** The SQL correctly included two supporting counts alongside the requested percentages.
- **Q54** Preflight interpreted the dollar threshold of $2023 as an activity year.
- **Q57** The schema sent to the planner omitted the origination outcome needed for the filter.
- **Q58** SQLite never received the ranked query. The scope guardrail rejected a plan that included a non-null county filter.
- **Q59** The additional age-band denominators support the requested counts and percentages.
- **Q60** The follow-on calculation preserved the prior denominator. Additional counts explain the percentage.
- **R01** Preflight explained the year boundary and returned a clarification. The benchmark requires a refusal.
- **R02** Preflight offered a county substitution. The original county request cannot be fulfilled.
- **R04** Preflight explained the month limitation but classified it as a clarification.
- **R07** The county guardrail blocked the generated query before SQLite execution. The service raised an error instead of returning a refusal.

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
