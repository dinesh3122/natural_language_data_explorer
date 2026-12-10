# Project brief: HMDA natural-language data explorer

Status: `Current scope`

## Source assignment and dataset

This project responds to the Domino FDE take-home assignment, “Natural Language Data Explorer.” The supplied data represents 2024 mortgage applications in Los Angeles and Santa Barbara counties, California: county FIPS `06037` and `06083`. The local CSV currently contains 208,881 rows and 99 source columns. The HMDA data dictionary in `data/` is the authority for field definitions, codes, and published missing-value semantics.

The public county CSV and generated HMDA dictionary JSON are tracked project
inputs so another evaluator can reproduce the data foundation. The source PDF,
local SQLite database, and credentials are not committed. The permanent column
embedding cache is also tracked so normal application startup does not depend
on regenerating document vectors.

## Product goal

Build a small, trustworthy natural-language data explorer for a non-technical user. A user asks a question in plain language; the system proposes SQL, validates it as a safe read-only query, executes it against SQLite, and shows:

1. the original question;
2. a plain-language answer based only on verified results;
3. the result table or numbers needed to verify the answer; and
4. the generated SQL, plus a clear explanation for ambiguity, unsupported questions, invalid SQL, unavailable services, or data limitations.

The first UI is a small Streamlit chat interface. An API router provides the query route and health checks so the UI and headless evaluation can share the same application services.

## Functional requirements

- Bootstrap a local SQLite database from the supplied CSV.
- Preserve source values and provenance while exposing a curated semantic view.
- Decode published categorical codes using HMDA metadata.
- Translate natural language to SQL through an interchangeable LLM provider interface, initially using OpenAI `gpt-6.1-sol`; retain Ollama as a local fallback for offline/provider comparison.
- Treat model output as untrusted. Validate SQL before execution using a narrow read-only grammar, table/column allowlists, parameter binding, and result budgets.
- Execute only validated queries through a read-only connection where practical.
- Return useful, non-sensitive error messages instead of unsafe best-effort answers.
- Expose provider and service health checks.
- Show the question, answer, result data, and SQL in the UI.
- Retrieve individual columns with BM25 plus Cohere semantic embeddings so the
  provider receives only the most relevant schema context.
- Add a frozen evaluation dataset and repeatable baseline harness after the first working application.
- Compare alternative open-source models on identical cases before considering fine-tuning.

## Data semantics and modeling constraints

Many HMDA fields are coded categorical values. The semantic layer should make the published labels available without requiring the model to memorize codes.

Several fields mix numeric values with sentinels, ranges, or blanks. For example, loan-to-value values may be numeric, `NA`, `Exempt`, or missing; debt-to-income values may be exact values or ranges; and applicant age is published as bins such as `<25`, `25-34`, and `>74`, with a source sentinel for unknown age. The system must not coerce these values to zero or imply false precision.

Where appropriate, the semantic layer exposes:

- the original value;
- a nullable numeric value for arithmetic;
- a status such as `numeric`, `range`, `missing`, `not_applicable`, or `exempt`;
- lower and upper bounds, plus an open-ended flag, for range-like values; and
- human-readable code labels from the dictionary.

The query-generation prompt must explain these companions and the intended interpretation of each field. If a question depends on an ambiguous range, the system should clarify the interpretation or state the limitation.

## Users and non-goals

The primary user is an interviewer, analyst, or evaluator who wants to explore the supplied data without writing SQL. This is an analytical demo, not a lending, underwriting, fair-lending, compliance, or eligibility decision tool.

The initial release does not include database writes, production-scale multi-tenancy, authentication/authorization, unrestricted SQL, full coverage of every natural-language question, or fine-tuning before a measured baseline.

## Success criteria

The first release is successful when an evaluator can place the data locally, run one documented bootstrap command, start the API/UI, and answer representative aggregation and filtering questions while inspecting the numbers and SQL. It must reject unsafe SQL and explain unsupported or ambiguous questions safely.

The project is ready for model comparison when the end-to-end path is stable, the schema and validator are versioned, and a frozen evaluation set measures both answer correctness and safety/refusal behavior.

## Additional risks to manage

- Record the input-file hash and transformation version so results are reproducible when the local data changes.
- Avoid logging prompts, identifiers, or raw data unnecessarily; never log credentials.
- Define timeout, row-count, cell-count, and answer-size limits.
- Make model, prompt, schema, and provider versions visible in evaluations.
- Include accessibility and clear provenance in the UI: users should know the data scope and that results are descriptive, not advice.
- Test failure modes, not only successful queries: unknown fields, unsafe SQL, malformed provider output, unavailable LLMs, empty results, nulls, ranges, and unsupported requests.

