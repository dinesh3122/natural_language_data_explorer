"""Rank schema fields and build compact query context."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Mapping, Sequence

from ..providers.embeddings import EmbeddingError, EmbeddingProvider
from .embedding_cache import CachedColumnEmbedding
from .errors import SchemaRetrievalError
from .schema_search import build_field_search_texts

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
            [
                (document.field_name, document.search_text)
                for document in self.documents
            ],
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

        ranked_names = [field_name for field_name, _ in candidates[: self.top_k]]
        schema = self._compact_schema(ranked_names)
        packed = {field["name"] for field in schema}
        selected = [name for name in ranked_names if name in packed]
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
            schema_chars=len(
                json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
            ),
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
        fields = self._compact_schema(list(dict.fromkeys(names))[: self.top_k])
        if names and names[0] not in {field["name"] for field in fields}:
            raise SchemaRetrievalError(
                "Selected field exceeds the provider prompt budget"
            )
        return tuple(fields)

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
            str(field_name): rank for rank, (field_name, _) in enumerate(rows, start=1)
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
            field_name: rank for rank, (field_name, _) in enumerate(scored, start=1)
        }

    def _rrf_scores(
        self,
        lexical_ranks: Mapping[str, int],
        semantic_ranks: Mapping[str, int],
    ) -> dict[str, float]:
        raw: dict[str, float] = {}
        for ranks in (lexical_ranks, semantic_ranks):
            for field_name, rank in ranks.items():
                raw[field_name] = raw.get(field_name, 0.0) + 1.0 / (self.rrf_k + rank)
        if not raw:
            return {}
        maximum = max(raw.values())
        return {field_name: score / maximum for field_name, score in raw.items()}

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
        core_names = (
            "row_id",
            "county_code",
            "county_name",
            "activity_year",
            "action_taken_label",
        )
        fields: list[Mapping[str, Any]] = []
        chars = 2  # JSON array brackets
        for name in dict.fromkeys((*core_names, *selected)):
            document = self._documents_by_field.get(name)
            if document is None:
                continue
            field = document.field
            if field.get("query_value_type") == "label" and "published_values" in field:
                field = dict(field)
                field["published_labels"] = [
                    item["label"] for item in field.pop("published_values")
                ]
            chars += len(
                json.dumps(field, ensure_ascii=False, separators=(",", ":"))
            ) + bool(fields)
            if chars > self.max_schema_chars:
                if name in core_names:
                    raise SchemaRetrievalError(
                        "Core schema exceeds the provider prompt budget"
                    )
                break
            fields.append(field)
        return fields
