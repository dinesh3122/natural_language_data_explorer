# Application architecture

Status: `Foundation implemented; query application planned`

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
        |                         +--> interchangeable LLM provider (Ollama first)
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
2. The query service supplies the provider with the question, SQLite dialect, data coverage, semantic schema, status semantics, allowed operations, and a small approved example set.
3. The provider returns a structured query plan, a clarification request, or a safe refusal. It never executes SQL.
4. The validator parses the plan, validates identifiers and operations, checks parameters and limits, and returns an inspectable decision.
5. The executor runs only validated, parameterized SQL against a read-only connection with timeout and result budgets.
6. The answer formatter summarizes only returned values, includes the result table and SQL, and reports empty results or limitations plainly.
7. The UI and evaluation harness display or record the same structured result.

## Guardrails and trust boundaries

The initial policy permits a narrow `SELECT` subset against the curated view: approved columns, approved joins if later needed, filters, grouping, aggregations, ordering, and bounded `LIMIT` clauses. It rejects multiple statements, comments or obfuscation used to bypass policy, unknown identifiers, writes and DDL, unsafe functions, unbounded results, malformed SQL, and unsupported dialect features.

Prompt instructions are not a security boundary. Parser/policy checks and database read-only permissions are defense in depth. Validation failures should return a safe reason without exposing prompts, secrets, or internal stack traces.

## Service boundaries

- `data/bootstrap`: profile, transform, and build the local database.
- `schema`: catalog, dictionary metadata, and queryable-column contract.
- `llm`: provider interface, configuration, response parsing, and health.
- `query`: prompt construction, structured plan, clarification, and refusal.
- `guardrails`: SQL parsing, allowlists, parameter checks, and budgets.
- `executor`: read-only SQLite access, execution limits, and result shape.
- `api`: health routes and the core query route.
- `ui`: Streamlit chat and transparent result display.
- `evals`: frozen cases, metrics, model configuration, and failure reports.

## Observability and reproducibility

Capture request ID, provider/model configuration, prompt/schema versions, generated SQL, validation decision, execution outcome, latency, and answer or correctness fields needed for evaluation. Avoid raw credentials and unnecessary personal or application-level data in logs. The bootstrap records the source-file hash and transform version so a result can be reproduced.

## Current-state boundary

Implemented: data transformation, dictionary manifest, schema contract, SQLite bootstrap workflow, database validation, provider-neutral contract, and focused tests. Planned: live provider adapter, query orchestration, SQL guardrails, executor, API router, Streamlit UI, and evaluation harness. Update this section whenever one of those boundaries changes.

