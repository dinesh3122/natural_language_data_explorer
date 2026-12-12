# Implementation roadmap

Status: `Phase 8 — Model comparison`

The production baseline and model comparison use the frozen Phase 7 evaluation set.

Phase 1, the SQLite data and semantic-schema foundation, is complete. The
provider-neutral contract and consolidated client for OpenAI
`gpt-6.1-terra` plus a configuration-selectable Ollama alternative are
complete and tested. SQLGlot guardrails and the
read-only SQLite executor are now implemented and tested.
The synchronous query service, deterministic answer formatter, and FastAPI
router are now implemented and tested. The Streamlit UI calls the API.
Phase 7 has a frozen evaluation set, verified reference answers, a headless harness and a [tracked baseline journal](../evals/results/v1-baseline/cases.jsonl) with its configuration and review.

The roadmap is ordered by dependency. A phase is complete only when its exit criteria are met and the relevant docs are updated. The first application is implemented before evaluation expansion and model optimization, as requested.

## Phase 1 — Data and semantic schema foundation

Status: `Complete`

- Inspect the CSV and HMDA dictionary.
- Generate a machine-readable dictionary manifest.
- Preserve raw source values and provenance.
- Normalize official HMDA names and add county lookup labels.
- Parse numeric, status, boolean, and range companions.
- Bootstrap and validate the SQLite schema.
- Add focused tests for blanks, `NA`, `Exempt`, numeric strings, ranges, unknown values, aliases, row counts, and schema drift.

Exit criteria: a documented, rerunnable bootstrap creates the expected schema;
tests verify the semantic contract; the scoped public county CSV and dictionary
JSON are tracked; and the generated database remains ignored.

## Phase 2 — Query-generation contract and provider

Status: `Complete`

Completed:

- Keep the provider interface small and configuration-driven.
- Supply the authoritative semantic schema, SQLite dialect, response format,
  and result budget through `ProviderRequest`.
- Require structured output: query plan, clarification, or refusal.
- Define provider health and request-bound result contracts.
- Move reusable application code into `src/hmda_explorer/` and retain stable
  command entry points under `scripts/`. Most setup commands delegate to the
  package; the schema exporter and smoke suite keep command-specific logic.
- Load provider and model selection from local `.env` settings without editing
  the provider contract for model changes.
- Initially implement the consolidated provider client for OpenAI
  `gpt-6.1-sol` with a structured query-plan response. D-045 later changed the
  current OpenAI default to `gpt-6.1-terra`.
- Retain Ollama support in the same client as a locally hosted alternative
  selected through configuration; it does not automatically take over after
  an OpenAI failure.
- Add malformed-output and unavailable-provider handling at the adapter
  boundary.
- Apply the shared three-retry generation policy to every provider adapter.
- Keep transient generation failures (`ProviderTransportError` and
  `ProviderTimeoutError`) distinct from malformed output and invalid plans
  (`QueryPlanValidationError`) and invalid settings
  (`ProviderConfigurationError`) so deterministic failures are not retried.
- Run a live smoke test that produces a structured plan when the configured
  provider is available.

Exit criteria: provider tests run without a live model using fixtures, and a live smoke test can produce a structured plan when Ollama is available.

## Phase 3 — Guardrails and read-only execution

Status: `Complete`

### Provider-output hardening

- Status: `Complete`

- Send an explicit JSON Schema through each provider's structured-output API.
- Require `kind` to be `query`, `clarification`, or `refusal`.
- Require `sql` to be a string or null, `parameters` to be an object of scalar
  values, `assumptions` to be an array of strings, `confidence` to be a number
  from 0 to 1 or null, and `clarification` and `refusal_reason` to be strings
  or null.
- Require query plans to report above 0.70 confidence; plans at or below that
  threshold become clarifications and may expose structured field-choice
  buttons.
- Reject additional properties and malformed field types at the provider
  boundary.
- Run `QueryPlan` validation after JSON-schema validation because valid JSON
  structure does not guarantee valid or safe SQL.
- Allow one bounded repair attempt only when
  `HMDA_PROVIDER_REPAIR_ATTEMPTS=1`; the default is zero.

### SQL guardrails and execution

Status: `Complete`

- Parse SQL with SQLGlot using the SQLite dialect and inspect its AST; regex is
  not used as the SQL parser or security boundary.
- Enforce an approved, bounded `SELECT` grammar with allowlisted tables and
  columns; use an explicit denylist for dangerous functions.
- Enable joins, non-recursive CTEs, nested subqueries, grouping, ordering,
  aggregations, and window functions within explicit count/depth limits.
- Prefer parameterization for user values, but permit ordinary SQL string and
  numeric literals in this local read-only demo. Reject writes, DDL, multiple
  statements, dangerous functions, unknown tables or columns, missing or unused
  parameters, comments/obfuscation bypasses, malformed SQL, and unbounded
  results.
- Execute only validated SQL through a read-only SQLite connection with timeout,
  row, cell, and truncation budgets.
- Return structured execution metadata and safe rejection/execution errors.

Exit criteria met: adversarial guardrail tests cover the rejection classes;
valid aggregation, join, CTE, subquery, and window queries validate; and
validated queries execute against a fixture database. The focused suite and
full suite pass (`61 passed`).

## Phase 4 — Query service and API router

Status: `Complete`

- Orchestrate question intake, provider, validation, execution, and formatting.
- Add request IDs, generated SQL, bound parameters, result metadata, and safe
  diagnostics.
- Add liveness and readiness checks for API, database, schema, and LLM provider.
- Expose the synchronous `POST /api/v1/query` route and stable error response
  shapes.
- Add deterministic answer formatting and model-assisted phrasing. The current
  path generates a template and fills it with SQLite results in the app, with
  the deterministic formatter as fallback. See D-050.
- Keep authentication out of the local take-home scope.

Exit criteria met: the API can answer, clarify, refuse, and report dependency
health without leaking prompts, credentials, or internal traces. The Phase 4
suite and full suite pass (`73 passed`). A live readiness check correctly
reports `503` when the configured model provider is unavailable.

## Phase 5 — Streamlit chat UI

Status: `Complete`

- Build a simple chat experience over the API/query service.
- Show question, answer, result table, generated SQL, and status/limitations.
- Explain range semantics and dataset coverage near the input.
- Handle empty results, invalid requests, unavailable models, and long results.
- Add basic accessibility and readable formatting.
- Keep chat history in Streamlit session state only.
- Configure the API endpoint through `HMDA_API_URL` and provide a clear
  conversation control.

Exit criteria met: an evaluator can start the API and UI separately, ask
representative questions, and verify the answer from displayed results, SQL,
and bound parameters. UI/client tests and the full suite pass (`80 passed`).

## Phase 6 — End-to-end hardening

Status: `Complete`

- Test the full path with representative aggregations, groupings, filters, nulls, coded values, ranges, ambiguity, nonexistent fields, and unsupported requests. The real-data smoke suite now runs these cases with the tracked HMDA database.
- Verify logs and diagnostics are useful but do not contain secrets or unnecessary raw data. Provider timeout responses are redacted; rejected SQL remains available as an explicit diagnostic because it is needed to debug guardrail behavior.
- Add regression coverage for ambiguous questions whose provider output mixes
  query fields with clarification text.
- Run deterministic preflight checks before schema retrieval or provider calls.
  The implemented rules cover unsupported years/counties and month/date
  granularity. Status terms and range interpretations are passed to the model
  with retrieved field descriptions rather than triggering automatic
  clarification.
- Keep provider prompts within the configured model context using one
  manifest-derived retrieval document per field. The default uses FTS5/BM25
  plus Cohere `embed-v5.0-pro` query embeddings, RRF with `k=60`, and the top 20
  individual fields; it does not expand companion groups automatically.
- Verify every dictionary description and categorical label before retrieval.
  Build the searchable text from the description, dictionary labels, and up to
  three observed dataset labels. Keep the 1024-dimensional document vectors in
  the committed CSV cache and make runtime query embedding failure fall back to
  BM25. Document-vector generation is a one-time explicit script.
- Keep raw categorical codes in the raw/normalized audit layers, but expose
  only human-readable label companions in the application view and allowlist.
  Prefer derived semantic fields for broad questions. Keep categorical value
  correctness in the prompt, retrieval, and evaluation layers rather than
  rejecting safe queries solely because a value is absent from a dictionary
  domain. Enforce the dataset boundary in SQL: only 2024 and Los Angeles or
  Santa Barbara may be named by explicit year/county predicates.
- Support follow-up questions with the last five complete session exchanges.
  Send only UI-visible user questions and natural-language answers or
  clarifications; exclude SQL, rows, parameters, assumptions, and diagnostics.
- Document setup, model choice, limitations, demo flow, and known failures.
- Review architecture and decision records against the implementation.

Exit criteria met: the reproducible local run and tracked embedding cache
load; full database validation passes, including row-by-row raw preservation;
the data-backed smoke suite passes; diagnostics are covered for safe provider
errors and rejected SQL; the full test suite passes (`198 passed`); and README
and living docs describe the current release. Phase 7 is now the next phase.

## Phase 7 — Evaluation dataset and baseline

Status: `Complete — one live pass over 80 questions and ten follow-ups`

- Completed: [80 evaluation questions](../evals/hmda_v1.json), including 60 answerable queries, 10 refusals, 10 clarifications and scripted follow-ups. Positive cases exercise 106 of 128 queryable columns. [Verification and scoring](../evals/README.md) documents deterministic failures.
- Use the tracked `data/application_schema.csv` export as the starting field
  catalog for evaluation cases; keep raw audit-only columns out of the eval
  question surface.
- Use the refreshed column descriptions and Cohere cache from D-036. Include
  companion-selection cases for numeric values, reporting status, decoded
  labels, published range endpoints, and boolean flags in the baseline.
- Include aggregations, grouping, filters, null/messy values, ranges, coded labels, ambiguity, nonexistent fields, and unanswerable requests.
- Build a headless harness that records model/configuration, generated SQL, guardrail decision, execution outcome, answer, latency, and correctness.
- Establish a baseline and publish failures, not only aggregate scores.

Exit criteria met. The harness runs from the command line and writes a report for each pass. The first pass, recorded in commit `afa6fe1`, scored 61/80 correct first responses and 5/10 correct follow-up answers. Seven incomplete answers traced to the three-row formatter preview.

The next live pass used the revised formatter, preflight and planner scope defaults with the same model. It scored 75/80 first responses and 7/10 follow-ups. All seven previously clipped breakdowns reached the user in full. Two answerable roots still lost the origination field during retrieval. The clarification review found three incomplete first responses. Its generated Markdown report is local and ignored by Git.

With the application outcome always available and the revised clarification and button behavior, the same model passed 80/80 first responses and 10/10 follow-ups on the frozen benchmark. The intended button appeared in three of four field-choice cases. The combined loan-to-value exemption case required a typed reply. See the [tracked baseline journal](../evals/results/v1-baseline/cases.jsonl) and review.

## Phase 8 — Model comparison

Status: `Current`

Selected GPT-6.1 Terra as the OpenAI default after the matched model comparison:
79/80 correct first responses, 10/10 correct follow-ups, and 4.8 s median turn
latency. The prior Sol baseline scored 80/80 and 10/10 in a different run
configuration; see decision D-045 for the tradeoff and benchmark evidence.

- Compare Mini with concise-plan guidance and a 1,200-token output cap. The
  existing one-attempt plan-format repair and the separate one-attempt
  SQL-guardrail repair can be enabled independently for the pilot; both are
  disabled by default. Record their effect before adopting either behavior.
- Compare open-source models on exactly the same cases and schema version.
- Measure answer correctness, SQL validity, safety/refusal precision, latency, resource use, and operational complexity.
- Keep tuning and evaluation cases separate to avoid leakage.

Exit criteria: comparisons use the same frozen cases and document run
configuration and tradeoffs. A replacement must meet the agreed safety and
quality floor and provide a meaningful measured benefit on a pre-agreed metric
such as accuracy, latency, cost, or operating complexity; it need not lead on
every metric. When configurations differ, document that limitation with the
result, as in D-045.

## Phase 9 — Optional fine-tuning and production follow-up

Status: `Optional`

Fine-tuning is considered only if the baseline demonstrates a repeatable error pattern and enough representative training data exists. Possible follow-up work includes a stronger database permission boundary, authentication, multi-user isolation, caching, production observability, schema migrations, and deployment automation. These are outside the initial demo and require a separate risk and cost review.

## Roadmap maintenance

Update this file when a phase changes status, an exit criterion is met, a dependency or risk changes, or scope is added or removed. Link the relevant decision and test/evaluation evidence rather than relying on an informal status claim.

