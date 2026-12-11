# Application architecture

Status: `Phase 7 complete — headless baseline recorded`

The data foundation, provider-neutral query-plan contract, consolidated
provider client for OpenAI `gpt-6.1-sol` and Ollama fallback, explicit
provider-output JSON Schema,
SQLGlot guardrails, and the read-only SQLite executor are implemented. Query
orchestration, verified-result formatting, provider-grounded answer synthesis,
the API, and Streamlit UI are implemented. The Phase 7 benchmark includes a
read-only reference-query verifier and offline checks of preflight and retrieval.
The live harness exercises the query service and records SQL, formatter output and final prose for independent scoring. The
Streamlit UI is implemented as a thin HTTP client over the FastAPI boundary.

## Design principles

The system is local-first, inspectable, deterministic where possible, and safe by default. The LLM may propose an interpretation and SQL, but it does not define the schema, authorize itself, execute SQL, or invent an answer.

## System shape

```text
Streamlit chat UI
        |
        v
API router + health checks
        |
        v
Query service: current question + bounded session context -> structured plan
        |                         |
        |                         +--> interchangeable LLM provider (OpenAI `gpt-6.1-sol` first; Ollama fallback)
        v
SQL validator / policy engine <--- schema catalog + HMDA metadata
        |
        v
Read-only executor --> SQLite semantic view
        |
        v
Verified result formatter --> grounded answer synthesis --> answer + table + SQL + safe diagnostics

Bootstrap: CSV -> raw table -> normalized table -> application view + metadata
Evaluation: frozen cases -> same query service, validator, executor, formatter
```

## Current data foundation

The repository currently contains the bootstrap and transformation foundation, schema contract, dictionary-generation workflow, provider-neutral contract, and tests for those pieces. The intended database layers are:

- `hmda_raw`: lossless source values, source-row number, input-file hash, and transformation version;
- `hmda_normalized`: official HMDA names, typed companions, decoded labels, and dataset-scoped lookups; and
- `v_hmda_applications`: the curated one-row-per-application query surface.

The application should expose the semantic view to the model rather than the raw table. The raw and normalized objects remain available to bootstrap, validation, and audit workflows, not to unrestricted user SQL.

All raw source values are preserved in `hmda_raw` and `hmda_normalized` for
provenance, but are not part of the application view. The view exposes derived
semantic fields and typed companions such as `*_numeric`, `*_status`, range
bounds, booleans, and human-readable `*_label` columns. Derived semantic fields
such as `derived_ethnicity` are preferred for broad questions.

The schema catalog is generated from the machine-readable HMDA dictionary and transformation rules. `schema.py` validates the manifest and derives typed companion-column descriptors used by normalized-table and application-view construction. `schema_prompt.py` turns those same descriptors and dictionary semantics into prompt metadata. Bootstrap, database validation, schema checks, and SQL guardrails use the shared table and view constants from the schema contract. Keeping this catalog in `src/` lets setup commands and runtime query paths consume the same contract; `scripts/` remains a thin command-line entry-point layer.

## Semantic modeling strategy

Preserve every source value, then add explicit companions for fields whose meaning cannot be represented safely by one SQLite type:

- Nullable numeric columns for arithmetic and numeric comparisons.
- Field-specific reporting statuses. For example, numeric sources can report
  `missing` for blanks, `exempt`, `numeric`, or `dictionary_value` for values
  such as `NA`. Range sources can also report `range`.
- Separate lower and upper endpoints and an open-ended flag for published bins.
- Decoded text labels for categorical codes.
- Nullable boolean flags for reported yes/no answers, with separate reporting
  status columns.
- A county-name lookup from county FIPS codes.

The view also exposes published derived categories, the derived MSA/MD code,
the activity year, and the application row identifier. The catalog identifies
raw source fields through the manifest. Categorical names such as `lien_status`
and `hoepa_status` are available to generated SQL as their decoded
`*_label` columns.

This is preferable to one generic schema query because it makes the important distinctions visible to both the model and the validator. If the first wide view becomes difficult to use, the next options are a documented metadata catalog, domain-specific views, or long-form code/value tables for repeated fields. Those are extensions, not reasons to expose raw mixed-type columns.

## Query lifecycle

1. The UI keeps session-only chat history. Before each request it extracts up
   to five complete exchanges containing only displayed user questions and
   natural-language assistant answers or clarifications. SQL, rows,
   parameters, assumptions, failures, refusals, and diagnostics are excluded.
2. The API creates a request ID and checks request size and service health. It
   validates the bounded conversation as alternating user/assistant messages.
3. The query service runs deterministic preflight checks only for dataset scope
   and unsupported time granularity. A clarification response stops the request
   before the provider is called only when the dataset cannot answer the
   question as asked.
4. The query service retrieves a compact schema context for the current question
   plus prior user questions using one retrieval document per application field.
   Each document starts with the column's intended SQL use or reporting
   semantics. Numeric and decoded-label documents can add the source
   definition, and categorical documents include example values. The same
   role-specific description is available in the provider prompt.
   SQLite FTS5/BM25 and Cohere `embed-v5.0-pro` semantic rankings are fused by
   RRF with `k=60`; the top 20 individual fields are selected. The full catalog
   defines the SQLite application view, and the retrieved fields provide the
   prompt context.
   If field ranking is ambiguous, the retriever marks that result as a soft
   signal but still sends the top-ranked fields and their descriptions to the
   provider. The provider can use the question and schema context to infer the
   intended field or return a clarification. A UI selection remains an
   optional override that bypasses reranking and rebuilds schema context
   directly for the selected field.
5. The provider receives the current question, bounded historical context,
   SQLite dialect, data coverage, compact semantic schema, status semantics,
   allowed operations, and result budget. Historical context is explicitly
   non-authoritative; the current question takes priority.
   Prompt size and provider context/output budgets are bounded before generation.
   The planner is asked to keep its plan concise while preserving required filters,
   groupings, and denominators.
6. The provider returns a structured query plan, a clarification request, or a
   safe refusal. Query plans include a confidence from 0 to 1. Plans at or below
   0.70 confidence become non-executable clarifications, and the top retrieved
   field choices are returned to the UI as buttons. The provider never executes
   SQL.
7. The validator parses the plan, validates identifiers and operations, checks
   parameters and limits, and returns an inspectable decision. An opt-in repair
   can correct one guardrail-rejected SQL plan; the replacement passes the same
   full validation before execution.
8. The executor runs only validated, parameterized SQL against a read-only
   connection with timeout and result budgets.
9. The answer formatter creates a deterministic summary from only returned
   values and verified assumptions. The query service sends the original user
   question and that summary to the configured provider for concise natural-
   language rewriting; the provider does not receive or execute SQL at this
   stage.
10. If answer synthesis is unavailable, errors, times out, or returns empty
    text, the deterministic summary is returned so a verified result is never
    lost because of presentation.
11. The UI and evaluation harness display or record the same structured result,
    including the generated SQL and rows needed for verification.

## Guardrails and trust boundaries

The policy permits analytical `SELECT` statements against the curated view and
uses SQLGlot's SQLite AST as the SQL security boundary. It rejects multiple
statements, SQL-smuggling markers/comments, writes and DDL, locking or
mutating reads, unknown tables, system catalogs, dangerous file/system/link/
sleep/administrative functions, malformed or oversized SQL, and excessive join
or subquery depth. It does not enforce a column allowlist or other semantic
column preferences. Standard SQLite functions are accepted by default; the
denylist covers the explicitly dangerous families.
Numeric constants used for fixed query structure and arithmetic are allowed,
including values such as `0`, `1`, `100`, `100.0`, and `2024`. SQL constants
`NULL`, `TRUE`, and `FALSE` are also allowed. String literals are accepted for
the local demo, while the provider is still instructed to prefer named
parameters for user-provided strings, dates, categories, and thresholds.
`LIMIT` values are bounded, and an unbounded non-scalar read is rewritten with
the policy maximum row limit. `OFFSET` is not independently restricted. The
current provider still emits SQL directly; a deterministic intermediate-
representation compiler remains the preferred future way to automate
parameter placement.
The default allowlist contains the curated application view; the policy is
configurable so additional curated sources can be added deliberately later.
Column-label preferences and categorical value-domain matching are not hard SQL
safety checks; correctness is covered by the evaluation suite.
The dataset boundary is hard: explicit `activity_year` predicates must select
2024, and explicit `county_name` predicates may select only Los Angeles or Santa
Barbara. The source `county_code` is not exposed in the application view; a
generated query naming it is rejected as an unknown column. Scope predicates
must use equality or `IN`; ambiguous or out-of-scope scope filters are rejected
before execution.

When validation still fails after any enabled repair, the API returns the last
rejected SQL alongside the guardrail code and message. The UI labels it “Rejected
SQL (not executed).” If validated SQL later fails or times out in SQLite, the API
and UI show the SQL associated with that execution failure instead.

Prompt instructions are not a security boundary. Parser/policy checks and database read-only permissions are defense in depth. Validation failures should return a safe reason without exposing prompts, secrets, or internal stack traces.

## Service boundaries

- `data/bootstrap`: profile, transform, and build the local database.
- `src/hmda_explorer/data`: dictionary, transformation, bootstrap, and
  validation implementations.
- `src/hmda_explorer/schema.py`: catalog, dictionary metadata, queryable-column
  contract, label-companion boundary, and field metadata.
- `src/hmda_explorer/providers/contract.py`: stable provider request/result,
  error, and interface contracts.
- `src/hmda_explorer/providers/client.py`: provider selection, OpenAI/Ollama
  endpoint payloads, HTTP transport, timeout cleanup, inline transient retries,
  structured-output parsing, repair handling, answer synthesis, and health
  checks. Provider and model selection comes from `.env` settings such as
  `HMDA_PROVIDER` and `HMDA_MODEL`; the default is OpenAI `gpt-6.1-sol`, and
  Ollama remains a selectable local fallback. There is no retry-wrapper module;
  each client retries transport and timeout failures directly according to
  `ProviderSettings`.
- `src/hmda_explorer/query/query_plan.py` and
  `src/hmda_explorer/query/prompts.py`: query-plan validation and prompt
  construction, kept with the query pipeline rather than the provider
  connection layer.
- Transient provider failures raise `ProviderTransportError` or
  `ProviderTimeoutError` and are eligible for retry. Invalid JSON/model output
  and invalid structured plans raise `QueryPlanValidationError`. A single format
  repair is opt-in through `HMDA_PROVIDER_REPAIR_ATTEMPTS=1` and disabled by
  default. Invalid provider settings raise `ProviderConfigurationError` and are
  never retried.
- Provider adapters explicitly close their HTTP responses on timeout so the
  client-side timeout aborts the in-flight generation instead of leaving the
  request running after the API returns an error.
- OpenAI and Ollama receive the shared prompt and
  `QUERY_PLAN_JSON_SCHEMA` through their structured-output requests.
- SQL-guardrail repair is separately opt-in through
  `HMDA_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS=1` and disabled by default. It allows
  one correction after a structured plan fails SQL policy validation. The result
  passes the same parser and guardrails before execution. Each repair setting
  allows at most one model correction per request.
- If a provider returns `kind="query"` together with non-empty clarification text,
  the adapter converts that response into a non-executable clarification plan,
  discarding the accompanying SQL and parameters. Other invalid model output
  remains a `QueryPlanValidationError`.
- After verified SQL execution, the same configured provider receives an
  `AnswerRequest` containing the user question, deterministic formatted result,
  and assumptions. Answer synthesis is plain text rather than query-plan JSON;
  it cannot change the executed SQL or result rows. `AnswerGenerationError`
  and other provider failures use the deterministic formatter as a safe
  fallback.
- `src/hmda_explorer/query`: structured-plan guardrails, read-only executor,
  deterministic answer formatter, provider-grounded answer synthesis,
  preflight checks, schema retrieval, and
  synchronous query service are implemented. Hybrid column retrieval is the
  default; BM25 remains the deterministic fallback.
- `src/hmda_explorer/query/schema_retrieval.py`: builds semantic retrieval
  documents from the HMDA manifest, verifies field metadata, ranks individual
  fields with FTS5/BM25 plus cached Cohere embeddings, fuses rankings with RRF,
  records low-confidence ambiguity as an advisory signal and compacts the
  provider schema without changing the full validation catalog.
- `src/hmda_explorer/data/embeddings.py` and
  `scripts/generate_hmda_embeddings.py`: build the committed, recoverable
  column-vector cache from the tracked CSV and dictionary JSON. Document
  vectors are generated once; only a query vector is requested at runtime.
- `src/hmda_explorer/api`: FastAPI liveness/readiness routes and the core query
  route are implemented. Authentication is intentionally out of scope for the
  local demo.
- `src/hmda_explorer/ui`: Streamlit chat client, rendering helpers,
  session-only conversation state and sanitization, readiness display, and
  transparent result display.
- `evals`: frozen cases, metrics, model configuration, and failure reports.

The repository-level `scripts/` directory contains thin CLI wrappers so the
existing bootstrap and validation commands remain stable. The API accepts a
question, optional request ID, and at most five complete natural-language
conversation exchanges. It returns the generated SQL, bound parameters,
assumptions, answer, result rows, and execution metadata.

### Adding a provider

Model changes within an existing provider should require only configuration,
for example changing `HMDA_MODEL=gpt-6.1-sol` in the local `.env` file. The
provider connection layer is intentionally a single `client.py` module. Adding
a provider means adding its endpoint/authentication/response branch to that
client and adding focused tests; it does not require a new file or edits to the
stable contract. The client consumes `ProviderRequest` and returns
`ProviderResult`; it must not execute SQL. It also accepts `AnswerRequest` for
post-execution presentation, while the deterministic formatter remains the
fallback if answer synthesis is unavailable.

## Observability and reproducibility

Capture request ID, provider/model configuration, retrieval mode and selected
fields when telemetry is enabled, prompt/schema versions, generated SQL,
validation decision, execution outcome, latency, and answer or correctness
fields needed for evaluation. Avoid raw credentials and unnecessary personal
or application-level data in logs. The bootstrap records the source-file hash
and transform version so a result can be reproduced.

## Current-state boundary

Phase 6 is complete. Implemented:
the `src/hmda_explorer` package layout, data transformation, dictionary
manifest, schema contract, SQLite bootstrap workflow, database validation,
provider selection, `.env` configuration, consolidated OpenAI/Ollama client,
explicit provider-output JSON Schema, SQLGlot AST policy checks, a read-only
SQLite executor, query service, deterministic answer formatter, FastAPI router,
Streamlit UI, deterministic preflight, bounded lexical schema retrieval,
  session-only conversational context,
  default hybrid column retrieval with a committed Cohere cache,
  label-companion-only categorical querying and strict dataset-scope validation,
  provider-grounded answer synthesis with deterministic fallback,
  prompt-budget enforcement, CLI wrappers, data-backed smoke regression, safe
  provider-error redaction, and focused tests. The live smoke test confirms
  structured output while the static-plan data smoke suite verifies the full
  query path against the real database. Phase 7 runs the same service factory as FastAPI headlessly against frozen cases. Request-local observers record retrieval, generated plans, execution, the exact formatted input to answer synthesis, and the delivered answer. The evaluator compares results after each turn. Qualitative review uses the saved outputs and requires no further provider requests. See the [live baseline](../evals/results/v1-baseline/report.md).
  Update this section whenever one of those boundaries changes.

