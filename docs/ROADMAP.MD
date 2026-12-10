# Implementation roadmap

Status: `Foundation in progress`

The roadmap is ordered by dependency. A phase is complete only when its exit criteria are met and the relevant docs are updated. The first application is implemented before evaluation expansion and model optimization, as requested.

## Phase 1 — Data and semantic schema foundation

Status: `Implemented foundation`

- Inspect the CSV and HMDA dictionary.
- Generate a machine-readable dictionary manifest.
- Preserve raw source values and provenance.
- Normalize official HMDA names and add county lookup labels.
- Parse numeric, status, boolean, and range companions.
- Bootstrap and validate the SQLite schema.
- Add focused tests for blanks, `NA`, `Exempt`, numeric strings, ranges, unknown values, aliases, row counts, and schema drift.

Exit criteria: a documented, rerunnable bootstrap creates the expected schema; tests verify the semantic contract; no source dataset or generated database is committed.

## Phase 2 — Query-generation contract and provider

Status: `Partially implemented contract; adapter planned`

- Keep the provider interface small and configuration-driven.
- Implement the initial Ollama/Llama adapter.
- Supply the authoritative semantic schema, data coverage, SQLite dialect, status semantics, examples, and result budget to the provider.
- Require structured output: query plan, clarification, or refusal.
- Add malformed-output and unavailable-provider handling.

Exit criteria: provider tests run without a live model using fixtures, and a live smoke test can produce a structured plan when Ollama is available.

## Phase 3 — Guardrails and read-only execution

Status: `Planned`

- Parse SQL structurally and enforce the approved `SELECT` grammar.
- Allowlist tables, columns, functions, joins, grouping, ordering, and limits.
- Require parameterization for values and reject interpolation of user text.
- Reject writes, DDL, multiple statements, unsafe functions, unknown fields, comments/obfuscation bypasses, malformed SQL, and unbounded results.
- Add timeout, row, cell, and answer-size budgets.
- Execute only validated SQL through a read-only SQLite connection.
- Return safe, actionable rejection reasons.

Exit criteria: adversarial guardrail tests cover each rejection class and valid aggregation/filtering queries execute against a fixture database.

## Phase 4 — Query service and API router

Status: `Planned`

- Orchestrate question intake, provider, validation, execution, and formatting.
- Add request IDs and structured diagnostics.
- Add health checks for API, database, schema, and LLM provider.
- Expose the core query route and stable error response shapes.

Exit criteria: the API can answer, clarify, refuse, and report dependency health without leaking prompts, credentials, or internal traces.

## Phase 5 — Streamlit chat UI

Status: `Planned`

- Build a simple chat experience over the API/query service.
- Show question, answer, result table, generated SQL, and status/limitations.
- Explain range semantics and dataset coverage near the input.
- Handle empty results, invalid requests, unavailable models, and long results.
- Add basic accessibility and readable formatting.

Exit criteria: an evaluator can bootstrap the data, start the services, ask representative questions, and verify the answer from displayed results and SQL.

## Phase 6 — End-to-end hardening

Status: `Planned`

- Test the full path with representative aggregations, groupings, filters, nulls, coded values, ranges, ambiguity, nonexistent fields, and unsupported requests.
- Verify logs and diagnostics are useful but do not contain secrets or unnecessary raw data.
- Document setup, model choice, limitations, demo flow, and known failures.
- Review architecture and decision records against the implementation.

Exit criteria: reproducible local run and a focused test suite pass; README and living docs accurately describe the current release.

## Phase 7 — Evaluation dataset and baseline

Status: `Planned after first app`

- Freeze representative questions with expected query/result semantics, category, difficulty, and edge-case annotations.
- Include aggregations, grouping, filters, null/messy values, ranges, coded labels, ambiguity, nonexistent fields, and unanswerable requests.
- Build a headless harness that records model/configuration, generated SQL, guardrail decision, execution outcome, answer, latency, and correctness.
- Establish a baseline and publish failures, not only aggregate scores.

Exit criteria: the same frozen cases can be run repeatedly and produce a versioned baseline report without requiring the UI.

## Phase 8 — Model comparison

Status: `Planned after baseline`

- Compare open-source models on exactly the same cases and schema version.
- Measure answer correctness, SQL validity, safety/refusal precision, latency, resource use, and operational complexity.
- Keep tuning and evaluation cases separate to avoid leakage.

Exit criteria: model tradeoffs are documented and a replacement is selected only if it improves the agreed metrics without weakening safety.

## Phase 9 — Optional fine-tuning and production follow-up

Status: `Optional`

Fine-tuning is considered only if the baseline demonstrates a repeatable error pattern and enough representative training data exists. Possible follow-up work includes a stronger database permission boundary, authentication, multi-user isolation, caching, production observability, schema migrations, and deployment automation. These are outside the initial demo and require a separate risk and cost review.

## Roadmap maintenance

Update this file when a phase changes status, an exit criterion is met, a dependency or risk changes, or scope is added or removed. Link the relevant decision and test/evaluation evidence rather than relying on an informal status claim.

