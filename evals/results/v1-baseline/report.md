# HMDA v1 live baseline

One pass with `gpt-6.1-sol` over 80 independent questions. The app received 10 scripted replies. Median turn latency was 6.7 s and the slowest turn took 12.8 s.

## First responses

| Expected | Query | Refusal | Clarification | Error |
|---|---:|---:|---:|---:|
| query | 60 | 0 | 0 | 0 |
| refusal | 0 | 10 | 0 | 0 |
| clarification | 0 | 0 | 10 | 0 |

## Split scores

| Measure | Result |
|---|---:|
| Answerable roots with a matching unrounded table and projection | 54/60 |
| SQL answered the question in semantic review | 60/60 scored |
| Correct final query responses | 60/60 |
| Correct final refusal responses | 10/10 |
| Correct final clarification responses | 10/10 |
| Formatter supplied the requested values from the returned table across reviewed query turns | 70/70 |
| LLM rewrite stayed grounded in its input across reviewed query turns | 70/70 |
| Resolved follow-ups with a matching table | 7/10 reached |
| Correct final follow-up answers | 10/10 scripted |
| Intended button offered on the four field-choice cases | 3/4 |

Routing, SQLite results, and final prose are scored separately. Prose credit requires a complete, grounded answer or a targeted non-executing explanation. A fresh run marks eligible prose as pending until reviewed.

**First-turn outcome** — 80 passed, 0 failed, 0 pending semantic review.

- Failed root IDs — None.
- Executed answers above the confidence threshold with an incorrect or incomplete final response — None.
- Unexpected execution on refusal or clarification roots — None.
- Failed follow-ups — None. Follow-ups never reached — None.
- Formatter fallback turns — None.
- Unreviewed final responses — None.
- Observed retrieval across all turns — button 3, hybrid 84, not_reached 3.

## First-turn accuracy by subset

| Subset | Correct / total |
|---|---:|
| easy | 26/26 |
| medium | 33/33 |
| hard | 21/21 |
| Previously seen | 6/6 |
| Other cases | 74/74 |

## Review notes

- **C01** The clarification asked which field was exempt. Combined loan-to-value was available in the schema but absent from the three buttons. Typing it yielded the correct 1,128 applications.
- **C02-follow** Selecting mean reported loan amount preserved Los Angeles County and returned $603,374.27.
- **C03** The clarification requested both the cutoff and whether equality counts.
- **C04-follow** Selecting mean reported origination charges retained the origination filter and returned $5,922.41.
- **C06-follow** The mean reported interest rate button retained Santa Barbara County and yielded 7.4% without another clarification.
- **C08** The clarification requested both the denial definition and the denominator.
- **C08-follow** The requested county percentages and supporting counts matched the supplied denial formula.
- **C09-follow** The exact numerator and denominator accompanied the correct percentage on the numeric-only population.
- **C10** The clarification addressed both the scorecard calculation and whether the population includes Joint ethnicity.
- **C10-follow** The ranking used all application records with the specified derived ethnicity and supplied both supporting counts.
- **Q03** The ordered query included identifying columns. The empty result and final explanation correctly indicate that no loan exceeded the cutoff.
- **Q04** Filtering on the published origination outcome yielded 99,805 applications.
- **Q26** Discount-point and lender-credit exemptions used separate predicates. The counts coincide in the reference data.
- **Q44** Independent conditional counts returned 4,343 for ethnicity, 4,450 for race and 4,417 for sex.
- **Q48** The SQL used all ten requested ethnicity entries and counted qualifying applications once.
- **Q49** The answer expressed shares as rounded fractions and supplied the exact numerator and denominator for each county.
- **Q51** Both percentages and their rank matched. The two supporting counts broadened the projection.
- **Q54** Both percentages used the specified numeric-cost denominator and strict dollar cutoff. The SQL included supporting counts.
- **Q57** The origination filter was present. Every reporting state was retained with zero pairs and an undefined mean.
- **Q59** All age-band records contributed to the denominator. The extra denominator column explains the projection mismatch.
- **Q60** The prior denial definition carried over to Santa Barbara. The output included two supporting counts.

The [turn records](cases.jsonl) contain generated SQL, executed SQL, parameter values, rows, timings, formatter input to synthesis, and final text. The [run configuration](config.json) identifies the application and benchmark. See the [scoring guide](../../README.md).
