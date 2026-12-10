# Application architecture

Status: `Phase 5 complete — Phase 6 end-to-end hardening next`

The data foundation, provider-neutral query-plan contract, Ollama adapter for
`llama3:latest`, explicit provider-output JSON Schema, SQLGlot guardrails, and
the read-only SQLite executor are implemented. Query orchestration, API, and
deterministic answer formatting, and Streamlit UI are implemented. Evaluation
remains planned. The Streamlit UI is implemented as a thin HTTP client over
the FastAPI boundary.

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
Query service: question -> structured plan
        |                         |
        |                         +--> interchangeable LLM provider (Ollama `llama3:latest` first)
        v
SQL validator / policy engine <--- schema catalog + HMDA metadata
        |
        v
Read-only executor --> SQLite semantic view
        |
        v
Answer/result formatter --> answer + table + SQL + safe diagnostics

Bootstrap: CSV -> raw table -> normalized table -> application view + metadata
Evaluation: frozen cases -> same query service, validator, executor, formatter
```

## Current data foundation

The repository currently contains the bootstrap and transformation foundation, schema contract, dictionary-generation workflow, provider-neutral contract, and tests for those pieces. The intended database layers are:

- `hmda_raw`: lossless source values, source-row number, input-file hash, and transformation version;
- `hmda_normalized`: official HMDA names, typed companions, decoded labels, and dataset-scoped lookups; and
- `v_hmda_applications`: the curated one-row-per-application query surface.

The application should expose the semantic view to the model rather than the raw table. The raw and normalized objects remain available to bootstrap, validation, and audit workflows, not to unrestricted user SQL.

The schema catalog is generated from the machine-readable HMDA dictionary and transformation rules. It must be supplied to both prompt construction and SQL validation so that the model-facing contract and executable allowlist cannot drift silently.

## Semantic modeling strategy

Preserve every source value, then add explicit companions for fields whose meaning cannot be represented safely by one SQLite type:

- nullable numeric columns for arithmetic;
- status columns for numeric, range, missing, exempt, and not-applicable states;
- lower/upper bounds and an open-ended flag for ranges; and
- decoded label columns for published codes.

This is preferable to one generic schema query because it makes the important distinctions visible to both the model and the validator. If the first wide view becomes difficult to use, the next options are a documented metadata catalog, domain-specific views, or long-form code/value tables for repeated fields. Those are extensions, not reasons to expose raw mixed-type columns.

## Query lifecycle

1. The API creates a request ID and checks request size and service health.
2. The query service runs deterministic preflight checks for dataset scope,
   unsupported time granularity, ambiguous status terms, and range semantics.
   A clarification response stops the request before the provider is called.
3. The query service supplies the provider with the question, SQLite dialect,
   data coverage, semantic schema, status semantics, allowed operations, and a
   small approved example set.
4. The provider returns a structured query plan, a clarification request, or a
   safe refusal. It never executes SQL.
5. The validator parses the plan, validates identifiers and operations, checks
   parameters and limits, and returns an inspectable decision.
6. The executor runs only validated, parameterized SQL against a read-only
   connection with timeout and result budgets.
7. The answer formatter summarizes only returned values, includes the result
   table and SQL, and reports empty results or limitations plainly.
8. The UI and evaluation harness display or record the same structured result.

## Guardrails and trust boundaries

The initial policy permits a bounded `SELECT` subset against the curated view:
approved columns, parameterized filters, grouping, aggregations, ordering,
bounded `LIMIT` clauses, and explicitly enabled joins, non-recursive CTEs,
subqueries, and window functions. SQLGlot parses SQL using the SQLite dialect
and the policy inspects the resulting AST; regex is not used as the SQL parser
or security boundary. The policy rejects multiple statements, comments or
obfuscation used to bypass policy, unknown identifiers, writes and DDL, unsafe
functions, unbounded results, malformed SQL, and unsupported dialect features.
The default allowlist contains the curated application view; the policy is
configurable so additional curated sources can be added deliberately later.

Prompt instructions are not a security boundary. Parser/policy checks and database read-only permissions are defense in depth. Validation failures should return a safe reason without exposing prompts, secrets, or internal stack traces.

## Service boundaries

- `data/bootstrap`: profile, transform, and build the local database.
- `src/hmda_explorer/data`: dictionary, transformation, bootstrap, and
  validation implementations.
- `src/hmda_explorer/schema.py`: catalog, dictionary metadata, and
  queryable-column contract.
- `src/hmda_explorer/providers`: provider interface, configuration, response
  parsing, and health, including the Ollama adapter. Provider and model
  selection comes from `.env` settings such as `HMDA_PROVIDER` and
  `HMDA_MODEL`. The initial provider-selection function lives alongside the
  contract in `providers/contract.py`; it is not part of the stable interface.
  The selector wraps every adapter in `RetryingProvider`, which performs three
  retries after the initial generation attempt by default. Health checks remain
  single-pass so dependency outages are reported promptly.
- Transient provider failures raise `ProviderTransportError` or
  `ProviderTimeoutError` and are eligible for retry. Invalid JSON/model output
  and invalid structured plans raise `QueryPlanValidationError`; both are
  surfaced without retrying deterministic output failures. Invalid provider
  settings raise `ProviderConfigurationError` and are never retried.
- The Ollama adapter explicitly closes its HTTP response on timeout so the
  client-side timeout aborts the in-flight generation instead of leaving the
  request running after the API returns an error.
- Ollama receives `QUERY_PLAN_JSON_SCHEMA` through its structured-output
  request. A single bounded repair attempt is opt-in through
  `HMDA_PROVIDER_REPAIR_ATTEMPTS=1` and disabled by default.
- If Ollama returns `kind="query"` together with non-empty clarification text,
  the adapter converts that response into a non-executable clarification plan,
  discarding the accompanying SQL and parameters. Other invalid model output
  remains a `QueryPlanValidationError`.
- `src/hmda_explorer/query`: structured-plan guardrails, read-only executor,
  deterministic answer formatter, preflight checks, and synchronous query
  service are implemented. Hybrid schema retrieval remains planned.
- `src/hmda_explorer/api`: FastAPI liveness/readiness routes and the core query
  route are implemented. Authentication is intentionally out of scope for the
  local demo.
- `src/hmda_explorer/ui`: Streamlit chat client, rendering helpers, session-only
  conversation state, readiness display, and transparent result display.
- `evals`: frozen cases, metrics, model configuration, and failure reports.

The repository-level `scripts/` directory contains thin CLI wrappers so the
existing bootstrap and validation commands remain stable. The API accepts a
question and optional request ID, then returns the generated SQL, bound
parameters, assumptions, answer, result rows, and execution metadata.

### Adding a provider

Model changes within an existing provider should require only configuration,
for example changing `HMDA_MODEL=llama3:latest` in the local `.env` file. A new
provider requires a new adapter module under `src/hmda_explorer/providers/`
that implements `LLMProvider`, including `generate()` and `health()`. The
adapter must consume `ProviderRequest` and return `ProviderResult`; it must not
execute SQL. The provider-selection mapping and focused adapter tests must also
be updated, while the stable contract and query service should remain unchanged.

## Observability and reproducibility

Capture request ID, provider/model configuration, prompt/schema versions, generated SQL, validation decision, execution outcome, latency, and answer or correctness fields needed for evaluation. Avoid raw credentials and unnecessary personal or application-level data in logs. The bootstrap records the source-file hash and transform version so a result can be reproduced.

## Current-state boundary

Current phase: Phase 5 is complete; Phase 6 is next. Implemented:
the `src/hmda_explorer` package layout, data transformation, dictionary
manifest, schema contract, SQLite bootstrap workflow, database validation,
provider selection, `.env` configuration, Ollama `llama3:latest` adapter,
explicit provider-output JSON Schema, SQLGlot AST policy checks, a read-only
SQLite executor, query service, deterministic answer formatter, FastAPI router,
Streamlit UI, CLI wrappers, and focused tests. The live smoke test confirms
structured output but also demonstrates that model SQL is untrusted: the
observed plan referenced an unknown table and omitted parameters. The next
boundary is end-to-end hardening, followed by the evaluation harness. Update
this section whenever one of those boundaries changes.

