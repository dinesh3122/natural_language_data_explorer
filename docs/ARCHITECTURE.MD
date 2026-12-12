# Application architecture

Status: `Phase 8 model comparison — GPT-6.1 Terra is the current default`

The data foundation, provider-neutral query-plan contract, consolidated
LLM client for OpenAI `gpt-6.1-terra` and a selectable Ollama alternative, explicit
provider-output JSON Schema,
SQLGlot guardrails, and the read-only SQLite executor are implemented. Query
orchestration, verified-result formatting, model-written answer templates,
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
        |                         +--> interchangeable LLM provider (OpenAI `gpt-6.1-terra` default; Ollama selected by configuration)
        v
SQL validator / policy engine <--- schema catalog + HMDA metadata
        |
        v
Read-only executor --> SQLite semantic view
        |
        v
Result layout --> model-written template --> validate and insert SQLite values --> answer + table + SQL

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
   A long answer stays visible in full in chat. Its history copy is clipped to
   the API's 2,000-character message limit with a trailing ellipsis.
2. The API creates a request ID and checks request size and service health. It
   validates the bounded conversation as alternating user/assistant messages.
3. The query service runs deterministic preflight checks only for dataset scope
   and unsupported time granularity. A recognized coverage limit returns a
   refusal with its reason before schema retrieval or model generation.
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
   intended field or return a clarification. The planner always receives the
   application outcome with its published labels. Label columns use text-only
   domains within the 12,000-character budget. On a button click the service
   retrieves the current reply and prior user questions, then reserves space
   for the selected column before packing the ranked fields.
5. The provider receives the current question, bounded historical context,
   SQLite dialect, data coverage, compact semantic schema, status semantics,
   allowed operations, and result budget. The manifest supplies the activity
   year and county names. The prompt instructs the planner to use that coverage
   for an unspecified year or geography and to preserve narrower scope from the
   conversation. The current question takes priority over historical context.
   Prompt size and provider context/output budgets are bounded before generation.
   The prompt also asks for a concise plan while preserving every required
   filter, grouping, and denominator.
6. The provider returns a structured query plan, a clarification request, or a
   safe refusal. Query plans include a confidence from 0 to 1. Plans at or below
   0.70 confidence become non-executable clarifications with retrieved field
   suggestions. A planner clarification can instead offer up to three field and
   operation pairs from its schema. A click sends the displayed interpretation,
   its field ID, and the preceding clarification exchange. The same confidence
   gate applies on the next turn. Cutoffs and custom definitions use free text.
7. The validator parses the plan, validates identifiers and operations, checks
   parameters and limits, and returns an inspectable decision. When enabled,
   one repair may address a syntactically valid plan whose SQL fails a
   guardrail. The repaired plan passes through the same full validation again;
   no rejected SQL reaches the executor.
8. The executor runs only validated, parameterized SQL against a read-only
   connection with timeout and result budgets.
9. For a result that fits the answer budget, the model receives the question,
   bound SQL parameters, assumptions, and an ordered layout of the column names,
   cell types, and placeholders. The result cells stay in the app. The app checks
   the returned template for invented quantities, unknown or missing placeholders,
   and result order before inserting the SQLite values and any referenced filters.
10. Empty, truncated, and oversized results use deterministic formatting, as do
    failed or invalid templates. For multirow results the formatter uses a
    4,000-character budget and reports how many rows fit the preview. Executor
    truncation is reported separately. A numeric zero remains distinct from NULL.
11. The UI and evaluation harness display or record the same structured result,
    including the generated SQL and rows needed for verification.

## Guardrails and trust boundaries

The policy permits analytical `SELECT` statements against the curated view and
uses SQLGlot's SQLite AST as the SQL security boundary. It rejects multiple
statements, SQL-smuggling markers/comments, writes and DDL, locking or
mutating reads, unknown tables, columns outside the catalog allowlist, system
catalogs, dangerous file/system/link/sleep/administrative functions, malformed
or oversized SQL, and excessive join or subquery depth. It does not enforce
semantic field preferences or categorical value-domain matching. Standard
SQLite functions are accepted by default; the denylist covers the explicitly
dangerous families.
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
Column allowlisting is enforced, while column-label preferences and categorical
value-domain matching are not hard SQL safety checks; correctness is covered
by the evaluation suite.
The dataset boundary is hard: explicit `activity_year` predicates must select
2024, and explicit `county_name` predicates may select only Los Angeles or Santa
Barbara. The source `county_code` is not exposed in the application view; a
generated query naming it is rejected as an unknown column. Scope predicates
can use equality or `IN` for permitted values and direct `IS NULL` or
`IS NOT NULL` checks. The validator rejects unsupported scope filters before execution.

When validation still fails after any enabled repair, the API returns the last
rejected SQL alongside the guardrail code and message. The UI labels it
“Rejected SQL (not executed).” If validated SQL later fails or times out in
SQLite, the API and UI show the SQL associated with that execution failure
instead.

Prompt instructions are not a security boundary. Parser/policy checks and database read-only permissions are defense in depth. Validation failures should return a safe reason without exposing prompts, secrets, or internal stack traces.

## Service boundaries

- `src/hmda_explorer/data/bootstrap.py`: profile, transform, and build the local
  database; `scripts/bootstrap_hmda_db.py` is its CLI entry point.
- `src/hmda_explorer/data`: dictionary, transformation, bootstrap, and
  validation implementations.
- `src/hmda_explorer/schema.py`: catalog, dictionary metadata, queryable-column
  contract, label-companion boundary, and field metadata.
- `src/hmda_explorer/providers/contract.py`: stable provider request/result,
  error, and interface contracts.
- `src/hmda_explorer/providers/client.py`: LLM provider selection, OpenAI/Ollama
  endpoint payloads, HTTP transport, timeout cleanup, inline transient retries,
  structured-output parsing, repair handling, answer synthesis, and health
  checks. Provider and model selection comes from `.env` settings such as
  `HMDA_PROVIDER` and `HMDA_MODEL`; the default is OpenAI `gpt-6.1-terra`, and
  Ollama remains a selectable local alternative; it is not automatic failover.
  There is no retry-wrapper module;
  each client retries transport and timeout failures directly according to
  `ProviderSettings`.
- `src/hmda_explorer/query/query_plan.py` and
  `src/hmda_explorer/query/prompts.py`: query-plan validation and prompt
  construction, kept with the query pipeline rather than the provider
  connection layer.
- Transient provider failures raise `ProviderTransportError` or
  `ProviderTimeoutError` and are eligible for retry. Invalid JSON/model output
  and invalid structured plans raise `QueryPlanValidationError`. One bounded
  repair for malformed plan output is opt-in through
  `HMDA_PROVIDER_REPAIR_ATTEMPTS=1`; it is disabled by default. Invalid provider
  settings raise `ProviderConfigurationError` and are never retried.
- Provider adapters close their client-side HTTP responses on timeout to
  release local resources. Remote cancellation is not guaranteed.
- OpenAI and Ollama receive the shared prompt and
  `QUERY_PLAN_JSON_SCHEMA` through their structured-output requests. For
  other OpenAI-compatible endpoints, the client omits `choices.uniqueItems`
  from the request because Modal's grammar compiler rejects it. Local validation
  checks the full schema and rejects duplicate clarification choices.
- A separate, single SQL-guardrail repair is opt-in through
  `HMDA_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS=1` and disabled by default. It runs
  only after a structured query plan fails SQL policy validation. The repaired
  plan is checked by the same parser and guardrails before execution. Each
  repair setting permits at most one model correction per request, in addition
  to normal transient transport retries.
- If a provider returns `kind="query"` together with non-empty clarification text,
  the adapter converts that response into a non-executable clarification plan,
  discarding the accompanying SQL and parameters. Other invalid model output
  remains a `QueryPlanValidationError`.
- After verified SQL execution, the same configured provider receives an
  `AnswerRequest` containing the user question, bound parameters, result
  placeholders, and assumptions. The provider returns a plain-text template.
  The formatter validates and fills it locally. `AnswerGenerationError`,
  other provider failures, and invalid templates use the deterministic
  formatter as a fallback.
- `src/hmda_explorer/query`: structured-plan guardrails, read-only executor,
  deterministic answer formatter, provider-grounded answer synthesis,
  preflight checks, and synchronous query orchestration. Hybrid column
  retrieval is implemented in the separate
  `src/hmda_explorer/retrieval/` package; BM25 remains the deterministic
  fallback.
- `src/hmda_explorer/retrieval`: shared schema search-text construction,
  embedding-cache validation, and hybrid column retrieval. The retriever ranks
  fields with FTS5/BM25 plus cached Cohere embeddings, fuses rankings with RRF,
  records low-confidence ambiguity as an advisory signal, and compacts the
  provider schema without changing the full validation catalog. The factory
  builds the runtime retriever from configured settings.
- `src/hmda_explorer/providers/embeddings.py`: Cohere embedding adapter used
  both for runtime query vectors and one-time document-cache generation.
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

The repository-level `scripts/` directory provides stable command entry
points. Bootstrap and validation scripts delegate to reusable implementations
in `src/`; the schema exporter and real-data smoke suite contain
command-specific logic. The API accepts a
question, optional request ID, and at most five complete natural-language
conversation exchanges. It returns the generated SQL, bound parameters,
assumptions, answer, result rows, and execution metadata.

### Adding a provider

For LLM providers, changing the model within an existing provider should
require only configuration, for example changing `HMDA_MODEL` in the local
`.env` file. OpenAI and Ollama share the LLM connection logic in `client.py`.
Adding another LLM provider means adding its endpoint/authentication/response
handling there and adding focused tests; it does not require edits to the
stable contract. Embedding adapters are separate, as in
`providers/embeddings.py`. The LLM client consumes `ProviderRequest` and returns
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

Phases 1–7 are complete; Phase 8 model comparison is current. The application
implements the `src/hmda_explorer` package layout, data transformation,
dictionary manifest, schema contract, SQLite bootstrap and validation,
configuration-driven OpenAI/Ollama selection, SQLGlot guardrails, a read-only
executor, query service, deterministic formatter, FastAPI API, and Streamlit
UI. Runtime schema retrieval uses a committed Cohere cache and falls back to
BM25 when query embedding is unavailable. The real-data smoke suite verifies
the query path against the database; the headless evaluation harness uses the
same service factory as FastAPI. It records retrieval, plans, execution,
formatter output, model templates, and delivered answers for review. The current OpenAI default
and comparison evidence are recorded in [D-045](DECISIONS.MD#d-045--set-gpt-61-terra-as-the-default-openai-model); the tracked baseline and rerun steps are in the [evaluation guide](../evals/README.md).

Update this section when one of these current boundaries changes.

