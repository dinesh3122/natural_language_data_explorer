"""Read and validate the committed HMDA column embedding cache."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from ..config import DATA_DIR
from ..providers.embeddings import DEFAULT_EMBEDDING_DIMENSION, DEFAULT_EMBEDDING_MODEL
from .errors import SchemaRetrievalError

DEFAULT_COLUMN_EMBEDDINGS = DATA_DIR / "hmda_column_embeddings.csv"


@dataclass(frozen=True)
class CachedColumnEmbedding:
    field_name: str
    search_text: str
    embedding: tuple[float, ...]
    model: str
    output_dimension: int
    source_text_hash: str


def _parse_embedding(value: str, *, field_name: str) -> tuple[float, ...]:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise SchemaRetrievalError(
            f"Invalid cached embedding JSON for field: {field_name}"
        ) from exc
    if not isinstance(parsed, list) or not parsed:
        raise SchemaRetrievalError(f"Cached embedding is empty: {field_name}")
    try:
        vector = tuple(float(item) for item in parsed)
    except (TypeError, ValueError) as exc:
        raise SchemaRetrievalError(
            f"Cached embedding contains a non-numeric value: {field_name}"
        ) from exc
    return vector


def load_embedding_cache(
    path: Path | str,
    *,
    expected_fields: Sequence[str],
    model: str = DEFAULT_EMBEDDING_MODEL,
    output_dimension: int = DEFAULT_EMBEDDING_DIMENSION,
    allow_partial: bool = False,
) -> dict[str, CachedColumnEmbedding]:
    """Load and validate the portable, committed column-embedding artifact."""
    cache_path = Path(path)
    if not cache_path.exists():
        raise SchemaRetrievalError(
            f"Column embedding cache is missing: {cache_path}. "
            "Run scripts/generate_hmda_embeddings.py once."
        )
    required = {
        "field_name",
        "search_text",
        "embedding",
        "model",
        "output_dimension",
        "source_text_hash",
    }
    records: dict[str, CachedColumnEmbedding] = {}
    with cache_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not required <= set(reader.fieldnames):
            raise SchemaRetrievalError(
                f"Column embedding cache is missing required columns: {sorted(required)}"
            )
        for row in reader:
            name = str(row.get("field_name", "")).strip()
            if not name:
                raise SchemaRetrievalError(
                    "Column embedding cache has an empty field name"
                )
            if name in records:
                raise SchemaRetrievalError(f"Duplicate cached field embedding: {name}")
            if row.get("model") != model:
                raise SchemaRetrievalError(
                    f"Cached embedding model mismatch for {name}: "
                    f"expected {model!r}, got {row.get('model')!r}"
                )
            try:
                dimension = int(str(row.get("output_dimension", "")))
            except ValueError as exc:
                raise SchemaRetrievalError(
                    f"Invalid embedding dimension for {name}"
                ) from exc
            vector = _parse_embedding(str(row.get("embedding", "")), field_name=name)
            if dimension != output_dimension or len(vector) != output_dimension:
                raise SchemaRetrievalError(
                    f"Embedding dimension mismatch for {name}: "
                    f"expected {output_dimension}"
                )
            records[name] = CachedColumnEmbedding(
                field_name=name,
                search_text=str(row.get("search_text", "")),
                embedding=vector,
                model=model,
                output_dimension=dimension,
                source_text_hash=str(row.get("source_text_hash", "")),
            )

    expected = set(expected_fields)
    actual = set(records)
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if (missing or extra) and not allow_partial:
        raise SchemaRetrievalError(
            f"Column embedding cache does not match schema; missing={missing}, extra={extra}"
        )
    return records
