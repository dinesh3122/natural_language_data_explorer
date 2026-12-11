import csv
import json

import pytest

from hmda_explorer.providers.embeddings import (
    CohereEmbeddingProvider,
    DEFAULT_EMBEDDING_MODEL,
    EmbeddingError,
)
from hmda_explorer.retrieval import (
    CachedColumnEmbedding,
    SchemaRetriever,
    SchemaRetrievalError,
    build_field_search_texts,
    create_schema_retriever,
    load_embedding_cache,
)
from hmda_explorer.schema import load_schema


def cached_embeddings(catalog, *, dimension: int = 3):
    texts = build_field_search_texts(catalog)
    return {
        name: CachedColumnEmbedding(
            field_name=name,
            search_text=text,
            embedding=tuple(
                1.0 if index == 0 and "loan amount" in text else 0.1
                for index in range(dimension)
            ),
            model=DEFAULT_EMBEDDING_MODEL,
            output_dimension=dimension,
            source_text_hash="test",
        )
        for name, text in texts.items()
    }


def test_lexical_retrieval_selects_individual_columns():
    result = SchemaRetriever(
        load_schema(),
        top_k=20,
        min_score=0,
    ).retrieve("What is the average loan amount by county?")

    names = {field["name"] for field in result.schema}
    assert result.decision == "proceed"
    assert "loan_amount_numeric" in result.selected_fields
    assert "loan_amount_numeric" in names
    assert "county_name" in names
    assert "county_code" not in names
    assert result.schema_chars <= 24_000


def test_top_k_limits_individual_columns_without_group_expansion():
    result = SchemaRetriever(
        load_schema(),
        top_k=1,
        min_score=0,
    ).retrieve("loan amount")

    assert len(result.selected_fields) == 1
    assert len(result.schema) <= 5
    outcome = next(field for field in result.schema if field["name"] == "action_taken_label")
    assert "Loan originated" in outcome["published_labels"]
    assert "Application denied" in outcome["published_labels"]
    assert "published_values" not in outcome
    assert result.schema_chars == len(json.dumps(result.schema, ensure_ascii=False, separators=(",", ":")))


def test_field_search_text_contains_dictionary_and_observed_label_inputs():
    catalog = load_schema()
    texts = build_field_search_texts(
        catalog,
        observed_labels={"derived_ethnicity": ("Hispanic or Latino", "Joint")},
    )

    assert "Single aggregated ethnicity categorization" in texts["derived_ethnicity"]
    assert "Hispanic or Latino" in texts["derived_ethnicity"]
    assert "Joint" in texts["derived_ethnicity"]


def test_label_companion_search_text_inherits_observed_labels():
    catalog = load_schema()
    texts = build_field_search_texts(
        catalog,
        observed_labels={"action_taken": ("Loan originated", "Application denied")},
    )

    assert "Loan originated" in texts["action_taken_label"]
    assert "Application denied" in texts["action_taken_label"]


@pytest.mark.parametrize(
    ("question", "expected", "other"),
    [
        ("average interest rate", "interest_rate_numeric", "interest_rate_status"),
        ("interest rates reported as exempt", "interest_rate_status", "interest_rate_numeric"),
        ("loans with missing discount points", "discount_points_status", "discount_points_numeric"),
        ("upper endpoint of co-applicant age", "co-applicant_age_upper", "co-applicant_age_lower"),
        (
            "open-ended debt-to-income brackets",
            "debt_to_income_ratio_is_open_ended",
            "debt_to_income_ratio_lower",
        ),
        (
            "applicants age 62 or older",
            "applicant_age_above_62_boolean",
            "applicant_age_above_62_status",
        ),
    ],
)
def test_lexical_retrieval_prefers_companion_for_requested_use(question, expected, other):
    result = SchemaRetriever(load_schema()).retrieve(question)

    assert result.scores[expected] > result.scores.get(other, 0)


class FakeEmbeddingProvider:
    def __init__(self):
        self.calls: list[str] = []

    def embed_query(self, text: str) -> tuple[float, ...]:
        self.calls.append(text)
        return (1.0, 0.1, 0.1)


def test_semantic_retrieval_uses_permanent_document_cache_and_query_embedding():
    catalog = load_schema()
    provider = FakeEmbeddingProvider()
    cache = cached_embeddings(catalog)
    retriever = SchemaRetriever(
        catalog,
        embedding_provider=provider,
        embedding_cache=cache,
        top_k=2,
        min_score=0,
    )

    first = retriever.retrieve("What was the mortgage principal?")
    second = retriever.retrieve("What was the mortgage principal?")

    assert first.semantic_used is True
    assert second.semantic_used is True
    assert provider.calls == [
        "What was the mortgage principal?",
        "What was the mortgage principal?",
    ]
    assert "loan_amount_numeric" in first.selected_fields


class FailingEmbeddingProvider:
    def embed_query(self, text: str) -> tuple[float, ...]:
        raise EmbeddingError("embedding service unavailable")


def test_semantic_failure_falls_back_to_lexical_retrieval():
    catalog = load_schema()
    result = SchemaRetriever(
        catalog,
        embedding_provider=FailingEmbeddingProvider(),
        embedding_cache=cached_embeddings(catalog),
    ).retrieve("average loan amount")

    assert result.semantic_used is False
    assert result.decision == "proceed"
    assert "loan_amount_numeric" in result.selected_fields


def test_rrf_combines_bm25_and_embedding_rankings():
    retriever = SchemaRetriever(load_schema(), rrf_k=60)

    scores = retriever._rrf_scores(
        {"field_a": 1, "field_b": 2},
        {"field_b": 1, "field_a": 2},
    )

    assert scores["field_a"] == pytest.approx(scores["field_b"])


def test_ambiguous_field_candidates_are_sent_to_provider_as_soft_signal():
    result = SchemaRetriever(
        load_schema(),
        top_k=20,
        min_score=0,
        ambiguity_margin=1,
    ).retrieve("What is the average rate value?")

    assert result.decision == "proceed"
    assert result.schema
    assert result.ambiguous is True
    assert len(result.selected_fields) >= 2


def test_core_schema_budget_is_enforced():
    with pytest.raises(ValueError):
        SchemaRetriever(load_schema(), max_schema_chars=0)


def test_selected_label_fits_at_exact_packed_size_without_changing_catalog():
    catalog = load_schema()
    name = "loan_purpose_label"
    published = next(f["published_values"] for f in catalog.prompt_schema() if f["name"] == name)
    fields = SchemaRetriever(catalog).schema_for_fields([name])
    limit = len(json.dumps(fields, ensure_ascii=False, separators=(",", ":")))
    at_limit = SchemaRetriever(catalog, max_schema_chars=limit).schema_for_fields([name])
    assert at_limit[-1]["published_labels"] == [entry["label"] for entry in published]
    assert any(f["name"] == "action_taken_label" for f in at_limit)
    with pytest.raises(SchemaRetrievalError, match="Selected field exceeds"):
        SchemaRetriever(catalog, max_schema_chars=limit - 1).schema_for_fields([name])
    assert next(f for f in catalog.prompt_schema() if f["name"] == name)["published_values"] == published


def test_load_embedding_cache_validates_all_fields(tmp_path):
    catalog = load_schema()
    fields = catalog.prompt_schema()
    path = tmp_path / "embeddings.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "field_name",
                "search_text",
                "embedding",
                "model",
                "output_dimension",
                "source_text_hash",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "field_name": fields[0]["name"],
                "search_text": fields[0]["description"],
                "embedding": json.dumps([0.1] * 1024),
                "model": DEFAULT_EMBEDDING_MODEL,
                "output_dimension": 1024,
                "source_text_hash": "test",
            }
        )

    with pytest.raises(SchemaRetrievalError, match="missing"):
        load_embedding_cache(
            path,
            expected_fields=[item["name"] for item in fields],
        )


class FakeCohereEmbeddings:
    float = [[0.1, 0.2, 0.3]]


class FakeCohereResponse:
    embeddings = FakeCohereEmbeddings()


class FakeCohereClient:
    def __init__(self):
        self.calls = []

    def embed(self, **kwargs):
        self.calls.append(kwargs)
        return FakeCohereResponse()


def test_cohere_query_embedding_uses_search_query_input_type():
    client = FakeCohereClient()
    provider = CohereEmbeddingProvider(
        api_key="test",
        output_dimension=3,
        client=client,
    )

    vector = provider.embed_query("average loan amount")

    assert vector == (0.1, 0.2, 0.3)
    assert client.calls[0]["input_type"] == "search_query"
    assert client.calls[0]["model"] == DEFAULT_EMBEDDING_MODEL


def test_hybrid_retrieval_requires_a_persistent_cache(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        chr(10).join(
            [
                "HMDA_SCHEMA_RETRIEVAL_MODE=hybrid",
                "HMDA_SCHEMA_EMBEDDING_CACHE=missing.csv",
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(SchemaRetrievalError, match="cache is missing"):
        create_schema_retriever(
            load_schema(),
            environment={},
            dotenv_path=dotenv,
        )
