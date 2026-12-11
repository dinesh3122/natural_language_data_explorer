"""Column-level BM25 and embedding retrieval for compact HMDA schema context."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any, Mapping, Protocol, Sequence

from ..config import DATA_DIR, DEFAULT_DOTENV_PATH, load_runtime_setting
from .preflight_rules import FIELD_ALIASES


DEFAULT_COLUMN_EMBEDDINGS = DATA_DIR / "hmda_column_embeddings.csv"
DEFAULT_EMBEDDING_MODEL = "embed-v5.0-pro"
DEFAULT_EMBEDDING_DIMENSION = 1024
DEFAULT_TOP_K_COLUMNS = 20
DEFAULT_MAX_SCHEMA_CHARS = 12_000
DEFAULT_RRF_K = 60

STOP_WORDS = frozenset(
    {
        "a",
        "about",
        "all",
        "and",
        "are",
        "by",
        "for",
        "from",
        "how",
        "in",
        "is",
        "of",
        "on",
        "or",
        "the",
        "there",
        "to",
        "was",
        "were",
        "what",
        "which",
    }
)

AMBIGUITY_TERMS = frozenset(
    {"age", "income", "ltv", "ratio", "rate", "value", "loan-to-value"}
)
COLUMN_SEARCH_ALIASES = {
    "action_taken_label": ("application outcome", "application decision"),
    "applicant_age_above_62_boolean": ("applicant age 62 or older",),
    "co-applicant_age_above_62_boolean": ("co-applicant age 62 or older",),
    "derived_ethnicity": ("overall applicant ethnicity", "combined borrower ethnicity"),
    "derived_race": ("overall applicant race", "combined borrower race"),
    "derived_sex": ("overall applicant sex", "combined borrower sex"),
    "loan_amount_numeric": ("loan value", "mortgage amount", "principal"),
}


class SchemaRetrievalError(RuntimeError):
    """Raised when schema context cannot be built safely."""


class EmbeddingError(SchemaRetrievalError):
    """Raised when a query embedding cannot be generated."""


class EmbeddingProvider(Protocol):
    def embed_query(self, text: str) -> tuple[float, ...]:
        """Embed one user query for semantic retrieval."""


@dataclass(frozen=True)
class CachedColumnEmbedding:
    field_name: str
    search_text: str
    embedding: tuple[float, ...]
    model: str
    output_dimension: int
    source_text_hash: str


@dataclass(frozen=True)
class SchemaDocument:
    field_name: str
    field: Mapping[str, Any]
    search_text: str


@dataclass(frozen=True)
class ClarificationOption:
    """A stable, user-selectable interpretation of an ambiguous field."""

    id: str
    label: str
    description: str


@dataclass(frozen=True)
class RetrievalResult:
    decision: str
    schema: tuple[Mapping[str, Any], ...]
    selected_fields: tuple[str, ...] = ()
    scores: Mapping[str, float] = field(default_factory=dict)
    ambiguous: bool = False
    clarification: str | None = None
    clarification_options: tuple[ClarificationOption, ...] = ()
    lexical_used: bool = True
    semantic_used: bool = False
    schema_chars: int = 0


def _dedupe(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value.strip() for value in values if value.strip()))


def _base_field_name(name: str) -> str:
    for suffix in (
        "_numeric",
        "_status",
        "_lower",
        "_upper",
        "_is_open_ended",
        "_label",
        "_boolean",
    ):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def build_field_search_text(
    field: Mapping[str, Any],
    *,
    source_definition: str = "",
    observed_labels: Sequence[str] = (),
) -> str:
    """Build the BM25/embedding document for one queryable column."""
    name = str(field["name"])
    base_name = _base_field_name(name)
    aliases = (*FIELD_ALIASES.get(base_name, ()), *COLUMN_SEARCH_ALIASES.get(name, ()))

    labels = list(observed_labels[:3])
    if field.get("query_value_type") == "label" or field.get("semantic_type") in {
        "categorical",
        "coded_categorical",
    }:
        labels.extend(
            str(value["label"])
            for value in field.get("published_values", ())
            if isinstance(value, Mapping) and isinstance(value.get("label"), str)
        )
    parts = [
        str(field.get("description", "")),
        f"Column {name}.",
    ]
    if aliases:
        parts.append(f"Also called {', '.join(_dedupe(aliases))}.")
    if source_definition:
        parts.append(f"{source_definition.rstrip('.')}.")
    if values := _dedupe(labels):
        parts.append(f"Category values include {', '.join(values)}.")
    return " ".join(_dedupe(parts))


def build_field_search_texts(
    catalog: Any,
    *,
    observed_labels: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, str]:
    """Build validated search text for every application-facing field."""
    observed_labels = dict(observed_labels or {})
    if not observed_labels.get("county_name"):
        observed_labels["county_name"] = tuple(
            str(county["name"])
            for county in catalog.manifest["scope"].get("counties", ())
            if county.get("name")
        )
    texts: dict[str, str] = {}
    for field in catalog.prompt_schema():
        name = str(field["name"])
        role = field.get("role")
        base_name = _base_field_name(name)
        field_observed_labels = observed_labels.get(name, ())
        if role == "label_companion":
            field_observed_labels = observed_labels.get(base_name, field_observed_labels)
        source_definition = (
            catalog.field(base_name).description
            if role in {"label_companion", "numeric_companion"}
            else ""
        )
        if not str(field.get("description", "")).strip():
            raise SchemaRetrievalError(f"Field is missing a description: {name}")
        if (
            field.get("semantic_type") in {"coded_categorical", "categorical"}
            and not field.get("published_values")
            and not observed_labels.get(name)
        ):
            raise SchemaRetrievalError(
                f"Categorical field is missing labels: {name}"
            )
        texts[name] = build_field_search_text(
            field,
            source_definition=source_definition,
            observed_labels=field_observed_labels,
        )
    return texts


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
                raise SchemaRetrievalError("Column embedding cache has an empty field name")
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


class SchemaRetriever:
    """Retrieve individual columns using BM25 and RRF-fused embeddings."""

    def __init__(
        self,
        catalog: Any,
        *,
        embedding_provider: EmbeddingProvider | None = None,
        embedding_cache: Mapping[str, CachedColumnEmbedding] | None = None,
        top_k: int = DEFAULT_TOP_K_COLUMNS,
        min_score: float = 0.0,
        ambiguity_margin: float = 0.08,
        max_schema_chars: int = DEFAULT_MAX_SCHEMA_CHARS,
        rrf_k: int = DEFAULT_RRF_K,
    ):
        if top_k <= 0 or min_score < 0 or ambiguity_margin < 0 or rrf_k <= 0:
            raise ValueError("Invalid schema retrieval limits")
        if max_schema_chars <= 0:
            raise ValueError("max_schema_chars must be positive")
        if embedding_provider is not None and embedding_cache is None:
            raise SchemaRetrievalError(
                "Semantic retrieval requires a permanent column embedding cache"
            )
        self.catalog = catalog
        self.embedding_provider = embedding_provider
        self.embedding_cache = embedding_cache or {}
        self.top_k = top_k
        self.min_score = min_score
        self.ambiguity_margin = ambiguity_margin
        self.max_schema_chars = max_schema_chars
        self.rrf_k = rrf_k
        self.documents = self._documents(catalog)
        self._documents_by_field = {item.field_name: item for item in self.documents}
        self._fts = sqlite3.connect(":memory:", check_same_thread=False)
        self._fts_lock = Lock()
        self._fts.execute(
            "CREATE VIRTUAL TABLE schema_fts USING fts5(field_name UNINDEXED, search_text)"
        )
        self._fts.executemany(
            "INSERT INTO schema_fts(field_name, search_text) VALUES (?, ?)",
            [(document.field_name, document.search_text) for document in self.documents],
        )

    def retrieve(self, question: str) -> RetrievalResult:
        lexical_ranks = self._lexical_ranks(question)
        semantic_ranks: dict[str, int] = {}
        semantic_used = False
        if self.embedding_provider is not None:
            try:
                semantic_ranks = self._semantic_ranks(question)
                semantic_used = bool(semantic_ranks)
            except EmbeddingError:
                # Query embeddings are optional at runtime because BM25 remains
                # deterministic and can keep the local demo usable.
                semantic_ranks = {}

        scores = self._rrf_scores(lexical_ranks, semantic_ranks)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        candidates = [
            (field_name, score)
            for field_name, score in ranked
            if score >= self.min_score
        ]
        ambiguous = self._ambiguous(question, candidates)

        selected = [field_name for field_name, _ in candidates[: self.top_k]]
        schema = self._compact_schema(selected)
        return RetrievalResult(
            decision="proceed",
            schema=tuple(schema),
            selected_fields=tuple(selected),
            scores=dict(scores),
            ambiguous=ambiguous,
            clarification_options=tuple(
                self._clarification_option(name) for name in selected[:3]
            ),
            semantic_used=semantic_used,
            schema_chars=len(json.dumps(schema, separators=(",", ":"))),
        )

    def schema_for_fields(
        self,
        field_names: Sequence[str],
    ) -> tuple[Mapping[str, Any], ...]:
        """Build schema context for fields selected from a clarification."""
        names = [str(name).strip() for name in field_names if str(name).strip()]
        unknown = sorted(set(names) - set(self._documents_by_field))
        if unknown:
            raise SchemaRetrievalError(
                f"Clarification selected unknown fields: {unknown}"
            )
        return tuple(self._compact_schema(names))

    def _clarification_option(self, field_name: str) -> ClarificationOption:
        field = self._documents_by_field[field_name].field
        return ClarificationOption(
            id=field_name,
            label=field_name.replace("_", " ").replace("-", " ").strip().title(),
            description=str(field["description"]),
        )

    def _documents(self, catalog: Any) -> tuple[SchemaDocument, ...]:
        fields = catalog.prompt_schema()
        fallback_texts = build_field_search_texts(catalog)
        documents: list[SchemaDocument] = []
        for field in fields:
            name = str(field["name"])
            cached = self.embedding_cache.get(name)
            search_text = (
                cached.search_text
                if cached is not None and cached.search_text.strip()
                else fallback_texts[name]
            )
            documents.append(
                SchemaDocument(
                    field_name=name,
                    field=field,
                    search_text=search_text,
                )
            )
        return tuple(documents)

    def _lexical_ranks(self, question: str) -> dict[str, int]:
        tokens = [
            token
            for token in re.findall(r"[a-z0-9]+", question.casefold())
            if token not in STOP_WORDS and len(token) > 1
        ]
        if not tokens:
            return {}
        match = " OR ".join(f'"{token}"' for token in dict.fromkeys(tokens))
        with self._fts_lock:
            rows = self._fts.execute(
                "SELECT field_name, bm25(schema_fts) AS rank "
                "FROM schema_fts WHERE schema_fts MATCH ? ORDER BY rank, field_name",
                (match,),
            ).fetchall()
        return {
            str(field_name): rank
            for rank, (field_name, _) in enumerate(rows, start=1)
        }

    def _semantic_ranks(self, question: str) -> dict[str, int]:
        if self.embedding_provider is None:
            return {}
        query_vector = self.embedding_provider.embed_query(question)
        scored: list[tuple[str, float]] = []
        for document in self.documents:
            cached = self.embedding_cache.get(document.field_name)
            if cached is None:
                continue
            scored.append(
                (
                    document.field_name,
                    self._cosine(query_vector, cached.embedding),
                )
            )
        if not scored:
            return {}
        scored.sort(key=lambda item: (-item[1], item[0]))
        return {
            field_name: rank
            for rank, (field_name, _) in enumerate(scored, start=1)
        }

    def _rrf_scores(
        self,
        lexical_ranks: Mapping[str, int],
        semantic_ranks: Mapping[str, int],
    ) -> dict[str, float]:
        raw: dict[str, float] = {}
        for ranks in (lexical_ranks, semantic_ranks):
            for field_name, rank in ranks.items():
                raw[field_name] = raw.get(field_name, 0.0) + 1.0 / (
                    self.rrf_k + rank
                )
        if not raw:
            return {}
        maximum = max(raw.values())
        return {
            field_name: score / maximum
            for field_name, score in raw.items()
        }

    @staticmethod
    def _cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
        if len(left) != len(right) or not left:
            raise EmbeddingError("Embedding vector dimensions do not match")
        dot = sum(a * b for a, b in zip(left, right))
        left_norm = math.sqrt(sum(value * value for value in left))
        right_norm = math.sqrt(sum(value * value for value in right))
        if left_norm == 0 or right_norm == 0:
            raise EmbeddingError("Embedding vector cannot be zero")
        return dot / (left_norm * right_norm)

    def _ambiguous(
        self,
        question: str,
        candidates: list[tuple[str, float]],
    ) -> bool:
        if len(candidates) < 2:
            return False
        tokens = set(re.findall(r"[a-z0-9-]+", question.casefold()))
        if not tokens & AMBIGUITY_TERMS:
            return False
        return candidates[0][1] - candidates[1][1] < self.ambiguity_margin

    def _compact_schema(self, selected: list[str]) -> list[Mapping[str, Any]]:
        core_names = ("row_id", "county_code", "county_name", "activity_year")
        fields: list[Mapping[str, Any]] = []
        seen: set[str] = set()
        for name in (*core_names, *selected):
            document = self._documents_by_field.get(name)
            if document is not None and name not in seen:
                fields.append(document.field)
                seen.add(name)

        while (
            len(json.dumps(fields, ensure_ascii=False, separators=(",", ":")))
            > self.max_schema_chars
            and selected
        ):
            selected.pop()
            fields = []
            seen = set()
            for name in (*core_names, *selected):
                document = self._documents_by_field.get(name)
                if document is not None and name not in seen:
                    fields.append(document.field)
                    seen.add(name)
        if len(json.dumps(fields, separators=(",", ":"))) > self.max_schema_chars:
            raise SchemaRetrievalError("Core schema exceeds the provider prompt budget")
        return fields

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
