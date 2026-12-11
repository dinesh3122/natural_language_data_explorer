"""Embedding provider contract and Cohere adapter."""

from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence

from .contract import ProviderError

DEFAULT_EMBEDDING_MODEL = "embed-v5.0-pro"
DEFAULT_EMBEDDING_DIMENSION = 1024


class EmbeddingError(ProviderError):
    """Raised when an embedding provider cannot return a valid vector."""


class EmbeddingProvider(Protocol):
    def embed_query(self, text: str) -> tuple[float, ...]:
        """Embed one user query for semantic retrieval."""


def _cohere_float_embeddings(response: Any) -> list[tuple[float, ...]]:
    embeddings = getattr(response, "embeddings", None)
    values = getattr(embeddings, "float", None)
    if values is None:
        values = getattr(embeddings, "float_", None)
    if values is None and isinstance(embeddings, Mapping):
        values = embeddings.get("float") or embeddings.get("float_")
    if values is None:
        raise EmbeddingError("Cohere response did not contain float embeddings")
    result: list[tuple[float, ...]] = []
    for value in values:
        try:
            vector = tuple(float(item) for item in value)
        except (TypeError, ValueError) as exc:
            raise EmbeddingError("Cohere returned a non-numeric embedding") from exc
        result.append(vector)
    if not result:
        raise EmbeddingError("Cohere returned no embeddings")
    return result


class CohereEmbeddingProvider:
    """Cohere query-embedding adapter used with the permanent document cache."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_EMBEDDING_MODEL,
        output_dimension: int = DEFAULT_EMBEDDING_DIMENSION,
        client: Any | None = None,
    ):
        self.api_key = api_key.strip()
        self.model = model
        self.output_dimension = output_dimension
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise EmbeddingError("CO_API_KEY is not configured")
        try:
            from cohere import ClientV2
        except ImportError as exc:
            raise EmbeddingError("The cohere package is not installed") from exc
        self._client = ClientV2(api_key=self.api_key)
        return self._client

    def _embed_texts(self, *, input_type: str, texts: Sequence[str]) -> Any:
        """Call Cohere, tolerating older SDKs that omit output_dimension."""
        client = self._get_client()
        payload = {
            "model": self.model,
            "input_type": input_type,
            "texts": list(texts),
            "output_dimension": self.output_dimension,
            "embedding_types": ["float"],
        }
        try:
            return client.embed(**payload)
        except TypeError as exc:
            if "output_dimension" not in str(exc):
                raise
            # Cohere SDK 5.14 does not expose output_dimension even though the
            # API/model may use its default. The vector dimension is checked by
            # the caller, so a non-1024 response still fails safely.
            payload.pop("output_dimension")
            return client.embed(**payload)

    def embed_query(self, text: str) -> tuple[float, ...]:
        try:
            response = self._embed_texts(input_type="search_query", texts=[text])
            vectors = _cohere_float_embeddings(response)
            vector = vectors[0]
            if len(vector) != self.output_dimension:
                raise EmbeddingError(
                    f"Cohere query embedding dimension was {len(vector)}, "
                    f"expected {self.output_dimension}"
                )
            return vector
        except EmbeddingError:
            raise
        except Exception as exc:
            raise EmbeddingError("Cohere query embedding failed") from exc

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        """Generate document vectors for the one-time cache-generation script."""
        if not texts:
            return []
        try:
            response = self._embed_texts(
                input_type="search_document",
                texts=texts,
            )
            vectors = _cohere_float_embeddings(response)
            if any(len(vector) != self.output_dimension for vector in vectors):
                raise EmbeddingError(
                    f"Cohere document embedding dimension was not {self.output_dimension}"
                )
            if len(vectors) != len(texts):
                raise EmbeddingError("Cohere returned the wrong number of embeddings")
            return vectors
        except EmbeddingError:
            raise
        except Exception as exc:
            raise EmbeddingError("Cohere document embedding failed") from exc
