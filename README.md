# HMDA natural-language data explorer

## Current status

The SQLite data foundation, provider-neutral query-plan contract, Ollama
adapter, and explicit provider-output JSON Schema are implemented.
Provider/model selection is configuration-driven via `.env`; copy
`.env.example` to `.env` to override the defaults. The next Phase 3 work is
SQL guardrails and read-only execution. Query orchestration, API, and
Streamlit UI are not implemented yet.

The supplied local CSV contains 208,881 2024 applications from Los Angeles and
Santa Barbara counties. The raw dataset is intentionally not a repository
artifact for distribution; place it at:

```text
data/county_06037-06083.csv
```

## Source layout

Reusable application code lives under `src/hmda_explorer/`:

- `data/`: dictionary generation, transformation, SQLite bootstrap, and
  validation.
- `schema.py`: application-facing schema catalog.
- `providers/contract.py`: provider-neutral model contract and initial provider
  selection boundary.
- `query/`: future query service, guardrails, executor, and answer components.
- `api/` and `ui/`: future API and Streamlit integrations.

The files in `scripts/` are thin command-line wrappers around the `src`
package. The natural-language answer formatter is intentionally not created
yet; it will be added after the executor and verified result contract exist.

For direct imports from the `src` package, install the project in editable
mode once:

```bash
python3 -m pip install -e .
```

Provider/model selection is configuration-only:

```bash
cp .env.example .env
# Edit HMDA_PROVIDER or HMDA_MODEL in .env; no provider-contract code changes
# are needed to switch models.
```

## Build the SQLite database

From `take_home/`, run:

```bash
python3 scripts/generate_hmda_dictionary.py
python3 scripts/bootstrap_hmda_db.py
```

This creates the ignored local file `data/hmda_2024.sqlite3` with:

- `hmda_raw`: exact source headers and values stored as text.
- `hmda_normalized`: official HMDA names, typed companions, statuses, bounds,
  labels, and `county_name`.
- `v_hmda_applications`: one curated application-facing view with raw-source
  columns and import internals excluded.
- `src/hmda_explorer/schema.py`: loads the JSON dictionary as the application
  schema contract and validates the SQLite view before it is queried.
- `src/hmda_explorer/providers/contract.py`: provider-neutral request, health,
  structured query-plan contracts, initial provider selection, and the shared
  retry wrapper.
- `src/hmda_explorer/providers/ollama.py`: Ollama adapter for the configured
  model with explicit structured-output validation; it returns plans but never
  executes SQL.

Transient provider generation failures receive three retries after the initial
attempt by default, with exponential backoff. Malformed model output fails
immediately. The retry policy is shared across provider adapters and can be
configured through `.env`; health checks remain single-pass.
- `import_metadata` and `field_metadata` for reproducibility.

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
