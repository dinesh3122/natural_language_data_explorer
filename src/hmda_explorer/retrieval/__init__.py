"""Schema retrieval package."""

from .embedding_cache import (
    DEFAULT_COLUMN_EMBEDDINGS,
    CachedColumnEmbedding,
    load_embedding_cache,
)
from .errors import SchemaRetrievalError
from .factory import create_schema_retriever
from .schema_retriever import (
    ClarificationOption,
    DEFAULT_MAX_SCHEMA_CHARS,
    DEFAULT_RRF_K,
    DEFAULT_TOP_K_COLUMNS,
    RetrievalResult,
    SchemaDocument,
    SchemaRetriever,
)
from .schema_search import build_field_search_text, build_field_search_texts
from ..providers.embeddings import (
    CohereEmbeddingProvider,
    DEFAULT_EMBEDDING_DIMENSION,
    DEFAULT_EMBEDDING_MODEL,
    EmbeddingError,
    EmbeddingProvider,
)

__all__ = [
    "CachedColumnEmbedding",
    "ClarificationOption",
    "CohereEmbeddingProvider",
    "DEFAULT_COLUMN_EMBEDDINGS",
    "DEFAULT_EMBEDDING_DIMENSION",
    "DEFAULT_EMBEDDING_MODEL",
    "DEFAULT_MAX_SCHEMA_CHARS",
    "DEFAULT_RRF_K",
    "DEFAULT_TOP_K_COLUMNS",
    "EmbeddingError",
    "EmbeddingProvider",
    "RetrievalResult",
    "SchemaDocument",
    "SchemaRetrievalError",
    "SchemaRetriever",
    "build_field_search_text",
    "build_field_search_texts",
    "create_schema_retriever",
    "load_embedding_cache",
]
