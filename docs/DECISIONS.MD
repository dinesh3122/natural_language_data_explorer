# Architecture decisions

This is the decision record for choices that materially affect safety, reproducibility, maintainability, cost, or future migration. New decisions are added rather than silently rewriting history.

## D-001 — Use SQLite for the demo database

Status: `Superseded by D-033` · Date: 2026-12-09

The supplied dataset is a bounded local subset of about 209,000 rows and the take-home needs a reproducible local demo. SQLite avoids unnecessary service setup while providing SQL, indexes, and typed companion columns. Database creation uses a dedicated bootstrap path; query execution uses a separate read-only connection where practical. PostgreSQL remains a production option if concurrency, permissions, or scale require it.

## D-002 — Preserve raw values and expose a semantic layer

Status: `Accepted for dataset-capability checks; status/range clarification rules superseded by D-037` · Date: 2026-12-09

HMDA fields combine numeric values, codes, sentinels, ranges, and blanks. Keep lossless raw values for provenance, then expose normalized fields, nullable numeric companions, status fields, range bounds, and decoded labels. Never turn `NA`, `Exempt`, or not-applicable values into zero. This costs transformation and metadata work but prevents false arithmetic and makes model behavior more inspectable.

## D-003 — Use one curated application-facing view initially

Status: `Accepted` · Date: 2026-12-09

The first model-facing contract is a one-row-per-application semantic view. Raw and normalized tables remain internal to ingestion and audit workflows. This keeps prompt construction and allowlists manageable. Domain-specific or long-form views may be added if evaluation shows that repeated fields such as denial reasons or automated underwriting results need them.

## D-004 — Use an interchangeable LLM provider boundary

Status: `Superseded by D-020` · Date: 2026-12-09

The original implementation started with the locally installed Ollama model
`llama3:latest` to avoid credentials and keep the demo reproducible. Provider
and model selection must be configuration-driven, and evaluation records must
include model settings. The hosted-provider choice is recorded in D-020.

## D-005 — Providers return structured query plans, not results

Status: `Accepted` · Date: 2026-12-09

The provider returns SQL, parameters, intent/assumptions, a clarification request, or a refusal in a versioned structured contract. It never executes SQL or claims that an answer is verified. This keeps provider integration replaceable and leaves safety, execution, and answer synthesis in independently testable components.

## D-006 — Validate SQL before execution

Status: `Accepted` · Date: 2026-12-09

Model output is untrusted. Use SQLGlot with the SQLite dialect and explicit AST policy checks for a narrow read-only grammar, known tables and columns, bound values, and result limits. Reject writes, DDL, multiple statements, unsafe functions, unknown fields, malformed SQL, and bypass attempts. Prompt-only rules and regex-only checks are insufficient. Regex remains acceptable for unrelated data-ingestion parsing, but not as the SQL parser or security boundary. Some valid SQL will be rejected until the grammar is deliberately expanded; that is an acceptable trust tradeoff for the demo.

## D-007 — Implement the end-to-end app before model optimization

Status: `Accepted` · Date: 2026-12-09

Build and smoke-test the application first, then freeze evaluation cases and measure a baseline. Compare models on the same cases before fine-tuning. This prevents optimizing a model against an unstable schema, executor, or answer surface and ensures safety/refusal behavior is measured alongside accuracy.

## D-008 — Keep provenance, versions, and diagnostics explicit

Status: `Accepted` · Date: 2026-12-09

Record source-file hash, transformation version, schema/prompt version, provider/model configuration, validation decision, execution outcome, and latency. Do not log credentials or unnecessary raw data. Reproducibility and debuggability are requirements, not optional production polish.

## D-009 — Treat range interpretation as explicit

Status: `Accepted` · Date: 2026-12-09

For age, DTI, and other range-like fields, preserve the published value and expose bounds/statuses rather than silently selecting a midpoint. A question that requires a particular interpretation must state it, ask for clarification, or explain that the dataset cannot answer it exactly.

## D-010 — Configure model selection and isolate provider adapters

Status: `Superseded by D-030` · Date: 2026-12-09

Model and provider selection are runtime configuration, not changes to the
provider contract. The local `.env` file will provide values such as
`HMDA_PROVIDER=openai` and `HMDA_MODEL=gpt-6.1-sol`. The initial provider
selection function lives in `providers/factory.py`. Each additional provider
must be implemented in its own adapter file under
`src/hmda_explorer/providers/` and implement the stable `LLMProvider`
interface or the shared `StructuredQueryPlanProvider` base when it returns
the standard query-plan JSON. Changing models within an existing provider must
not require a new file or edits to the contract.

Historical implementation note: `providers/factory.py` describes the initial
layout and no longer exists. D-030 records consolidation into
`src/hmda_explorer/providers/client.py`.

## D-011 — Use a shared retry wrapper for provider generation

Status: `Superseded by D-030` · Date: 2026-12-09

Provider generation can fail transiently because of a local service restart,
timeout, rate limit, or server error. Wrap every provider selected by the
factory in `RetryingProvider`, using three retries after the initial attempt
and exponential backoff by default. The policy is configured through
`HMDA_PROVIDER_RETRIES` and `HMDA_PROVIDER_RETRY_BACKOFF_SECONDS`; health
checks remain single-pass. Malformed model output is not considered transient.

This keeps retry behavior consistent across providers and prevents each adapter
from implementing a different policy. SQL validation remains downstream and is
not bypassed by retries.

## D-012 — Separate generation errors from query-plan validation errors

Status: `Accepted` · Date: 2026-12-09

Transient provider failures use `ProviderTransportError` or
`ProviderTimeoutError` and may be retried by the shared retry wrapper.
Malformed JSON/model output and structurally invalid plans use
`QueryPlanValidationError`; invalid settings use
`ProviderConfigurationError`. These are not retried as though the provider
were unavailable. This preserves the distinction between “the provider could
not respond,” “the model responded with invalid output,” and “configuration is
invalid.” A bounded JSON-repair attempt is available only when explicitly
enabled and is disabled by default.

## D-013 — Enforce a versioned JSON Schema at the provider boundary

Status: `Accepted` · Date: 2026-12-09

Use one explicit `QUERY_PLAN_JSON_SCHEMA` for each provider's structured-output
request and for local response validation. Require the six contract fields,
their exact types, and no additional properties. Follow schema validation with
`QueryPlan` semantic validation. A single bounded repair attempt is available
only when `HMDA_PROVIDER_REPAIR_ATTEMPTS=1`; malformed output otherwise fails
immediately.

This improves shape reliability without treating JSON validity as SQL safety.
SQLGlot AST policy checks and the read-only executor remain necessary before
any generated SQL can run.

## D-014 — Enable bounded advanced SELECT constructs

Status: `Accepted` · Date: 2026-12-09

Allow joins, non-recursive CTEs, nested subqueries, grouping, ordering,
aggregations, and window functions in the SQLGlot policy, while keeping explicit
limits on joins, CTEs, nesting depth, window functions, SQL length, rows, and
cells. The default source remains the single curated application view, so joins
are currently self-joins unless another curated source is deliberately added to
the allowlist.

This gives the text-to-SQL agent enough expressive power for realistic HMDA
questions without opening the raw tables or permitting arbitrary SQLite. The
tradeoff is a larger policy surface and more AST tests; each construct must
remain covered by adversarial and fixture execution tests. Recursive CTEs,
implicit cross joins, unsafe functions, writes, and unbounded results remain
disallowed.

Evidence: `src/hmda_explorer/query/guardrails.py`,
`src/hmda_explorer/query/executor.py`, and the focused guardrail/executor tests.

## D-015 — Use a synchronous FastAPI service with deterministic formatting

Status: `Superseded by D-029` · Date: 2026-12-09

Use FastAPI for the local API router and keep the query path synchronous:
question intake, provider generation, SQL validation, SQLite execution, and
answer formatting occur in one request. Inject the provider, schema catalog,
policy, executor, and formatter so the service can be tested without a live
model. Expose the generated SQL and bound parameters because the dataset is
public and query transparency is a core product requirement.

The answer formatter summarizes verified execution results deterministically;
the later D-029 decision adds an optional provider rewrite for readability
without changing the factual boundary. The API includes live and readiness
health checks, but authentication is intentionally out of scope for this local
take-home demo. Async execution, authentication, and background jobs remain
possible future extensions if the deployment context changes.

Evidence: `src/hmda_explorer/query/service.py`,
`src/hmda_explorer/query/answer_formatter.py`,
`src/hmda_explorer/api/router.py`, and the Phase 4 tests.

## D-016 — Keep the Streamlit UI thin and session-only

Status: `Accepted` · Date: 2026-12-09

Use Streamlit as a presentation client over the FastAPI API rather than
accessing the query service or SQLite directly. Configure the API URL through
`HMDA_API_URL`, keep conversation history in Streamlit session state, and show
the answer/result table by default with generated SQL and bound parameters in
expandable sections. Include dataset coverage and service-readiness status in
the interface, with no authentication or persistent history for the local
demo.

This keeps all query execution and safety behavior behind one API boundary and
keeps the UI replaceable. The tradeoff is that the API must be running
separately and the demo does not retain conversations across sessions.

Evidence: `src/hmda_explorer/ui/app.py`,
`src/hmda_explorer/ui/api_client.py`, and the Phase 5 UI tests.

## D-017 — Safely normalize contradictory clarification output

Status: `Accepted` · Date: 2026-12-09

When the provider returns `kind="query"` with non-empty clarification text,
interpret the response as a clarification, discard its SQL and parameters, and
send the clarification back to the user. This handles a model that correctly
recognizes ambiguity but fails to set the structured `kind` field consistently.

The normalization is intentionally narrow and fail-safe: it never executes the
accompanying SQL, does not relax the `QueryPlan` contract generally, and leaves
all other semantic or schema failures as `QueryPlanValidationError`. The
clarification behavior is covered by an Ollama adapter regression test.

## D-018 — Run deterministic preflight before provider generation

Status: `Accepted for dataset-capability checks; status/range rules superseded by D-037 and scope response kind by D-041` · Date: 2026-12-09

Run a narrow, metadata-driven preflight layer before schema retrieval or the
provider. The layer checks the known dataset scope and unsupported month/date
granularity. It returns a structured clarification without calling the provider
or executor when the dataset cannot answer the question as asked. Status terms
and range-average interpretations are left to the provider, which receives the
retrieved field descriptions and can state an assumption or ask for clarification.

Preflight rules are intentionally narrow and versioned. They do not attempt
general natural-language understanding, generate SQL, or replace the full
provider and SQL validation layers. The full schema remains the source of truth;
the preflight layer only prevents avoidable model calls for known dataset
limitations.

Evidence: `src/hmda_explorer/query/preflight.py` and the preflight/query-service
tests.

## D-019 — Retrieve compact schema context while keeping the full catalog authoritative

Status: `Superseded by D-027` · Date: 2026-12-09

Do not send all 220 application-view fields to the model on every request. Build
retrieval documents from the HMDA manifest and rank them with deterministic
SQLite FTS5/BM25 search over official names, descriptions, aliases, published
labels, and companion semantics. When a base field is selected, include its
numeric, status, range, label, or boolean companions as one semantic group.

Lexical retrieval is the default because it is local, inspectable, fast, and
does not require another model. An optional hybrid mode adds cached cosine
similarity from the local `nomic-embed-text:latest` Ollama embedding model for
paraphrases. If embeddings are unavailable, hybrid mode falls back to lexical
retrieval. Retrieval scores include explicit synonym matches, companion
availability, and status wording; low-confidence competing concepts produce a
clarification rather than silently selecting a field.

The retrieved schema controls only model context. The complete catalog remains
the source of truth for SQL column allowlists, field types, companion
relationships, status semantics, and database validation. This separation
prevents retrieval errors from becoming a security boundary. A schema character
budget, Ollama context window, and maximum output budget prevent an oversized
prompt from silently consuming the model context.

Consequences: the model sees less irrelevant context and receives the
mixed-type semantics it needs, but retrieval becomes another observable source
of failure. Retrieval results expose the selected concepts and scoring mode to
the orchestration and test layers; production telemetry can record them without
logging the full prompt. Phase 7 will compare lexical-only and hybrid retrieval
on frozen cases before changing the default.

Evidence: historical implementation in
`src/hmda_explorer/retrieval/schema_retriever.py`; the current implementation is
documented in D-027.

## D-020 — Use OpenAI `gpt-6.1-sol` as the default provider

Status: `Superseded by D-045` · Date: 2026-12-09

Use OpenAI's `gpt-6.1-sol` as the default query-generation model, configured
through `HMDA_PROVIDER=openai`, `HMDA_MODEL=gpt-6.1-sol`, and
`OPENAI_API_KEY`. Keep the Ollama adapter available through
`HMDA_PROVIDER=ollama` as a locally hosted alternative for comparison. The
application does not switch providers automatically after a request fails.

The OpenAI adapter uses the Chat Completions structured-output interface and
passes the same query-plan JSON Schema used by the application contract. The
schema request is non-strict because parameter names are generated dynamically;
local JSON Schema, query-plan, SQLGlot, and parameter validation remain
mandatory. Provider errors, timeout handling, retries, and one-time repair
behavior remain shared with the existing provider contract.

This changes the default operational requirement from a local model to an
OpenAI API key, but provides a stronger initial text-to-SQL model while
preserving provider interchangeability. The dataset remains public and no API
key may be committed.

Evidence: `src/hmda_explorer/providers/openai.py`,
`src/hmda_explorer/providers/contract.py`, `.env.example`, and the OpenAI
provider tests.

Historical implementation note: the OpenAI adapter path in this record was
later consolidated into `src/hmda_explorer/providers/client.py` by D-030.

## D-021 — Expand the safe analytical-function allowlist

Status: `Superseded by D-024` · Date: 2026-12-09

Allow deterministic conditional, null, type, string, date/time, numeric,
aggregate, and analytical-window functions needed for a comprehensive HMDA
explorer. The expanded set includes `CASE`, `IIF`, `IFNULL`, `TYPEOF`,
`REPLACE`, `INSTR`, `LTRIM`, `RTRIM`, `TIME`, `DATETIME`, `JULIANDAY`,
`CEIL`, `FLOOR`, `MOD`, `TOTAL`, `NTILE`, `NTH_VALUE`, `PERCENT_RANK`, and
`CUME_DIST`, in addition to the existing functions.

The policy still rejects functions outside the explicit allowlist, including
file/system access, extension loading, arbitrary user-defined functions, and
nondeterministic functions. Each newly allowed function is covered by SQLGlot
validation tests, and the current SQLite runtime was checked for support.

Evidence: `src/hmda_explorer/query/guardrails.py` and
`tests/test_guardrails.py`.

## D-022 — Show failed SQL as a diagnostic without conflating execution status

Status: `Accepted` · Date: 2026-12-09

When provider-generated SQL fails SQLGlot validation, include the rejected SQL,
guardrail code, and reason in the API error response. The Streamlit UI renders
the SQL in a clearly labeled “Rejected SQL (not executed)” section. When a
validated read-only query fails or times out in SQLite, include its SQL in the
execution error and label it as SQL associated with the failure instead. This
helps users and developers understand failures such as unknown columns,
unparameterized values, and database errors without hiding useful debugging
context.

Rejected statements never reach the executor. Execution failures expose no
database stack trace. Provider prompts, credentials, and internal stack traces
are not included. Provider-output validation failures that do not contain SQL
continue to return only their safe reason.

Evidence: `src/hmda_explorer/query/service.py`,
`src/hmda_explorer/api/router.py`, `src/hmda_explorer/ui/rendering.py`, and
the API/service/UI client tests.

## D-023 — Permit safe SQL constants while parameterizing user values

Status: `Superseded by D-024` · Date: 2026-12-09

Allow numeric literals needed for fixed SQL structure and arithmetic, including
numeric values inside `CASE`, `COALESCE`, `NULLIF`, and percentage expressions.
Allow the SQL constants `NULL`, `TRUE`, and `FALSE`. Continue requiring named
parameters for user-provided strings, dates, categories, and thresholds as a
generation preference. Validate numeric `LIMIT` and `OFFSET` values and enforce
separate policy bounds.

This avoids rejecting valid analytical SQL such as a percentage calculation
while preserving the distinction between fixed query structure and user data.
Table/column allowlists, function allowlists, single-statement enforcement,
read-only restrictions, and comment/write/DDL protections are unchanged. A
deterministic SQL compiler from an intermediate representation remains a
future improvement; the current guardrail does not rewrite generated SQL.

Evidence: `src/hmda_explorer/query/guardrails.py` and
`tests/test_guardrails.py`.

## D-024 — Keep hard SQL safety controls minimal and explicit

Status: `Superseded by D-033` · Date: 2026-12-09

Use SQLGlot to enforce the minimum safety boundary: one SQLite statement, only
`SELECT`/`WITH ... SELECT`, curated table and column allowlists, explicit denial
of dangerous file/system/extension functions, read-only database execution,
and timeout/row/cell/SQL-length budgets. Permit standard SQLite functions and
ordinary string or numeric literals so valid analytical queries are not rejected
for stylistic reasons. Named parameters remain preferred for user-provided
values, but parameterization is not treated as the primary security boundary
for this local read-only demo.

Keep comments rejected as a defense-in-depth measure and retain existing
restrictions on writes, DDL, multiple statements, unknown identifiers, and
unbounded results. A stricter function allowlist remains available as an
explicit policy override, but is no longer the default.

Evidence: `src/hmda_explorer/query/guardrails.py`,
`src/hmda_explorer/query/executor.py`, and `tests/test_guardrails.py`.

## D-025 — Split provider contracts from shared implementation layers

Status: `Superseded by D-030` · Date: 2026-12-09

Keep `contract.py` focused on stable request/result/error/interface types.
Place query-plan schema and parsing in `query_plan.py`, prompts in
`prompts.py`, HTTP transport in `http.py`, the shared structured-generation
lifecycle in `base.py`, retries in `retry.py`, and provider selection in
`factory.py`. Keep `ollama.py` and `openai.py` responsible only for their
API-specific endpoint payloads, authentication, response extraction, usage
mapping, and health checks.

This removes duplicated behavior and keeps the contract module readable. The
tradeoff is more provider modules and import boundaries, so the shared
generation tests must exercise every adapter. Adding a provider still requires
a new adapter file and factory registration, but does not require
reimplementing the shared lifecycle.

Evidence: `src/hmda_explorer/providers/contract.py`,
`src/hmda_explorer/providers/query_plan.py`,
`src/hmda_explorer/providers/prompts.py`,
`src/hmda_explorer/providers/http.py`,
`src/hmda_explorer/providers/base.py`,
`src/hmda_explorer/providers/retry.py`,
`src/hmda_explorer/providers/factory.py`,
`src/hmda_explorer/providers/ollama.py`,
`src/hmda_explorer/providers/openai.py`, and the provider tests.

Historical implementation note: the modules listed above describe the
proposed intermediate layout. D-030 superseded it with the consolidated
`src/hmda_explorer/providers/client.py` implementation.

## D-026 — Use bounded session-only conversational context

Status: `Accepted` · Date: 2026-12-10

Support follow-up questions by sending the last five complete UI exchanges
with each request. The context contains only displayed user questions and
successful or clarification natural-language answers. It excludes SQL,
parameters, result rows, assumptions, provider errors, refusals, and
diagnostics. Streamlit remains the source of session state; the API does not
persist conversations.

The current question is authoritative when it conflicts with history.
Historical context is provided to schema retrieval through prior user
questions and to the provider prompt as explicitly non-authoritative context.
The existing preflight, SQLGlot guardrails, and read-only executor still
process only the newly generated plan.

This enables references such as “what about Santa Barbara?” without adding
server-side session storage or leaking query details back into the prompt. The
tradeoff is a larger prompt and possible ambiguity when a follow-up is too
short; bounded context and clarification behavior limit that risk.

Evidence: `src/hmda_explorer/ui/context.py`,
`src/hmda_explorer/ui/app.py`, `src/hmda_explorer/api/router.py`,
`src/hmda_explorer/query/service.py`, `src/hmda_explorer/providers/contract.py`,
`src/hmda_explorer/query/prompts.py`, and the context/API/service tests.

## D-027 — Use default hybrid individual-column retrieval with a permanent Cohere cache

Status: `Accepted` · Date: 2026-12-10

Retrieve individual application fields rather than grouped concepts. For each
field, verify that the HMDA dictionary supplies a description and that every
categorical field has published labels. Build one searchable text containing
the field's official name and aliases, description, dictionary labels, and up
to three useful observed labels from the two-county 2024 dataset. Use that same
text for SQLite FTS5/BM25 and for semantic document embedding.

Use Cohere `embed-v5.0-pro` through the Python SDK with `CO_API_KEY` from the
environment. Generate 1024-dimensional document vectors once with
`input_type="search_document"` and store them in the committed,
column-addressable CSV `data/hmda_column_embeddings.csv`. At request time,
embed only the current query with `input_type="search_query"`; never regenerate
the document vectors. The cache records the model, dimension, searchable text,
manifest version, and text hash so it is portable and inspectable. Model and
dimension mismatches fail immediately; manifest/text drift is recorded but is
not rejected automatically because the project deliberately treats the cache
as a permanent recoverable artifact. Regeneration is an explicit operator
action.

Fuse BM25 and cosine-semantic rankings with reciprocal rank fusion using
`k=60`, select the top 20 individual fields, and cap the resulting provider
schema at 24,000 characters. If the runtime query-embedding call fails, use
BM25 alone so the local demo remains usable. A missing or malformed permanent
cache is a startup/configuration error. The complete schema catalog remains
authoritative for SQL allowlists and validation; retrieval never grants access
to a field that the catalog does not allow.

Alternatives considered were lexical-only retrieval, local Ollama embeddings,
Vercel Voyage embeddings, and automatic companion-group expansion. Lexical-only
retrieval misses paraphrases; local/Ollama and Voyage would add a different
model dependency than the selected Cohere service; and group expansion can
consume the limited provider context with irrelevant columns. Individual
retrieval is more precise, while the tradeoff is a runtime query-embedding
dependency and the need to maintain a committed cache. The 16,384-token
provider context, 1,024-token output, 48,000-character prompt, and 24,000-
character schema budgets make that tradeoff bounded.

Evidence: `src/hmda_explorer/retrieval/schema_retriever.py`,
`src/hmda_explorer/data/embeddings.py`,
`scripts/generate_hmda_embeddings.py`, `data/hmda_lar_dictionary_2024.json`,
`data/hmda_column_embeddings.csv`, and the retrieval/schema tests.

## D-028 — Query categorical labels, not raw HMDA codes

Status: `Accepted for the model-facing column boundary; domain rejection superseded by D-032` · Date: 2026-12-10

Keep categorical source codes losslessly in `hmda_raw` and
`hmda_normalized`, but remove those base code columns from the
`v_hmda_applications` model-facing view whenever a dictionary `_label`
companion exists. The application queries human-readable label companions or
derived semantic fields such as `derived_ethnicity`. Raw codes remain available
to ingestion, audit, data-quality reporting, and future export workflows, not
to generated user SQL.

Reject attempts to use a hidden raw code column. The provider prompt tells the
model to prefer derived fields for broad questions and label companions for
slot-specific questions. The former dictionary-domain rejection of every
parameter or literal value is superseded by D-032 because it conflated semantic
correctness with SQL safety.

The tradeoff is that exact code-level analysis is no longer available through
the initial text-to-SQL surface. That is acceptable for this user-facing demo:
labels answer the same analytical questions more safely, while the raw and
normalized layers preserve the information for controlled internal workflows.

Evidence: `src/hmda_explorer/schema.py`,
`src/hmda_explorer/data/bootstrap.py`,
`src/hmda_explorer/query/guardrails.py`,
`src/hmda_explorer/query/prompts.py`, and the schema/bootstrap/guardrail
tests.

## D-032 — Keep hard SQL guardrails minimal and enforce the dataset boundary

Status: `Superseded by D-033` · Date: 2026-12-10

Keep the hard SQL boundary focused on properties the application can verify
reliably: one read-only SQL statement, approved views/columns, safe SQLGlot
operations and functions, bounded result/time/query budgets, named-parameter
handling, and rejection of writes, DDL, comments used for bypasses, malformed
SQL, and unknown identifiers. Continue hiding raw HMDA code columns when a
human-readable companion is available.

Do not reject a safe categorical value merely because it is not present in a
dictionary-derived value domain. HMDA dictionaries describe the meaning of
fields, but domain matching can create false negatives for numeric fields,
derived values, evolving code sets, and valid user-supplied parameters. Use
retrieval, prompt guidance, deterministic preflight, and the evaluation suite
to improve semantic correctness instead.

Because this application is intentionally scoped to the supplied dataset, add
a strict scope check for explicit predicates: `activity_year` may only select
2024, while the application-facing `county_name` may only select Los Angeles or
Santa Barbara. The source `county_code` remains ingestion/audit data and is not
exposed in the application view. Only equality and `IN` predicates are accepted
for scope fields; ranges, `LIKE`, negation, and other ambiguous scope
expressions are rejected rather than silently broadening the dataset.

Evidence: `src/hmda_explorer/query/guardrails.py`,
`tests/test_guardrails.py`, and the data-backed smoke suite.

## D-033 — Keep the guardrail boundary limited to the stated threat cases

Status: `Accepted` · Date: 2026-12-10

Refactor the SQL guardrail contract to cover only the requested threat cases:
read-only single-statement execution, locking/mutating reads, unknown tables
and system catalogs, dangerous function families, SQL-smuggling and malformed
or oversized input, join/subquery depth, result-size caps, user-question
validity, and the fixed 2024 Los Angeles/Santa Barbara data scope. Apply the
row cap by rewriting unbounded non-scalar reads. Do not add column allowlists,
raw-code hiding, offset limits, CTE/window limits, or other semantic policies
to this safety layer.

This keeps safety failures explainable and prevents analytical SQL from being
rejected for reasons outside the product's explicit guardrail contract.

Evidence: `src/hmda_explorer/query/guardrails.py`,
`src/hmda_explorer/query/service.py`, and `tests/test_guardrails.py`.

## D-034 — Hide raw source fields from the application query surface

Status: `Accepted` · Date: 2026-12-10

Keep raw source values in `hmda_raw` and `hmda_normalized` for lineage,
validation, and transformation, but expose only derived semantic fields and
typed companions through `v_hmda_applications` and the exported application
schema. This includes numeric, status, range, boolean, label, dataset-scope,
and lookup fields. A raw field such as `interest_rate` is therefore not
model-queryable; numeric comparisons use `interest_rate_numeric` and parsing
or missingness questions use `interest_rate_status`.

This prevents mixed-type source values and sentinel strings from competing
with their typed companions during retrieval or SQL generation.

Evidence: `src/hmda_explorer/schema.py`, `src/hmda_explorer/data/bootstrap.py`,
`data/application_schema.csv`, and the schema/bootstrap tests.

## D-035 — Resolve field ambiguity with structured user choices

Status: `Superseded for default retrieval ambiguity handling by D-037; explicit field selection remains supported` · Date: 2026-12-10

When schema retrieval cannot distinguish among related fields, return stable
field IDs, user-facing labels, and role descriptions as clarification options.
The UI renders those options as buttons and sends the selected ID with the
original question. The service validates the ID against the curated schema and
uses it to build schema context directly, instead of rerunning ambiguous
embedding/lexical retrieval on the user's response.

This keeps embeddings responsible for candidate discovery while making the
final numeric/status/label choice deterministic and auditable.

Evidence: `src/hmda_explorer/retrieval/schema_retriever.py`,
`src/hmda_explorer/query/service.py`, `src/hmda_explorer/api/router.py`,
`src/hmda_explorer/ui/app.py`, and the retrieval/API/service tests.

## D-037 — Prefer model interpretation over routine clarification

Status: `Accepted for interpretation; scope response kind superseded by D-041` · Date: 2026-12-10

Keep deterministic clarification only for dataset capabilities the application
can establish without interpretation: unsupported years, unsupported counties,
and month/date granularity that the annual source cannot answer. Do not stop on
generic status terms such as “missing” or “exempt,” or on range questions such
as average applicant age. The provider receives the retrieved descriptions,
status companions, range bounds, and query guidance so it can select a field,
state an assumption, or ask a targeted clarification when necessary.

Schema retrieval must never block solely because its top candidates are close.
It returns the top individual fields to the provider and records a soft
`ambiguous` signal for diagnostics and future evaluation. The existing explicit
`field_selection` path remains available for a user or UI to override retrieval
when desired, but it is not the default response to ordinary ambiguity.

This reduces unnecessary round trips and lets the model use the complete
question plus field descriptions to resolve common requests. The tradeoff is
that some semantic mistakes move from deterministic preflight into provider
generation and must be measured in the evaluation harness. SQLGlot validation,
read-only execution, identifier allowlists, and strict 2024/county scope
guardrails remain unchanged.

Evidence: `src/hmda_explorer/query/preflight.py`,
`src/hmda_explorer/retrieval/schema_retriever.py`, `tests/test_preflight.py`,
`tests/test_schema_retrieval.py`, and the query-service tests.

## D-038 — Use a 70% provider-confidence gate with structured field choices

Status: `Accepted for gating; choice and override behavior superseded by D-042` · Date: 2026-12-10

Extend the structured query-plan contract with a provider-reported confidence
between 0 and 1. A generated `kind="query"` plan must report confidence above
`0.70` to reach SQL validation and execution. A plan at or below the threshold is
discarded as non-executable and returned as a clarification instead.

When a low-confidence plan or ordinary provider clarification has retrieved
field candidates, return the top candidates with stable IDs, labels, and
descriptions. The Streamlit UI renders them as buttons and resubmits the
original question with the selected field ID. An explicit user field selection
is treated as an override of the confidence gate because the user has supplied
the missing interpretation.

This preserves the lower clarification burden for clear questions while making
uncertainty actionable rather than silently executing a guessed interpretation.
The confidence value is a model-reported signal, not a correctness guarantee;
SQLGlot validation, read-only execution, identifier allowlists, strict dataset
scope, and evaluation remain authoritative.

Evidence: `src/hmda_explorer/query/query_plan.py`,
`src/hmda_explorer/query/prompts.py`, `src/hmda_explorer/query/service.py`,
`src/hmda_explorer/retrieval/schema_retriever.py`, the provider tests, and the
query-service/UI tests.

## D-029 — Use provider-grounded answer synthesis after execution

Status: `Superseded by D-050` · Date: 2026-12-10

Keep deterministic formatting as the factual boundary, then give the same
configured provider an `AnswerRequest` containing the original user question,
the deterministic formatted result, and verified assumptions. Ask for a concise
plain-language answer that explains grouped rows, counts, percentages, and
comparisons without repeating SQL aliases. The answer prompt does not include
SQL for generation and the provider has no authority to execute or alter the
validated query.

Answer synthesis is presentation-only. If the provider is unavailable, times
out, fails configuration, or returns empty output, return the deterministic
summary instead. The client retries only transport and timeout errors. This
preserves a correct, inspectable answer path while improving the readability of
results such as county-by-county aggregates. The UI and API continue to expose
the generated SQL, parameters, rows, and assumptions so the natural-language
answer can be verified.

Alternatives considered were keeping only the deterministic summary, sending
raw result rows to a second model, or allowing the model to regenerate SQL.
The deterministic-only option is less readable; raw rows consume more context
than the bounded summary; and regenerating SQL would blur the trust boundary.

Evidence: `src/hmda_explorer/providers/contract.py`,
`src/hmda_explorer/providers/client.py`,
`src/hmda_explorer/query/prompts.py`,
`src/hmda_explorer/query/service.py`, and the provider/query-service tests.

## D-030 — Consolidate provider connections into one client module

Status: `Accepted` · Date: 2026-12-10

Keep only `providers/contract.py` and `providers/client.py` in the provider
package. The contract contains stable request/result/error/interface types.
The client contains provider selection, OpenAI and Ollama endpoint payloads,
HTTP transport, timeout cleanup, structured-output parsing, answer synthesis,
health checks, and inline retries. Query-plan validation and prompt construction
belong in `query/query_plan.py` and `query/prompts.py` because they describe the
query pipeline rather than a network connection.

Retries remain client behavior rather than a wrapper object: each transient
transport or timeout failure is retried up to the configured limit with
exponential backoff, while malformed model output and configuration errors fail
without retry. This reduces indirection and keeps the provider boundary easy to
trace. The tradeoff is that adding a provider requires editing the consolidated
client branch and its tests, but it avoids a proliferation of nearly identical
adapter, transport, factory, and retry modules for this small application.

Evidence: `src/hmda_explorer/providers/contract.py`,
`src/hmda_explorer/providers/client.py`,
`src/hmda_explorer/query/query_plan.py`,
`src/hmda_explorer/query/prompts.py`, and the provider tests.

## D-031 — Close Phase 6 with a real-data smoke suite and redacted diagnostics

Status: `Accepted` · Date: 2026-12-10

Use the tracked two-county 2024 HMDA database for a repeatable smoke suite after
bootstrap and validation. Freeze representative expected results for county
aggregations, numeric averages, categorical label filters, derived semantic
fields, mixed-type statuses, range statuses, deterministic clarifications, and
unknown-column rejection. Use a static provider plan fixture so the smoke test
checks the query pipeline without making a live model dependency part of the
release gate.

Keep API provider errors generic so timeout and transport details cannot expose
prompts, credentials, or raw provider responses. Preserve rejected SQL only
when it is an explicit guardrail diagnostic; it is labeled as rejected/not
executed and remains necessary for debugging generated SQL. Full database
validation must also compare every raw source value and report unknown HMDA
codes as warnings rather than silently treating them as known labels.

Evidence: `scripts/smoke_test_hmda.py`, `scripts/validate_hmda_db.py`,
`src/hmda_explorer/api/router.py`, `tests/test_api_router.py`, and the Phase 6
validation and smoke runs.

## D-036 — Describe each application column by its SQL use

Status: `Accepted` · Date: 2026-12-10

Start each retrieval document with the column description from the application
catalog. Describe reporting states, numeric measures and units, decoded text
categories, lower and upper endpoints, open-ended ranges, and yes/no flags
according to what users can query. Include HMDA source definitions for numeric
and decoded-label companions and example values for categorical fields. The
provider prompt and clarification choices use the same catalog description.

Sharing a base-field description across companions emphasizes the subject at
the expense of the column's intended use. A role-specific description keeps
one document per column and gives lexical retrieval, semantic retrieval, and
SQL generation the same account of the stored values. A description change
requires regenerating the committed Cohere vectors so the text and vectors
describe the same columns.

Apply D-034 using the manifest's source field names. This keeps the raw
categorical codes `lien_status` and `hoepa_status` out of retrieval and the
application view even though their names end in `_status`.

See the [schema catalog](../src/hmda_explorer/schema.py),
[retrieval implementation](../src/hmda_explorer/retrieval/schema_retriever.py),
[embedding cache](../data/hmda_column_embeddings.csv), and
[cache tests](../tests/test_embeddings.py).

## D-039 — Score unanswerable questions and resolvable ambiguity separately

Status: `Accepted` · Date: 2026-12-10

The frozen benchmark expects a refusal when the original request exceeds dataset coverage or allowed operations. It expects a targeted clarification when the user can supply a missing interpretation. Count first-turn routing and second-turn completion separately so that a blanket clarification strategy cannot pass the negative cases. Freeze numerical reference answers against the source snapshot and measure coverage using the columns read by the 60 positive references. See the [benchmark scoring guide](../evals/README.md).

## D-040 — Score executed results and answer synthesis separately

Status: `Accepted` · Date: 2026-12-10

Run each root question once through the production service with its normal provider retries. Preserve the actual first reply for clarification follow-ups. Record the exact formatter text, model assumptions, returned table and delivered prose. Grade the SQL interpretation, formatter coverage and groundedness of the rewrite separately. A model can correctly summarize the three rows it received while the user asked for every group. The full table earns separate credit in that case. Review supporting counts, rounding and alternative presentations against the frozen references. The reviewed artifacts stay outside the planner. See the [scoring guide](../evals/README.md) and the tracked baseline journal/config/review under `evals/results/v1-baseline/`.

## D-041 — Supply dataset coverage to planning and complete short tables to synthesis

Status: `Accepted for planning and formatting; synthesis inputs superseded by D-050` · Date: 2026-12-10

The first live baseline exposed five preflight routing errors and seven incomplete breakdowns. A known coverage limit now earns a refusal. The planner receives the activity year and counties from the manifest and uses them as defaults when the user leaves scope open. SQL returns data rows, including an empty result when appropriate. A direct null check on a scope column can run because it introduces no year or county value.

The formatter budgets multirow output by text length. Short tables fit in full, while longer tables identify how many returned rows appear in the preview. Only rows support claims about observed values. The answer writer may use planner assumptions to explain a calculation. These choices retain the existing retrieval and synthesis paths. The original report is in commit `afa6fe1`. See the [query lifecycle](ARCHITECTURE.MD#query-lifecycle) and the scoring guide.

## D-042 — Reserve outcome context and carry selected calculations across turns

Status: `Accepted` · Date: 2026-12-10

The preceding run lost the outcome column on two answerable questions and one follow-up. The prompt now reserves space for `action_taken_label` and sends the published text values of label columns. The search documents and full catalog retain their metadata. Packing uses the existing schema budget.

Clarifications request the missing components of the metric and population. For field choices, the planner may offer up to three field and operation pairs. The service checks the fields against the schema it supplied and renders the button labels from the pairs. A choice carries the displayed calculation into the next request as the user's reply. Retrieval combines it with the prior questions and pins the chosen field. This costs a retrieval call on a click and preserves access to the fields needed for earlier filters. A click is subject to the normal confidence and SQL checks.

## D-043 — Validate clarification-choice uniqueness locally for compatible endpoints

Status: `Accepted` · Date: 2026-12-10

For the Modal-hosted OpenAI-compatible endpoint, omit `uniqueItems` from the
structured-output request because its grammar compiler rejects the keyword
with HTTP 400. The completed plan still passes the full local application
schema, which rejects duplicate choices before execution or display. This
preserves one planner and validation contract across compatible endpoints.
See the provider adapter and its focused tests.

## D-044 — Keep plan-format repair and SQL-guardrail repair separately bounded

Status: `Superseded by D-048` · Date: 2026-12-10

A malformed plan and a structured plan with rejected SQL fail at different validation stages, so each has its own opt-in setting. `HMDA_PROVIDER_REPAIR_ATTEMPTS=1` allows one correction for invalid planner JSON or plan-schema output. `HMDA_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS=1` allows one correction after SQL guardrail rejection. Both default to zero and allow at most one correction per request. A repaired plan must pass the complete local parser, schema, and SQL-policy checks; SQL rejected before or after repair is never executed. Normal transient transport retries remain separate. This gives the Mini pilot a way to measure whether either extra model call improves accuracy without silently changing the default runtime behavior. D-048 records the current settings and rationale.

The planner prompt requests a concise plan while retaining required filters, groupings, and denominators. The pilot can cap output at 1,200 tokens; the application default remains 1,024. Prompt improvements for ambiguity do not guarantee safer routing, so deterministic checks require a separate decision. See the provider configuration, query service, and prompt implementation in `src/hmda_explorer/config.py`, `src/hmda_explorer/providers/client.py`, `src/hmda_explorer/query/service.py`, and `src/hmda_explorer/query/prompts.py`.

## D-045 — Set GPT-6.1 Terra as the default OpenAI model

Status: `Accepted` · Date: 2026-12-10

The matched OpenAI comparison showed GPT-6.1 Terra scoring 79/80 correct first responses and 10/10 correct scripted follow-ups, with 59/60 query answers judged semantically correct and no unexpected execution on refusal or clarification cases. Its median turn latency was 4.8 seconds and the estimated cost was $0.394–$0.465 per pass. The prior Sol baseline scored 80/80 and 10/10 but came from a different run configuration, so the scores are directional rather than a controlled head-to-head result.

Set `gpt-6.1-terra` as the default model in runtime configuration, the example environment, and the local `.env`. Keep `HMDA_MODEL` configurable and retain the Ollama provider. The matched Terra run's one first-turn miss was Q59, where the model included “both male and female” responses when asked for the published Female label. This selection favors Terra's strong reviewed accuracy and lower measured latency while accepting that known miss and the limits of comparing runs with different configurations.

Evidence: the matched Terra evaluation (79/80 correct first responses, 10/10 correct follow-ups, and 4.8-second median turn latency), recorded locally as `evals/results/openai-gpt-6.1-terra-matched/`; `src/hmda_explorer/config.py`, `.env.example`, and the provider-configuration test. The comparison run is ignored and is not part of the tracked baseline.

## D-046 — Keep generated benchmark reports local except the reviewed baseline

Status: `Accepted` · Date: 2026-12-11

Ignore generated Markdown reports under `evals/results/` by default. Keep the reviewed `v1-baseline/report.md` tracked with its case journal, run configuration, and review. Per-run reports can be rebuilt from their journals and review files; comparison summaries that require manual synthesis remain local.

This keeps the reviewed production baseline together with the evidence needed to audit and reproduce it, while generated model-comparison reports remain local and rebuildable.

## D-047 — Share companion-column definitions across schema consumers

Status: `Accepted` · Date: 2026-12-11

Derive typed companion-column descriptors from the manifest's `companion_scope` and use them for normalized-table columns and prompt-schema metadata. Keep prompt wording in a dedicated builder module, and keep table/view names in the schema contract for bootstrap, database validation, schema checks, and SQL guardrails to share.

This removes repeated column-layout definitions while keeping the dictionary manifest authoritative for field meanings and published codes. The tradeoff is a small internal descriptor API and explicit role-based prompt formatting; adding a companion role requires its descriptor and prompt description to be updated together.

Evidence: `src/hmda_explorer/schema.py`, `src/hmda_explorer/schema_prompt.py`, and the schema, bootstrap, validation, guardrail, and retrieval tests.

## D-048 — Keep planner repairs separately bounded

Status: `Accepted` · Date: 2026-12-11

Malformed planner output and SQL rejected by guardrails fail at different validation stages, so they use separate opt-in settings. `HMDA_PROVIDER_REPAIR_ATTEMPTS=1` permits one correction for invalid JSON or plan-schema output. `HMDA_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS=1` permits one correction after SQL guardrail rejection. Both default to zero. Every repaired plan must pass the complete parser and SQL policy checks; rejected SQL is never executed. Normal transient transport retries remain separate. The Mini pilot may enable either repair and measure its effect without changing default runtime behavior.

The planner prompt requests concise output while preserving required filters, groupings, and denominators. The comparison pilot can use a 1,200-token cap; the application default remains 1,024. Prompt improvements may encourage clarification but do not guarantee safer routing.

## D-049 — Ignore generated benchmark runs except the reviewed baseline

Status: `Accepted` · Date: 2026-12-11

Ignore local benchmark run directories under `evals/results/` so journals,
configuration snapshots, reviews, and generated reports from comparison runs
do not appear as commit candidates. Keep the reviewed `v1-baseline/` report,
journal, configuration, and review tracked. This leaves the baseline auditable
from a clean checkout while keeping unreviewed or machine-specific runs local.
This extends D-046, which ignored generated Markdown reports but left other
per-run artifacts visible as untracked files.
The tradeoff is that comparison output must be retained locally if it is needed
later; use a new output directory for each live run and explicitly promote a
reviewed run only when its artifacts should become part of the repository.

## D-050 — Fill answer templates with SQLite values in the app

Status: `Accepted` · Date: 2026-12-11

Give the answer model the question, bound SQL filters, assumptions, and a
layout describing the returned columns and row order. Keep the result values
in the app. Require a placeholder for each result cell and fill the accepted
template locally using the executed SQLite rows. Placeholders for bound
filters let the model mention a year, cutoff, or other scope accurately.

Sending a completed summary to the model lets it rewrite counts or transpose
group values. The template preserves the model's ability to describe the
requested metric while keeping number rendering deterministic. The model
cannot compare hidden values, so an answer requiring a comparison should
use the ordering or calculated fields produced by SQL. Empty, truncated, or
oversized results and invalid templates use the deterministic formatter.

See the [query lifecycle](ARCHITECTURE.MD#query-lifecycle) and
[formatter tests](../tests/test_answer_formatter.py).

## Recording future decisions

Add a dated entry when changing a storage layer, semantic contract, provider protocol, guardrail policy, evaluation metric, or production boundary. Include context, decision, alternatives, consequences, and the code/tests that make the decision current. Mark an old entry `Superseded` and link the replacing entry when a decision changes.

