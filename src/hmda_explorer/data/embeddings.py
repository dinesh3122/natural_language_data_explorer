"""Generate the portable, one-time column embedding cache."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

from ..config import (
    DATA_DIR,
    DEFAULT_DOTENV_PATH,
    DEFAULT_MANIFEST,
    DEFAULT_SOURCE,
    load_runtime_setting,
)
from ..providers.embeddings import (
    DEFAULT_EMBEDDING_DIMENSION,
    DEFAULT_EMBEDDING_MODEL,
    CohereEmbeddingProvider,
)
from ..retrieval.embedding_cache import DEFAULT_COLUMN_EMBEDDINGS
from ..retrieval.schema_search import (
    build_field_search_texts,
)
from ..schema import load_schema


MISSING_OBSERVED_VALUES = frozenset(
    {"", "na", "n/a", "null", "not available", "not applicable"}
)
COUNTY_NAMES = {
    "06037": "Los Angeles County",
    "06083": "Santa Barbara County",
}


def observed_labels_from_csv(
    source_path: Path | str,
    catalog: Any,
) -> dict[str, tuple[str, ...]]:
    """Return the three most frequent useful observed labels per field."""
    categorical_fields = {
        field["csv_name"]: field
        for field in catalog.manifest["fields"]
        if field.get("recommended_semantic_type")
        in {"coded_categorical", "categorical"}
    }
    counters = {field["csv_name"]: Counter() for field in categorical_fields.values()}
    county_counter: Counter[str] = Counter()

    with Path(source_path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            county_code = str(row.get("county_code", "")).strip()
            if county_code in COUNTY_NAMES:
                county_counter[COUNTY_NAMES[county_code]] += 1
            for csv_name, field in categorical_fields.items():
                raw = str(row.get(csv_name, "") or "").strip()
                if raw.casefold() in MISSING_OBSERVED_VALUES:
                    continue
                label = field_label(field, raw)
                if label:
                    counters[csv_name][label] += 1

    observed: dict[str, tuple[str, ...]] = {
        field["normalized_name"]: tuple(
            value for value, _ in counter.most_common(3)
        )
        for csv_name, counter in counters.items()
        for field in (categorical_fields[csv_name],)
    }
    observed["county_name"] = tuple(
        value for value, _ in county_counter.most_common(3)
    )
    return observed


def field_label(field: Mapping[str, Any], raw: str) -> str:
    """Decode a raw observed value using that field's dictionary labels."""
    for value in field.get("published_values", ()):
        if not isinstance(value, Mapping):
            continue
        if raw in {str(value.get("raw", "")), str(value.get("code", ""))}:
            label = value.get("label")
            if isinstance(label, str) and label.strip():
                return label.strip()
    return raw


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def write_embedding_cache(
    output_path: Path | str,
    *,
    fields: list[Mapping[str, Any]],
    search_texts: Mapping[str, str],
    embeddings: Mapping[str, tuple[float, ...]],
    model: str,
    output_dimension: int,
    manifest_version: str,
) -> None:
    """Write the cache atomically so partial generation is never usable."""
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    field_names = [str(field["name"]) for field in fields]
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "field_name",
                "search_text",
                "embedding",
                "model",
                "output_dimension",
                "manifest_version",
                "source_text_hash",
            ],
            lineterminator="\n",
        )
        writer.writeheader()
        for field_name in field_names:
            vector = embeddings[field_name]
            if len(vector) != output_dimension:
                raise ValueError(
                    f"Embedding dimension mismatch for {field_name}: "
                    f"expected {output_dimension}"
                )
            search_text = search_texts[field_name]
            writer.writerow(
                {
                    "field_name": field_name,
                    "search_text": search_text,
                    "embedding": json.dumps(vector, separators=(",", ":")),
                    "model": model,
                    "output_dimension": output_dimension,
                    "manifest_version": manifest_version,
                    "source_text_hash": _sha256_text(search_text),
                }
            )
    temporary.replace(destination)


def generate_column_embeddings(
    *,
    source_path: Path | str = DEFAULT_SOURCE,
    manifest_path: Path | str = DEFAULT_MANIFEST,
    output_path: Path | str = DEFAULT_COLUMN_EMBEDDINGS,
    api_key: str,
    model: str = DEFAULT_EMBEDDING_MODEL,
    output_dimension: int = DEFAULT_EMBEDDING_DIMENSION,
    batch_size: int = 64,
) -> Path:
    """Generate all application-column embeddings once through Cohere."""
    if not api_key.strip():
        raise ValueError("CO_API_KEY is required to generate embeddings")
    if output_dimension <= 0 or batch_size <= 0:
        raise ValueError("Embedding dimension and batch size must be positive")

    catalog = load_schema(manifest_path)
    observed = observed_labels_from_csv(source_path, catalog)
    fields = catalog.prompt_schema()
    search_texts = build_field_search_texts(
        catalog,
        observed_labels=observed,
    )
    provider = CohereEmbeddingProvider(
        api_key=api_key,
        model=model,
        output_dimension=output_dimension,
    )
    embeddings: dict[str, tuple[float, ...]] = {}
    names = [str(field["name"]) for field in fields]
    for start in range(0, len(names), batch_size):
        batch_names = names[start : start + batch_size]
        vectors = provider.embed_documents([search_texts[name] for name in batch_names])
        embeddings.update(dict(zip(batch_names, vectors, strict=True)))

    write_embedding_cache(
        output_path,
        fields=fields,
        search_texts=search_texts,
        embeddings=embeddings,
        model=model,
        output_dimension=output_dimension,
        manifest_version=str(catalog.manifest["manifest_version"]),
    )
    return Path(output_path)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the permanent HMDA column embedding cache."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, default=DEFAULT_COLUMN_EMBEDDINGS)
    parser.add_argument("--model", default=DEFAULT_EMBEDDING_MODEL)
    parser.add_argument("--dimension", type=int, default=DEFAULT_EMBEDDING_DIMENSION)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument(
        "--dotenv",
        type=Path,
        default=DEFAULT_DOTENV_PATH,
        help="Path containing CO_API_KEY when it is not exported.",
    )
    args = parser.parse_args()
    api_key = load_runtime_setting(
        "CO_API_KEY",
        "",
        dotenv_path=args.dotenv,
    )
    output = generate_column_embeddings(
        source_path=args.source,
        manifest_path=args.manifest,
        output_path=args.output,
        api_key=api_key,
        model=args.model,
        output_dimension=args.dimension,
        batch_size=args.batch_size,
    )
    print(f"wrote {output}")


if __name__ == "__main__":
    main()
