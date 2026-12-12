
# HMDA natural-language data explorer

Ask questions in plain language about 2024 mortgage applications in Los Angeles
and Santa Barbara counties. The app turns questions into read-only SQL, checks
the SQL, and returns the results with a grounded explanation.

- **Data:** 208,881 public applications for 2024. See the
  [project brief](docs/PROJECT_BRIEF.MD) for scope and limitations.
- **Interface:** Streamlit chat UI backed by a FastAPI service.
- **Default model:** OpenAI `gpt-6.1-terra`; provider and model are configurable.
- **Safety:** Generated SQL is checked against the application schema and run
  through a read-only SQLite connection.

## Demo
https://github.com/user-attachments/assets/17f86dc4-6a7d-4dbb-ab12-75b0a41d0ee9

## Architecture 
<img width="2980" height="1105" alt="image" src="https://github.com/user-attachments/assets/9af4b479-2dc2-4e3a-8141-d40cf129c797" />

## Run locally

You need Python 3.11 or newer. The default OpenAI provider requires an API key;
provider settings are in `.env.example`.

```bash
python3 -m pip install -e .
cp .env.example .env
# Add your OPENAI_API_KEY to .env
python3 scripts/bootstrap_hmda_db.py
```

Start the API:

```bash
uvicorn hmda_explorer.api.router:app --reload
```

In a second terminal, start the UI:

```bash
streamlit run src/hmda_explorer/ui/app.py
```

Ask a question such as “How many applications resulted in loan originations
in Los Angeles County?” The app fills a model-written answer template with
SQLite values and shows the final answer, result rows, and generated SQL. It
uses a deterministic summary when the template is missing or invalid, or
when the results are empty, truncated, or too large to summarize in full.

`CO_API_KEY` enables semantic schema retrieval. Without it, the app falls back
to lexical field search. The API exposes `GET /health/live`,
`GET /health/ready`, and `POST /api/v1/query`.

## Checks and evaluations

```bash
pytest -q tests
python3 scripts/smoke_test_hmda.py  # Requires the bootstrapped local database
```

The [evaluation guide](evals/README.md) explains how to verify the frozen cases
and run a live model benchmark. The reviewed [baseline report](evals/results/v1-baseline/report.md)
records the reference results. The [Qwen comparison](evals/results/modal-qwen3.5-comparison.md)
summarizes hosted model results and links to each run report.

## How it fits together

```text
Streamlit UI → FastAPI → query service → model and schema retrieval
                         → SQL validation → read-only SQLite → answer + rows + SQL
```

See the [architecture](docs/ARCHITECTURE.MD), [decisions](docs/DECISIONS.MD),
and [roadmap](docs/ROADMAP.MD) for implementation details and current plans.

## Demo and approach

<video controls playsinline preload="metadata" width="100%">
  <source src="./submission%20assets/demo.mov" type="video/quicktime">
  <a href="./submission%20assets/demo.mov">Download the demo recording</a>
</video>

- [Read my approach and tradeoffs](submission%20assets/approach.md)
