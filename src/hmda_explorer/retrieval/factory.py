"""Construct the configured schema retriever for application startup."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping

from ..config import DEFAULT_DOTENV_PATH, load_runtime_setting
from ..providers.embeddings import (
    CohereEmbeddingProvider,
    DEFAULT_EMBEDDING_DIMENSION,
    DEFAULT_EMBEDDING_MODEL,
)
from .embedding_cache import DEFAULT_COLUMN_EMBEDDINGS, load_embedding_cache
from .errors import SchemaRetrievalError
from .schema_retriever import (
    DEFAULT_MAX_SCHEMA_CHARS,
    DEFAULT_TOP_K_COLUMNS,
    SchemaRetriever,
)


def create_schema_retriever(
    catalog: Any,
    *,
    environment: Mapping[str, str] | None = None,
    dotenv_path: str | os.PathLike[str] = DEFAULT_DOTENV_PATH,
) -> SchemaRetriever:
    """Build the default hybrid retriever from the permanent CSV cache."""
    setting = lambda name, default: load_runtime_setting(
        name,
        default,
        environment=environment,
        dotenv_path=dotenv_path,
    )
    mode = setting("HMDA_SCHEMA_RETRIEVAL_MODE", "hybrid").lower()
    top_k = int(setting("HMDA_SCHEMA_TOP_K", str(DEFAULT_TOP_K_COLUMNS)))
    max_schema_chars = int(
        setting("HMDA_SCHEMA_MAX_CHARS", str(DEFAULT_MAX_SCHEMA_CHARS))
    )
    if mode == "lexical":
        return SchemaRetriever(
            catalog,
            top_k=top_k,
            max_schema_chars=max_schema_chars,
        )
    if mode != "hybrid":
        raise SchemaRetrievalError(f"Unsupported schema retrieval mode: {mode!r}")

    model = setting("HMDA_SCHEMA_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
    try:
        dimension = int(
            setting(
                "HMDA_SCHEMA_EMBEDDING_DIMENSION",
                str(DEFAULT_EMBEDDING_DIMENSION),
            )
        )
    except ValueError as exc:
        raise SchemaRetrievalError(
            "HMDA_SCHEMA_EMBEDDING_DIMENSION must be an integer"
        ) from exc
    cache_path = Path(
        setting("HMDA_SCHEMA_EMBEDDING_CACHE", str(DEFAULT_COLUMN_EMBEDDINGS))
    )
    cache = load_embedding_cache(
        cache_path,
        expected_fields=tuple(item["name"] for item in catalog.prompt_schema()),
        model=model,
        output_dimension=dimension,
        allow_partial=True,
    )
    embedding_provider = CohereEmbeddingProvider(
        api_key=setting("CO_API_KEY", ""),
        model=model,
        output_dimension=dimension,
    )
    return SchemaRetriever(
        catalog,
        embedding_provider=embedding_provider,
        embedding_cache=cache,
        top_k=top_k,
        max_schema_chars=max_schema_chars,
    )
