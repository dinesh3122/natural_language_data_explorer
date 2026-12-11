import csv
from hashlib import sha256

from hmda_explorer.data.embeddings import (
    observed_labels_from_csv,
    write_embedding_cache,
)
from hmda_explorer.providers.embeddings import DEFAULT_EMBEDDING_MODEL
from hmda_explorer.retrieval import (
    DEFAULT_COLUMN_EMBEDDINGS,
    build_field_search_texts,
    load_embedding_cache,
)
from hmda_explorer.schema import load_schema


def test_observed_labels_are_decoded_and_limited_to_three(tmp_path):
    catalog = load_schema()
    source = tmp_path / "source.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["county_code", "action_taken"])
        writer.writeheader()
        for value in ("1", "3", "5", "6", "7"):
            writer.writerow({"county_code": "06037", "action_taken": value})

    observed = observed_labels_from_csv(source, catalog)

    assert len(observed["action_taken"]) <= 3
    assert observed["county_name"] == ("Los Angeles County",)
    assert all(value not in {"1", "3", "5"} for value in observed["action_taken"])


def test_embedding_cache_round_trips_search_text_and_vectors(tmp_path):
    catalog = load_schema()
    fields = catalog.prompt_schema()
    search_texts = build_field_search_texts(catalog)
    embeddings = {
        field["name"]: (0.1, 0.2, 0.3) for field in fields
    }
    path = tmp_path / "embeddings.csv"

    write_embedding_cache(
        path,
        fields=fields,
        search_texts=search_texts,
        embeddings=embeddings,
        model=DEFAULT_EMBEDDING_MODEL,
        output_dimension=3,
        manifest_version=catalog.manifest["manifest_version"],
    )

    loaded = load_embedding_cache(
        path,
        expected_fields=[field["name"] for field in fields],
        output_dimension=3,
    )

    assert loaded["action_taken_label"].search_text == search_texts["action_taken_label"]
    assert loaded["action_taken_label"].embedding == (0.1, 0.2, 0.3)


def test_committed_embeddings_match_application_descriptions():
    catalog = load_schema()
    cache = load_embedding_cache(
        DEFAULT_COLUMN_EMBEDDINGS,
        expected_fields=catalog.queryable_columns,
    )

    for field in catalog.prompt_schema():
        cached = cache[field["name"]]
        assert cached.search_text.startswith(field["description"])
        expected_hash = sha256(cached.search_text.encode("utf-8")).hexdigest()
        assert cached.source_text_hash == expected_hash
