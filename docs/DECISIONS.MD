# Architecture decisions

This is the decision record for choices that materially affect safety, reproducibility, maintainability, cost, or future migration. New decisions are added rather than silently rewriting history.

## D-001 — Use SQLite for the demo database

Status: `Accepted` · Date: 2026-12-09

The supplied dataset is a bounded local subset of about 209,000 rows and the take-home needs a reproducible local demo. SQLite avoids unnecessary service setup while providing SQL, indexes, and typed companion columns. Database creation uses a dedicated bootstrap path; query execution uses a separate read-only connection where practical. PostgreSQL remains a production option if concurrency, permissions, or scale require it.

## D-002 — Preserve raw values and expose a semantic layer

Status: `Accepted` · Date: 2026-12-09

HMDA fields combine numeric values, codes, sentinels, ranges, and blanks. Keep lossless raw values for provenance, then expose normalized fields, nullable numeric companions, status fields, range bounds, and decoded labels. Never turn `NA`, `Exempt`, or not-applicable values into zero. This costs transformation and metadata work but prevents false arithmetic and makes model behavior more inspectable.

## D-003 — Use one curated application-facing view initially

Status: `Accepted` · Date: 2026-12-09

The first model-facing contract is a one-row-per-application semantic view. Raw and normalized tables remain internal to ingestion and audit workflows. This keeps prompt construction and allowlists manageable. Domain-specific or long-form views may be added if evaluation shows that repeated fields such as denial reasons or automated underwriting results need them.

## D-004 — Use an interchangeable LLM provider boundary

Status: `Accepted` · Date: 2026-12-09

Start with the locally installed Ollama model `llama3:latest` to avoid credentials and keep the demo reproducible. Provider and model selection must be configuration-driven, and evaluation records must include model settings. A hosted or smaller model can be compared later without changing the data, validation, or execution pipeline.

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

Status: `Accepted` · Date: 2026-12-09

Model and provider selection are runtime configuration, not changes to the
provider contract. The local `.env` file will provide values such as
`HMDA_PROVIDER=ollama` and `HMDA_MODEL=llama3:latest`. The initial provider
selection function may live alongside the contract to keep the small demo
compact. Each additional provider must be implemented in its own adapter file
under `src/hmda_explorer/providers/` and implement the stable `LLMProvider`
interface. Changing models within an existing provider must not require a new
file or edits to the contract.

## D-011 — Use a shared retry wrapper for provider generation

Status: `Accepted` · Date: 2026-12-09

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

Use one explicit `QUERY_PLAN_JSON_SCHEMA` for Ollama's structured-output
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

Status: `Accepted` · Date: 2026-12-09

Use FastAPI for the local API router and keep the query path synchronous:
question intake, provider generation, SQL validation, SQLite execution, and
answer formatting occur in one request. Inject the provider, schema catalog,
policy, executor, and formatter so the service can be tested without a live
model. Expose the generated SQL and bound parameters because the dataset is
public and query transparency is a core product requirement.

The answer formatter summarizes verified execution results deterministically;
it does not make a second model call or invent facts. The API includes live and
readiness health checks, but authentication is intentionally out of scope for
this local take-home demo. Async execution, authentication, and background jobs
remain possible future extensions if the deployment context changes.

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

Status: `Accepted` · Date: 2026-12-09

Run a narrow, metadata-driven preflight layer before schema retrieval or Ollama.
The layer checks the known dataset scope, unsupported month/date granularity,
ambiguous field-specific statuses such as “exempt,” and range-average
interpretations. It returns a structured clarification without calling the
provider or executor when the question cannot be safely interpreted.

Preflight rules are intentionally conservative and versioned. They do not
attempt general natural-language understanding, generate SQL, or replace the
full provider and SQL validation layers. The full schema remains the source of
truth; the preflight layer only prevents avoidable model calls and clarifies
known dataset limitations.

Evidence: `src/hmda_explorer/query/preflight.py`,
`src/hmda_explorer/query/preflight_rules.py`, and the preflight/query-service
tests.

## Recording future decisions

Add a dated entry when changing a storage layer, semantic contract, provider protocol, guardrail policy, evaluation metric, or production boundary. Include context, decision, alternatives, consequences, and the code/tests that make the decision current. Mark an old entry `Superseded` and link the replacing entry when a decision changes.

