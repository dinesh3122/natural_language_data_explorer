# HMDA natural-language data explorer

## Current status

The SQLite data foundation, provider-neutral query-plan contract, consolidated
provider client for OpenAI `gpt-6.1-sol` and Ollama fallback, explicit
provider-output JSON Schema, SQLGlot guardrails, and read-only executor are implemented.
Provider/model selection is configuration-driven via `.env`; copy
`.env.example` to `.env` to override the defaults. The query service,
deterministic answer formatter, FastAPI API, and Streamlit UI are implemented.
Phase 6 end-to-end hardening is complete: deterministic
preflight, hybrid column retrieval, provider prompt budgets, full database
validation, data-backed smoke tests, and diagnostic redaction are verified.
Phase 7 evaluated the production query service on 80 frozen questions. In one live pass, 61 first responses passed review. Among 60 answerable questions, SQLite produced 54 semantically correct results and the final prose fully answered 47. See the [baseline report](evals/results/v1-baseline/report.md) and [headless rerun instructions](evals/README.md).

SQL guardrails are intentionally limited to read-only statement safety, table
and catalog boundaries, dangerous functions, malformed/smuggled input, join
and subquery depth, result caps, and the fixed 2024 Los Angeles/Santa Barbara
scope. Unbounded non-aggregate reads receive the configured row limit.

The supplied public CSV contains 208,881 2024 applications from Los Angeles
and Santa Barbara counties. It is tracked as a project input at:

```text
data/county_06037-06083.csv
```

## Source layout

Reusable application code lives under `src/hmda_explorer/`:

- `data/`: dictionary generation, transformation, SQLite bootstrap, and
  validation.
- `schema.py` and `schema_prompt.py`: the manifest-derived schema contract,
  typed companion-column descriptors, and prompt metadata builder.
- `providers/`: the stable provider contract and the consolidated provider
  client. The client owns endpoint calls, timeout handling, inline retries,
  provider selection, query-plan generation, and answer synthesis.
- `query/`: SQLGlot guardrails, read-only executor, query service, answer
  formatter, query-plan schema/parsing, prompts, deterministic preflight, and
  column-level FTS5/BM25 plus Cohere embedding retrieval.
- `api/`: FastAPI query and health routes. `ui/`: Streamlit chat client and
  rendering helpers.

The files in `scripts/` are thin command-line wrappers around the `src`
package. The answer formatter deterministically summarizes only verified
SQLite results. After execution, the consolidated provider client receives the
original question plus that verified summary and rewrites it into a concise
natural-language answer; if synthesis fails, the deterministic summary is
returned.

For direct imports from the `src` package, install the project in editable
mode once:

```bash
python3 -m pip install -e .
```

Provider/model selection is configuration-only:

```bash
cp .env.example .env
# Set OPENAI_API_KEY and edit HMDA_PROVIDER or HMDA_MODEL in .env; no
# provider-contract code changes are needed to switch models.
```

Schema retrieval is hybrid by default. It ranks individual application fields
with SQLite FTS5/BM25 and Cohere `embed-v5.0-pro`, fusing the rankings with
reciprocal rank fusion (`k=60`) and sending the top 20 fields to the provider.
The permanent document vectors are committed in
`data/hmda_column_embeddings.csv`; runtime requests make only one query-vector
call to Cohere. If that call is unavailable, retrieval falls back to BM25.
The SQLite application view still exposes the full catalog when the model
receives compact schema context.

Refresh the cache after a change to retrieval descriptions or the application
schema using `CO_API_KEY` in `.env`:

```bash
python3 scripts/generate_hmda_embeddings.py
```

The script reads the tracked CSV and dictionary JSON and writes one searchable
description and vector per application column. Numeric descriptions explain
units and arithmetic. Status descriptions explain reporting states such as
`missing`, `exempt`, and `dictionary_value`. Categorical descriptions include
published labels and up to three observed labels. Range endpoints, open-ended
flags, and yes/no flags each have their own descriptions. The same column
descriptions appear in the schema supplied to the SQL-generation model.

The provider prompt is bounded with `HMDA_PROVIDER_MAX_PROMPT_CHARS`, while
providers receive `HMDA_PROVIDER_CONTEXT_TOKENS` and
`HMDA_PROVIDER_MAX_OUTPUT_TOKENS`. The defaults are 48,000 prompt characters,
16,384 context tokens, and 1,024 output tokens. Schema context is separately
bounded at 12,000 characters. The planner is prompted to keep its plan concise
while preserving the requested filters, groups, and denominators. The model
comparison pilot can set the output cap to 1,200 tokens.

## Build the SQLite database

From `take_home/`, run:

```bash
python3 scripts/bootstrap_hmda_db.py
```

Rerun bootstrap for databases built before the column-description refresh so
the SQLite view matches the current catalog and embedding cache.

The dictionary JSON is tracked. Run `python3 scripts/generate_hmda_dictionary.py`
only when intentionally refreshing it from a locally supplied HMDA PDF; that
source PDF is not part of the repository.

Regenerate the evaluation-facing schema export after an intentional dictionary
or application-view change:

```bash
python3 scripts/export_application_schema.py
```

This creates the ignored local file `data/hmda_2024.sqlite3` with:

- `hmda_raw`: exact source headers and values stored as text.
- `hmda_normalized`: official HMDA names, typed companions, statuses, bounds,
  labels, and `county_name`.
- `v_hmda_applications`: one curated application-facing view containing
  derived semantic fields and typed companions (`*_numeric`, `*_status`,
  ranges, booleans, and labels). Raw source values remain in the raw and
  normalized tables for lineage and validation but are not exposed to
  generated SQL.
- `src/hmda_explorer/schema.py`: loads the JSON dictionary as the application
  schema contract and validates the SQLite view before it is queried.
- `src/hmda_explorer/providers/contract.py`: stable request, result, error,
  and provider interface contracts.
- `src/hmda_explorer/providers/client.py`: OpenAI/Ollama client, endpoint
  transport, inline retries, provider selection, structured JSON generation,
  and grounded answer synthesis. It returns plans and answers but never
  executes SQL.
- `src/hmda_explorer/query/query_plan.py`: JSON Schema, query-plan model, and
  model-output parsing.
- `src/hmda_explorer/query/prompts.py`: shared generation, repair, and answer
  prompts.
- `data/application_schema.csv`: one row per application-facing queryable
  column, including descriptions, labels, companions, and query guidance for
  building the evaluation dataset.

Validated query plans are checked with SQLGlot before execution. The policy
allows bounded read-only `SELECT` queries, including joins, non-recursive CTEs,
subqueries, and window functions, and rejects unsafe statements, identifiers,
dangerous functions, comments, and unbounded results. Ordinary SQLite literals
and functions are accepted subject to execution safety. The executor uses a
read-only SQLite connection and enforces timeout, row, cell, and truncation
budgets.

## Run the API

After installing the project in editable mode, setting `OPENAI_API_KEY` in
`.env`, and bootstrapping the database:

```bash
uvicorn hmda_explorer.api.router:app --reload
```

The API exposes `GET /health/live`, `GET /health/ready`, and
`POST /api/v1/query`. Query responses include the answer, result rows, generated
SQL, bound parameters, assumptions, and execution metadata. Authentication is
intentionally not included in this local demo.

When generated SQL fails validation or execution, the API and Streamlit UI show
the SQL associated with the failure and the reason. Validation failures are
labeled as rejected and are never executed; execution failures identify the
validated SQL that SQLite could not complete.

Known unsupported questions can receive a clarification before the configured
model is called. For example, month-level questions are clarified because the
dataset contains annual 2024 records but no application month field. Status
terms, range questions, and close retrieval candidates are passed to the model
with the relevant schema descriptions instead of being blocked by deterministic
clarifications. The provider must report its interpretation confidence; query
plans at or below 70% confidence become clarifications and the UI presents the top
retrieved field choices as buttons. Explicit schema-field selection remains
available as an override.

## Run the Streamlit UI

Start the API first, then in a second terminal run:

```bash
streamlit run src/hmda_explorer/ui/app.py
```

The UI reads `HMDA_API_URL` from the environment, keeps conversation history
for the current browser session, sends the last five complete natural-language
exchanges for follow-up questions, and provides a clear-conversation control.
Only user questions and successful or clarification answers are sent as
context; SQL, rows, parameters, assumptions, and diagnostics are excluded.

Transient provider generation failures receive three retries after the initial
attempt by default, with exponential backoff. The retry loop is inline in the
provider client and can be configured through `.env`; malformed model output
can receive one bounded repair when `HMDA_PROVIDER_REPAIR_ATTEMPTS=1`. SQL
rejected by a guardrail can receive one separate repair when
`HMDA_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS=1`. Both settings default to `0`, and
every repaired plan passes the full local schema and SQL validation again.
Health checks remain single-pass.

The current test suite covers individual-field BM25 and
semantic ranking, permanent-cache behavior, ambiguity handling, prompt budget
enforcement, provider-grounded answer synthesis with deterministic fallback,
safe API diagnostics, and strict rejection of out-of-scope years or counties.

Run the real-data smoke suite after bootstrapping the database:

```bash
python3 scripts/smoke_test_hmda.py
```

It uses frozen provider plans rather than a live model and verifies the full
preflight, schema, SQLGlot, SQLite, formatting, and diagnostic path against the
208,881-row HMDA database. Provider-independent tests remain the normal CI
suite; the smoke command requires the local ignored database.

The two local CSV header aliases are handled during ingestion:

```text
loan_to_value_ratio -> combined_loan_to_value_ratio
applicant_age       -> ageapplicant
```

The raw table retains the local headers; normalized and semantic layers use the
official HMDA names.

## Run data-foundation tests

```bash
pytest -q tests
```

The tests cover parsing, field-specific statuses, ranges, code labels, county
mapping, raw-value preservation, schema/view contracts, repeatable bootstrap,
and rejection of out-of-scope years or counties.

Validate an existing database and produce a JSON quality report:

```bash
python3 scripts/validate_hmda_db.py
```

Use `--strict` when unknown published codes should fail validation. The current
2024 data passes structural, scope, raw-preservation, and SQLite integrity
checks, while reporting three dictionary-coverage warnings for observed codes
not enumerated in the local HMDA documentation snapshot.

See [`docs/ROADMAP.MD`](docs/ROADMAP.MD) for the TDD implementation plan and
[`docs/ARCHITECTURE.MD`](docs/ARCHITECTURE.MD) for the intended application
architecture.
