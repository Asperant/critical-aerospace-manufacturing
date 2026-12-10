"""Default current-corpus eligibility and untrusted-document context policy."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
)
from qdrant_client import models

from ai_intelligence.rag.retrieval import (
    DenseEncoder,
    QdrantRetriever,
    RetrievalEntry,
    RetrievalError,
    RetrievalProfile,
    RetrievalResult,
    SparseVocabulary,
)


def _epoch_ms(value: datetime) -> int:
    if value.tzinfo is None or value.utcoffset() is None:
        raise RetrievalError("eligibility timestamps must include a timezone")
    return int(value.astimezone(UTC).timestamp() * 1000)


@dataclass(frozen=True, slots=True)
class DocumentEligibility:
    """Search metadata projected from one canonical DocumentVersion record."""

    document_version_id: str
    rights_status: str
    lifecycle: str
    effective_from: datetime
    effective_to: datetime | None
    authority_class: str
    source_origin: str

    @classmethod
    def from_registry_record(cls, record: DocumentVersionRecord) -> DocumentEligibility:
        return cls(
            document_version_id=record.document_version_id,
            rights_status=record.rights_status,
            lifecycle=record.lifecycle.value,
            effective_from=record.effective_from,
            effective_to=record.effective_to,
            authority_class=record.authority_class,
            source_origin=record.source_origin,
        )

    def payload(self) -> dict[str, Any]:
        if self.rights_status != "APPROVED":
            raise RetrievalError("document rights are not approved")
        if self.lifecycle not in {
            "REVIEWED",
            "ACTIVE",
            "SUPERSEDED",
            "RETIRED",
            "DRAFT",
        }:
            raise RetrievalError("unknown document lifecycle")
        if self.authority_class not in {
            "AUTHORITATIVE_POLICY",
            "AUTHORITATIVE_PROCEDURE",
            "REFERENCE_MANUAL",
            "INTERNAL_RUNBOOK",
            "HISTORICAL_RECORD",
            "INFORMATIVE_REFERENCE",
        }:
            raise RetrievalError("unknown document authority class")
        if self.source_origin == "ORACLE":
            raise RetrievalError(
                "Oracle-origin documents are never operationally eligible"
            )
        return {
            "rights_status": self.rights_status,
            "document_lifecycle": self.lifecycle,
            "effective_from_epoch_ms": _epoch_ms(self.effective_from),
            "effective_to_epoch_ms": (
                _epoch_ms(self.effective_to) if self.effective_to is not None else None
            ),
            "authority_class": self.authority_class,
            "source_origin": self.source_origin,
        }


@dataclass(frozen=True, slots=True)
class RetrievalEligibilityPolicy:
    """Build the mandatory default-current eligibility filter for Qdrant."""

    as_of: datetime

    def __post_init__(self) -> None:
        if self.as_of.tzinfo is None or self.as_of.utcoffset() is None:
            raise RetrievalError("retrieval as_of must include a timezone")

    def query_filter(self) -> models.Filter:
        timestamp = _epoch_ms(self.as_of)
        return models.Filter(
            must=[
                models.FieldCondition(
                    key="rights_status",
                    match=models.MatchValue(value="APPROVED"),
                ),
                models.FieldCondition(
                    key="document_lifecycle",
                    match=models.MatchValue(value="ACTIVE"),
                ),
                models.FieldCondition(
                    key="effective_from_epoch_ms",
                    range=models.Range(lte=timestamp),
                ),
            ],
            should=[
                models.FieldCondition(key="effective_to_epoch_ms", is_null=True),
                models.FieldCondition(
                    key="effective_to_epoch_ms",
                    range=models.Range(gt=timestamp),
                ),
            ],
        )


class PolicyBoundRetriever:
    """Apply mandatory eligibility to every search and preserve corpus scope."""

    def __init__(self, retriever: QdrantRetriever) -> None:
        self._retriever = retriever

    @staticmethod
    def bind_entries(
        *,
        corpus: CorpusVersionRecord,
        chunks: Sequence[KnowledgeChunkRecord],
        versions: Mapping[str, DocumentVersionRecord],
    ) -> tuple[RetrievalEntry, ...]:
        members = set(corpus.document_version_ids)
        entries: list[RetrievalEntry] = []
        for chunk in chunks:
            version_id = chunk.document_version_id
            if version_id not in members:
                raise RetrievalError("chunk is outside exact CorpusVersion membership")
            version = versions.get(version_id)
            if version is None or version.document_version_id != version_id:
                raise RetrievalError(
                    "canonical eligibility record is missing or mismatched"
                )
            eligibility = DocumentEligibility.from_registry_record(version)
            fields = eligibility.payload()
            entries.append(RetrievalEntry(chunk, fields))
        if not entries:
            raise RetrievalError("cannot bind an empty eligible corpus")
        return tuple(entries)

    def retrieve(
        self,
        *,
        query: str,
        profile: RetrievalProfile,
        vocabulary: SparseVocabulary,
        encoder: DenseEncoder | None,
        policy: RetrievalEligibilityPolicy,
        filters: models.Filter | None = None,
    ) -> RetrievalResult:
        required = policy.query_filter()
        combined = (
            required if filters is None else models.Filter(must=[required, filters])
        )
        return self._retriever.retrieve(
            query=query,
            profile=profile,
            vocabulary=vocabulary,
            encoder=encoder,
            filters=combined,
        )


@dataclass(frozen=True, slots=True)
class UntrustedDocument:
    """Retrieved content represented as data, without policy/instruction fields."""

    citation_id: str
    content_sha256: str
    content: str

    def __post_init__(self) -> None:
        if not self.citation_id.strip() or not self.content.strip():
            raise RetrievalError("untrusted document requires citation and content")
        if len(self.content_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in self.content_sha256
        ):
            raise RetrievalError("untrusted document content hash is invalid")
        if (
            hashlib.sha256(self.content.encode("utf-8")).hexdigest()
            != self.content_sha256
        ):
            raise RetrievalError(
                "untrusted document does not match its cited content hash"
            )


def assemble_untrusted_document_data(
    documents: Sequence[UntrustedDocument],
) -> str:
    """Serialize references separately from trusted system/policy instructions."""
    return json.dumps(
        {
            "schema": "untrusted-document-data/v1",
            "instruction_authority": "NONE",
            "documents": [
                {
                    "citation_id": item.citation_id,
                    "content_sha256": item.content_sha256,
                    "content": item.content,
                }
                for item in documents
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
