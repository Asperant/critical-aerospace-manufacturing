"""Version-bound sparse, dense and Qdrant-native hybrid retrieval.

PostgreSQL remains canonical for corpus metadata. Qdrant only stores a
rebuildable projection, and this module never generates operational facts or
mutates manufacturing state.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import unicodedata
from bisect import bisect_left
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol
from uuid import NAMESPACE_URL, uuid5

from cap_rag_corpus_registry.records import CorpusVersionRecord, KnowledgeChunkRecord
from qdrant_client import QdrantClient, models


class RetrievalError(ValueError):
    """A retrieval profile, corpus binding or Qdrant result is invalid."""


class RetrievalMode(StrEnum):
    SPARSE = "SPARSE"
    DENSE = "DENSE"
    HYBRID = "HYBRID"


@dataclass(frozen=True, slots=True)
class SparseVocabulary:
    """Deterministic token-to-index map for one exact CorpusVersion.

    The tokenizer is deliberately versioned and conservative: it preserves
    complete identifiers (including embedded '-', '_', '.', and '/') and does
    not stem or remove stopwords. These settings remain an experiment profile,
    not a claim that this is the final evaluation tokenizer.
    """

    corpus_version_id: str
    tokens: tuple[str, ...]
    tokenizer_version: str = "nfkc-casefold-identifier-v1"

    def __post_init__(self) -> None:
        if not self.corpus_version_id.strip():
            raise RetrievalError("corpus_version_id is required")
        if self.tokenizer_version != "nfkc-casefold-identifier-v1":
            raise RetrievalError("unsupported sparse tokenizer version")
        if tuple(sorted(set(self.tokens))) != self.tokens:
            raise RetrievalError("vocabulary tokens must be a sorted unique tuple")
        if any(not token for token in self.tokens):
            raise RetrievalError("vocabulary tokens must not be empty")

    @staticmethod
    def tokenize(text: str) -> tuple[str, ...]:
        normalized = unicodedata.normalize("NFKC", text).casefold()
        return tuple(re.findall(r"[\w]+(?:[._/-][\w]+)*", normalized, re.UNICODE))

    @classmethod
    def from_chunks(
        cls,
        corpus_version_id: str,
        chunks: Sequence[KnowledgeChunkRecord],
    ) -> SparseVocabulary:
        if not chunks:
            raise RetrievalError("cannot build a vocabulary from an empty corpus")
        tokens = sorted(
            {token for chunk in chunks for token in cls.tokenize(chunk.content)}
        )
        if not tokens:
            raise RetrievalError("corpus contains no searchable tokens")
        return cls(corpus_version_id=corpus_version_id, tokens=tuple(tokens))

    @property
    def vocabulary_id(self) -> str:
        encoded = json.dumps(
            {
                "corpus_version_id": self.corpus_version_id,
                "tokenizer_version": self.tokenizer_version,
                "tokens": self.tokens,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return f"sv_{hashlib.sha256(encoded).hexdigest()}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "sparse-vocabulary/v1",
            "vocabulary_id": self.vocabulary_id,
            "corpus_version_id": self.corpus_version_id,
            "tokenizer_version": self.tokenizer_version,
            "tokens": list(self.tokens),
        }

    def to_json(self) -> str:
        return (
            json.dumps(
                self.to_dict(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> SparseVocabulary:
        if not isinstance(payload, Mapping):
            raise RetrievalError("sparse vocabulary artifact must be a mapping")
        if payload.get("schema") != "sparse-vocabulary/v1":
            raise RetrievalError("unsupported sparse vocabulary schema")
        corpus_version_id = payload.get("corpus_version_id")
        tokenizer_version = payload.get("tokenizer_version")
        raw_tokens = payload.get("tokens")
        if not isinstance(corpus_version_id, str) or not isinstance(
            tokenizer_version, str
        ):
            raise RetrievalError("sparse vocabulary identity fields must be strings")
        if not isinstance(raw_tokens, list) or any(
            not isinstance(item, str) for item in raw_tokens
        ):
            raise RetrievalError("sparse vocabulary tokens must be a list of strings")
        vocab = cls(
            corpus_version_id=corpus_version_id,
            tokens=tuple(raw_tokens),
            tokenizer_version=tokenizer_version,
        )
        expected_id = payload.get("vocabulary_id")
        if expected_id is not None and expected_id != vocab.vocabulary_id:
            raise RetrievalError("sparse vocabulary_id does not match canonical hash")
        return vocab

    @classmethod
    def from_json(cls, raw: str) -> SparseVocabulary:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RetrievalError("sparse vocabulary JSON is invalid") from exc
        return cls.from_dict(payload)

    def encode(self, text: str) -> models.SparseVector | None:
        counts = Counter(self.tokenize(text))
        selected: list[tuple[int, int]] = []
        for token, count in counts.items():
            position = bisect_left(self.tokens, token)
            if position < len(self.tokens) and self.tokens[position] == token:
                selected.append((position + 1, count))
        selected.sort()
        if not selected:
            return None
        return models.SparseVector(
            indices=[index for index, _ in selected],
            values=[float(count) for _, count in selected],
        )


class DenseEncoder(Protocol):
    """Injected embedding implementation; model selection stays explicit."""

    @property
    def model_id(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


@dataclass(frozen=True, slots=True)
class RetrievalProfile:
    """Immutable retrieval settings bound to one corpus and embedding identity."""

    corpus_version_id: str
    collection_name: str
    mode: RetrievalMode
    sparse_vocabulary_id: str
    dense_model_id: str
    dense_model_version: str
    dense_dimensions: int
    top_k: int = 5
    candidate_k: int = 20
    fusion: str = "RRF"
    dense_weight: float | None = None
    sparse_weight: float | None = None
    rrf_k: int = 60
    profile_schema: str = "retrieval-profile/v1"

    def __post_init__(self) -> None:
        for name in (
            "corpus_version_id",
            "collection_name",
            "sparse_vocabulary_id",
            "dense_model_id",
            "dense_model_version",
        ):
            if not getattr(self, name).strip():
                raise RetrievalError(f"{name} is required")
        if self.profile_schema != "retrieval-profile/v1":
            raise RetrievalError("unsupported retrieval profile schema")
        if self.dense_dimensions <= 0:
            raise RetrievalError("dense_dimensions must be positive")
        if self.top_k <= 0 or self.candidate_k < self.top_k:
            raise RetrievalError("candidate_k must be >= top_k > 0")
        if self.fusion == "RRF":
            if self.dense_weight is not None or self.sparse_weight is not None:
                raise RetrievalError(
                    "dense_weight and sparse_weight are only valid for WEIGHTED_RRF"
                )
        elif self.fusion == "WEIGHTED_RRF":
            if self.dense_weight is None or self.sparse_weight is None:
                raise RetrievalError(
                    "WEIGHTED_RRF requires explicit dense_weight and sparse_weight"
                )
            if (
                not math.isfinite(self.dense_weight)
                or not math.isfinite(self.sparse_weight)
                or self.dense_weight <= 0.0
                or self.sparse_weight < 0.0
                or not math.isclose(
                    self.dense_weight + self.sparse_weight,
                    1.0,
                    rel_tol=1e-6,
                    abs_tol=1e-6,
                )
            ):
                raise RetrievalError(
                    "WEIGHTED_RRF requires finite weights summing to 1.0 with dense_weight > 0"
                )
            if self.rrf_k <= 0:
                raise RetrievalError("rrf_k must be positive")
        else:
            raise RetrievalError("only RRF and WEIGHTED_RRF fusion are supported")
        if self.collection_name != self.collection_for(
            self.corpus_version_id,
            self.sparse_vocabulary_id,
            self.dense_model_id,
            self.dense_model_version,
            self.dense_dimensions,
        ):
            raise RetrievalError(
                "collection name must bind corpus, sparse vocabulary and dense model"
            )

    @staticmethod
    def collection_for(
        corpus_version_id: str,
        sparse_vocabulary_id: str,
        dense_model_id: str,
        dense_model_version: str,
        dense_dimensions: int,
    ) -> str:
        identity = json.dumps(
            [
                corpus_version_id,
                sparse_vocabulary_id,
                dense_model_id,
                dense_model_version,
                dense_dimensions,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return f"rag-{hashlib.sha256(identity).hexdigest()[:24]}"

    @property
    def profile_id(self) -> str:
        canonical = json.dumps(
            self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return f"rp_{hashlib.sha256(canonical).hexdigest()}"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": self.profile_schema,
            "corpus_version_id": self.corpus_version_id,
            "collection_name": self.collection_name,
            "mode": self.mode.value,
            "sparse_vocabulary_id": self.sparse_vocabulary_id,
            "dense_model_id": self.dense_model_id,
            "dense_model_version": self.dense_model_version,
            "dense_dimensions": self.dense_dimensions,
            "top_k": self.top_k,
            "candidate_k": self.candidate_k,
            "fusion": self.fusion,
        }
        if self.fusion == "WEIGHTED_RRF":
            payload["dense_weight"] = self.dense_weight
            payload["sparse_weight"] = self.sparse_weight
            payload["rrf_k"] = self.rrf_k
        return payload

    def to_artifact_dict(self) -> dict[str, Any]:
        """Serialize the immutable RetrievalProfile with its canonical profile_id."""
        payload = self.to_dict()
        payload["profile_id"] = self.profile_id
        return payload

    def to_json(self) -> str:
        return (
            json.dumps(
                self.to_artifact_dict(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> RetrievalProfile:
        """Deserialize and validate an immutable RetrievalProfile artifact."""
        if not isinstance(payload, Mapping):
            raise RetrievalError("retrieval profile artifact must be a mapping")
        raw_mode = payload.get("mode")
        if not isinstance(raw_mode, str):
            raise RetrievalError("retrieval profile mode must be a string")
        try:
            mode = RetrievalMode(raw_mode)
        except ValueError as exc:
            raise RetrievalError(f"unsupported retrieval mode: {raw_mode}") from exc
        required_str = (
            "schema",
            "corpus_version_id",
            "collection_name",
            "sparse_vocabulary_id",
            "dense_model_id",
            "dense_model_version",
            "fusion",
        )
        for field_name in required_str:
            if not isinstance(payload.get(field_name), str):
                raise RetrievalError(f"{field_name} must be a string")
        for int_field in ("dense_dimensions", "top_k", "candidate_k"):
            val = payload.get(int_field)
            if isinstance(val, bool) or not isinstance(val, int):
                raise RetrievalError(f"{int_field} must be an integer")
        dense_weight = payload.get("dense_weight")
        sparse_weight = payload.get("sparse_weight")
        rrf_k = payload.get("rrf_k", 60)
        if dense_weight is not None and (
            isinstance(dense_weight, bool) or not isinstance(dense_weight, int | float)
        ):
            raise RetrievalError("dense_weight must be a number")
        if sparse_weight is not None and (
            isinstance(sparse_weight, bool)
            or not isinstance(sparse_weight, int | float)
        ):
            raise RetrievalError("sparse_weight must be a number")
        if isinstance(rrf_k, bool) or not isinstance(rrf_k, int):
            raise RetrievalError("rrf_k must be an integer")
        profile = cls(
            corpus_version_id=str(payload["corpus_version_id"]),
            collection_name=str(payload["collection_name"]),
            mode=mode,
            sparse_vocabulary_id=str(payload["sparse_vocabulary_id"]),
            dense_model_id=str(payload["dense_model_id"]),
            dense_model_version=str(payload["dense_model_version"]),
            dense_dimensions=int(payload["dense_dimensions"]),
            top_k=int(payload["top_k"]),
            candidate_k=int(payload["candidate_k"]),
            fusion=str(payload["fusion"]),
            dense_weight=None if dense_weight is None else float(dense_weight),
            sparse_weight=None if sparse_weight is None else float(sparse_weight),
            rrf_k=int(rrf_k),
            profile_schema=str(payload["schema"]),
        )
        expected_id = payload.get("profile_id")
        if expected_id is not None and expected_id != profile.profile_id:
            raise RetrievalError("retrieval profile_id does not match canonical hash")
        return profile

    @classmethod
    def from_json(cls, raw: str) -> RetrievalProfile:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RetrievalError("retrieval profile JSON is invalid") from exc
        return cls.from_dict(payload)


@dataclass(frozen=True, slots=True)
class RetrievalEntry:
    """A canonical chunk plus non-authoritative Qdrant payload metadata."""

    chunk: KnowledgeChunkRecord
    metadata: Mapping[str, Any]

    def __post_init__(self) -> None:
        reserved = {
            "corpus_version_id",
            "document_version_id",
            "chunk_id",
            "content",
            "content_sha256",
            "section_path",
            "ordinal",
            "source_location",
            "chunk_policy_version",
        }
        if reserved.intersection(self.metadata):
            raise RetrievalError("metadata cannot override canonical chunk fields")
        try:
            json.dumps(dict(self.metadata), ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise RetrievalError("metadata must be JSON serializable") from exc


@dataclass(frozen=True, slots=True)
class SearchHit:
    point_id: str
    score: float
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    profile_id: str
    corpus_version_id: str
    mode: RetrievalMode
    elapsed_ms: float
    hits: tuple[SearchHit, ...]


def summarize_latencies_ms(samples: Sequence[float]) -> dict[str, float]:
    """Compute deterministic latency quantiles (ms) for NFR-PERF-006 reporting."""
    if not samples:
        raise RetrievalError("at least one latency sample is required")
    ordered = sorted(float(value) for value in samples)
    if any(not math.isfinite(value) or value < 0 for value in ordered):
        raise RetrievalError("latency samples must be finite and non-negative")
    count = len(ordered)

    def _percentile(fraction: float) -> float:
        if count == 1:
            return ordered[0]
        rank = fraction * (count - 1)
        lower = math.floor(rank)
        upper = math.ceil(rank)
        if lower == upper:
            return ordered[lower]
        weight = rank - lower
        return ordered[lower] * (1.0 - weight) + ordered[upper] * weight

    return {
        "count": float(count),
        "min_ms": ordered[0],
        "p50_ms": _percentile(0.50),
        "p95_ms": _percentile(0.95),
        "max_ms": ordered[-1],
    }


class QdrantRetriever:
    """Indexes an exact corpus snapshot and queries Qdrant's named vectors."""

    _DENSE_VECTOR = "dense"
    _SPARSE_VECTOR = "lexical"

    def __init__(self, client: QdrantClient) -> None:
        self._client = client

    def ensure_collection(self, profile: RetrievalProfile) -> None:
        if self._client.collection_exists(profile.collection_name):
            info = self._client.get_collection(profile.collection_name)
            vectors = info.config.params.vectors
            sparse = info.config.params.sparse_vectors
            if not isinstance(vectors, dict) or self._DENSE_VECTOR not in vectors:
                raise RetrievalError("existing collection lacks the named dense vector")
            if vectors[self._DENSE_VECTOR].size != profile.dense_dimensions:
                raise RetrievalError(
                    "collection dense dimension conflicts with profile"
                )
            if not isinstance(sparse, dict) or self._SPARSE_VECTOR not in sparse:
                raise RetrievalError(
                    "existing collection lacks the named sparse vector"
                )
            return
        self._client.create_collection(
            collection_name=profile.collection_name,
            vectors_config={
                self._DENSE_VECTOR: models.VectorParams(
                    size=profile.dense_dimensions,
                    distance=models.Distance.COSINE,
                )
            },
            sparse_vectors_config={
                self._SPARSE_VECTOR: models.SparseVectorParams(
                    modifier=models.Modifier.IDF
                )
            },
        )
        self._client.create_payload_index(
            collection_name=profile.collection_name,
            field_name="corpus_version_id",
            field_schema=models.PayloadSchemaType.KEYWORD,
            wait=True,
        )

    @staticmethod
    def _validate_encoder(profile: RetrievalProfile, encoder: DenseEncoder) -> None:
        if (
            encoder.model_id != profile.dense_model_id
            or encoder.model_version != profile.dense_model_version
            or encoder.dimensions != profile.dense_dimensions
        ):
            raise RetrievalError("dense encoder identity does not match profile")

    def index_corpus(
        self,
        *,
        profile: RetrievalProfile,
        corpus: CorpusVersionRecord,
        entries: Sequence[RetrievalEntry],
        vocabulary: SparseVocabulary,
        encoder: DenseEncoder,
    ) -> int:
        if profile.corpus_version_id != corpus.corpus_version_id:
            raise RetrievalError("profile is bound to a different CorpusVersion")
        if vocabulary.corpus_version_id != corpus.corpus_version_id:
            raise RetrievalError(
                "sparse vocabulary is bound to a different CorpusVersion"
            )
        if profile.sparse_vocabulary_id != vocabulary.vocabulary_id:
            raise RetrievalError("sparse vocabulary identity does not match profile")
        self._validate_encoder(profile, encoder)
        if not entries:
            raise RetrievalError("cannot index an empty corpus")
        members = set(corpus.document_version_ids)
        if any(entry.chunk.document_version_id not in members for entry in entries):
            raise RetrievalError("chunk is outside exact CorpusVersion membership")

        self.ensure_collection(profile)
        vectors = encoder.embed([entry.chunk.content for entry in entries])
        if len(vectors) != len(entries):
            raise RetrievalError("dense encoder returned a different number of vectors")
        points: list[models.PointStruct] = []
        for entry, dense in zip(entries, vectors, strict=True):
            self._validate_dense(dense, profile.dense_dimensions)
            sparse = vocabulary.encode(entry.chunk.content)
            if sparse is None:
                raise RetrievalError(
                    f"chunk {entry.chunk.chunk_id} has no sparse terms"
                )
            chunk = entry.chunk
            payload: dict[str, Any] = {
                "corpus_version_id": corpus.corpus_version_id,
                "document_version_id": chunk.document_version_id,
                "chunk_id": chunk.chunk_id,
                "content": chunk.content,
                "content_sha256": chunk.content_sha256,
                "section_path": list(chunk.section_path),
                "ordinal": chunk.ordinal,
                "source_location": chunk.source_location,
                "chunk_policy_version": chunk.chunk_policy_version,
                **dict(entry.metadata),
            }
            point_id = str(
                uuid5(NAMESPACE_URL, f"{corpus.corpus_version_id}:{chunk.chunk_id}")
            )
            points.append(
                models.PointStruct(
                    id=point_id,
                    vector={
                        self._DENSE_VECTOR: list(dense),
                        self._SPARSE_VECTOR: sparse,
                    },
                    payload=payload,
                )
            )
        self._client.upsert(
            collection_name=profile.collection_name,
            points=points,
            wait=True,
        )
        return len(points)

    def count_corpus(self, profile: RetrievalProfile) -> int:
        """Count points for the exact CorpusVersion bound to this collection."""
        query_filter = self._query_filter(profile.corpus_version_id, None)
        return self._client.count(
            collection_name=profile.collection_name,
            count_filter=query_filter,
            exact=True,
        ).count

    @staticmethod
    def _validate_dense(vector: Sequence[float], dimensions: int) -> None:
        if len(vector) != dimensions:
            raise RetrievalError("dense vector dimension does not match profile")
        if any(not math.isfinite(float(value)) for value in vector):
            raise RetrievalError("dense vector contains a non-finite value")
        if not any(float(value) != 0 for value in vector):
            raise RetrievalError("dense vector must not be all zero")

    @staticmethod
    def _query_filter(
        corpus_version_id: str,
        additional: models.Filter | None,
    ) -> models.Filter:
        must: list[Any] = [
            models.FieldCondition(
                key="corpus_version_id",
                match=models.MatchValue(value=corpus_version_id),
            )
        ]
        if additional is not None:
            must.append(additional)
        return models.Filter(must=must)

    def retrieve(
        self,
        *,
        query: str,
        profile: RetrievalProfile,
        vocabulary: SparseVocabulary,
        encoder: DenseEncoder | None,
        filters: models.Filter | None = None,
    ) -> RetrievalResult:
        if not query.strip():
            raise RetrievalError("query must not be empty")
        if vocabulary.corpus_version_id != profile.corpus_version_id:
            raise RetrievalError(
                "query vocabulary is bound to a different CorpusVersion"
            )
        if vocabulary.vocabulary_id != profile.sparse_vocabulary_id:
            raise RetrievalError("query vocabulary identity does not match profile")
        if profile.mode is not RetrievalMode.SPARSE:
            if encoder is None:
                raise RetrievalError(
                    "dense encoder is required for this retrieval mode"
                )
            self._validate_encoder(profile, encoder)
        self.ensure_collection(profile)
        query_filter = self._query_filter(profile.corpus_version_id, filters)
        started = time.perf_counter()
        sparse = vocabulary.encode(query)
        dense: Sequence[float] | None = None
        if profile.mode is not RetrievalMode.SPARSE:
            assert encoder is not None
            dense_vectors = encoder.embed([query])
            if len(dense_vectors) != 1:
                raise RetrievalError("dense encoder must return one query vector")
            dense = dense_vectors[0]
            self._validate_dense(dense, profile.dense_dimensions)

        if profile.mode is RetrievalMode.SPARSE:
            if sparse is None:
                points = []
            else:
                points = self._client.query_points(
                    collection_name=profile.collection_name,
                    query=sparse,
                    using=self._SPARSE_VECTOR,
                    query_filter=query_filter,
                    limit=profile.top_k,
                    with_payload=True,
                ).points
        elif profile.mode is RetrievalMode.DENSE:
            points = self._client.query_points(
                collection_name=profile.collection_name,
                query=list(dense or ()),
                using=self._DENSE_VECTOR,
                query_filter=query_filter,
                limit=profile.top_k,
                with_payload=True,
            ).points
        elif profile.fusion == "WEIGHTED_RRF":
            assert profile.dense_weight is not None
            assert profile.sparse_weight is not None
            requests: list[models.QueryRequest] = [
                models.QueryRequest(
                    query=list(dense or ()),
                    using=self._DENSE_VECTOR,
                    filter=query_filter,
                    limit=profile.candidate_k,
                    with_payload=True,
                )
            ]
            if sparse is not None:
                requests.append(
                    models.QueryRequest(
                        query=sparse,
                        using=self._SPARSE_VECTOR,
                        filter=query_filter,
                        limit=profile.candidate_k,
                        with_payload=True,
                    )
                )
            responses = self._client.query_batch_points(
                collection_name=profile.collection_name,
                requests=requests,
            )
            dense_points = responses[0].points
            sparse_points = responses[1].points if len(responses) > 1 else []
            fused_scores: dict[str, float] = {}
            payloads_by_id: dict[str, dict[str, Any]] = {}
            for rank, pt in enumerate(dense_points, start=1):
                pid = str(pt.id)
                fused_scores[pid] = fused_scores.get(pid, 0.0) + (
                    profile.dense_weight / (profile.rrf_k + rank)
                )
                payloads_by_id[pid] = dict(pt.payload or {})
            for rank, pt in enumerate(sparse_points, start=1):
                pid = str(pt.id)
                fused_scores[pid] = fused_scores.get(pid, 0.0) + (
                    profile.sparse_weight / (profile.rrf_k + rank)
                )
                if pid not in payloads_by_id:
                    payloads_by_id[pid] = dict(pt.payload or {})
            ranked_ids = sorted(
                fused_scores,
                key=lambda pid: (-fused_scores[pid], pid),
            )[: profile.top_k]
            elapsed_ms = (time.perf_counter() - started) * 1000
            hits = tuple(
                SearchHit(
                    point_id=pid,
                    score=float(fused_scores[pid]),
                    payload=payloads_by_id[pid],
                )
                for pid in ranked_ids
            )
            if any(
                hit.payload.get("corpus_version_id") != profile.corpus_version_id
                for hit in hits
            ):
                raise RetrievalError(
                    "Qdrant returned a point outside the bound CorpusVersion"
                )
            return RetrievalResult(
                profile_id=profile.profile_id,
                corpus_version_id=profile.corpus_version_id,
                mode=profile.mode,
                elapsed_ms=elapsed_ms,
                hits=hits,
            )
        else:
            prefetch: list[models.Prefetch] = [
                models.Prefetch(
                    query=list(dense or ()),
                    using=self._DENSE_VECTOR,
                    limit=profile.candidate_k,
                    filter=query_filter,
                )
            ]
            if sparse is not None:
                prefetch.insert(
                    0,
                    models.Prefetch(
                        query=sparse,
                        using=self._SPARSE_VECTOR,
                        limit=profile.candidate_k,
                        filter=query_filter,
                    ),
                )
            points = self._client.query_points(
                collection_name=profile.collection_name,
                prefetch=prefetch,
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                query_filter=query_filter,
                limit=profile.top_k,
                with_payload=True,
            ).points
        elapsed_ms = (time.perf_counter() - started) * 1000
        hits = tuple(
            SearchHit(
                point_id=str(point.id),
                score=float(point.score),
                payload=dict(point.payload or {}),
            )
            for point in points
        )
        if any(
            hit.payload.get("corpus_version_id") != profile.corpus_version_id
            for hit in hits
        ):
            raise RetrievalError(
                "Qdrant returned a point outside the bound CorpusVersion"
            )
        return RetrievalResult(
            profile_id=profile.profile_id,
            corpus_version_id=profile.corpus_version_id,
            mode=profile.mode,
            elapsed_ms=elapsed_ms,
            hits=hits,
        )
