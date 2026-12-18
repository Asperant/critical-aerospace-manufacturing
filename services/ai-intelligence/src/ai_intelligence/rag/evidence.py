"""Typed documentary and operational Evidence values for IC-AI-001."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, TypeAlias

from cap_rag_corpus_registry.records import DocumentVersionRecord

from ai_intelligence.rag.provenance import DocumentaryCitation
from ai_intelligence.rag.retrieval import RetrievalError, RetrievalMode


class EvidenceClass(StrEnum):
    DOCUMENTARY = "DOCUMENTARY"
    OPERATIONAL = "OPERATIONAL"


class OperationalSourceType(StrEnum):
    CORE_FACT = "CORE_FACT"
    SIMULATOR_OPERATIONAL = "SIMULATOR_OPERATIONAL"
    VISION_OBSERVATION = "VISION_OBSERVATION"
    GENEALOGY_RECORD = "GENEALOGY_RECORD"
    TELEMETRY_SUMMARY = "TELEMETRY_SUMMARY"
    MAINTENANCE_RECORD = "MAINTENANCE_RECORD"
    TWIN_PROJECTION = "TWIN_PROJECTION"


def _required(value: str, name: str) -> None:
    if not value.strip():
        raise RetrievalError(f"{name} is required")


def _aware(value: datetime, name: str) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise RetrievalError(f"{name} must include a timezone")
    return value.astimezone(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class DocumentaryEvidence:
    """A source citation; documentary content cannot become an observation."""

    citation: DocumentaryCitation
    document_version: DocumentVersionRecord
    retrieval_method: RetrievalMode
    retrieval_profile_id: str
    rank: int
    relevance_score: float
    excerpt: str

    def __post_init__(self) -> None:
        if self.citation.evidence_type != EvidenceClass.DOCUMENTARY.value:
            raise RetrievalError("document citation has a non-documentary type")
        if (
            self.document_version.document_version_id
            != self.citation.document_version_id
        ):
            raise RetrievalError("citation and DocumentVersion identities differ")
        if (
            hashlib.sha256(self.excerpt.encode("utf-8")).hexdigest()
            != self.citation.content_sha256
        ):
            raise RetrievalError("documentary excerpt differs from cited chunk content")
        _required(self.retrieval_profile_id, "retrieval_profile_id")
        if self.rank <= 0:
            raise RetrievalError("retrieval rank must be positive")
        if not math.isfinite(self.relevance_score):
            raise RetrievalError("retrieval score must be finite")
        if not self.excerpt.strip():
            raise RetrievalError("documentary excerpt must not be empty")

    @property
    def evidence_id(self) -> str:
        return self.citation.citation_id

    def to_payload(self) -> dict[str, Any]:
        version = self.document_version
        return {
            "evidence_class": EvidenceClass.DOCUMENTARY.value,
            "evidence_id": self.evidence_id,
            "corpus_version_id": self.citation.corpus_version_id,
            "document_id": version.document_id,
            "document_version_id": version.document_version_id,
            "chunk_id": self.citation.chunk_id,
            "section_path": list(self.citation.section_path),
            "source_location": self.citation.source_location,
            "authority_class": version.authority_class,
            "effective_status": version.lifecycle.value,
            "retrieval_method": self.retrieval_method.value,
            "rank": self.rank,
            "relevance_score": self.relevance_score,
            "score_semantics": "RELEVANCE_ONLY",
            "content_sha256": self.citation.content_sha256,
            "excerpt": self.excerpt,
            "retrieval_profile_id": self.retrieval_profile_id,
        }


@dataclass(frozen=True, slots=True)
class OperationalEvidence:
    """A typed reference to an existing operational observation or projection."""

    evidence_id: str
    source_type: OperationalSourceType
    source_reference: str
    source_revision: str
    world_id: str
    observed_at: datetime
    summary: str

    def __post_init__(self) -> None:
        for field_name in (
            "evidence_id",
            "source_reference",
            "source_revision",
            "world_id",
            "summary",
        ):
            _required(getattr(self, field_name), field_name)
        _aware(self.observed_at, "observed_at")

    def to_payload(self) -> dict[str, Any]:
        return {
            "evidence_class": EvidenceClass.OPERATIONAL.value,
            "evidence_id": self.evidence_id,
            "source_type": self.source_type.value,
            "source_reference": self.source_reference,
            "source_revision": self.source_revision,
            "world_id": self.world_id,
            "observed_at": _aware(self.observed_at, "observed_at"),
            "summary": self.summary,
        }


Evidence: TypeAlias = DocumentaryEvidence | OperationalEvidence


def evidence_payload(value: Evidence) -> dict[str, Any]:
    """Return the strict IC-AI-001 representation for one evidence subtype."""
    if isinstance(value, DocumentaryEvidence | OperationalEvidence):
        return value.to_payload()
    raise RetrievalError("unsupported Evidence subtype")
