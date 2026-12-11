# Approach and tradeoffs

## Chosen approach

I chose a lightweight pipeline built around SQLite, FastAPI, and hosted models. SQLite keeps the data layer simple and local, while FastAPI separates the Streamlit interface from query processing.

## Query flow

1. A user submits a natural-language question through the Streamlit UI.
2. The UI sends the question to the backend through FastAPI.
3. Deterministic preflight checks confirm the request fits the dataset's scope: 2024 applications in Los Angeles and Santa Barbara counties.
4. Schema retrieval ranks individual columns using embeddings and BM25, then combines the rankings with reciprocal rank fusion.
5. OpenAI GPT-6.1 Terra generates a structured query plan and SQL.
6. SQLGlot validates the query against the schema catalog and read-only policy, rejecting writes, unsupported identifiers, and adversarial query patterns. User-provided filter values are passed as bound parameters.
7. The validated query runs against SQLite through a read-only connection.
8. A result formatter summarizes the verified rows. Terra then receives the question and formatted result to draft a grounded response, which is returned with the result table and SQL.

## Model choice and next steps

I benchmarked several models and chose Terra because, among the models I tested, it was the least expensive with the smallest benchmark degradation. I considered using an open-source model and fine-tuning it on natural language to SQL tasks, but did not have time to complete that work.
