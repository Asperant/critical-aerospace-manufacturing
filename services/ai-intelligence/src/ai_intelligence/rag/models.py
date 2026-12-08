"""Canonical metadata value types for WP-RAG-001.

These records describe documentary evidence. They do not represent current
manufacturing state, executable policy, or permission to perform an operation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Self


class RAGMetadataError(ValueError):
    """A corpus record is incomplete or internally inconsistent."""


class SourceFamily(StrEnum):
    PROCESS_DOCUMENTATION = "PROCESS_DOCUMENTATION"
    EQUIPMENT_MANUALS = "EQUIPMENT_MANUALS"
    MAINTENANCE_PROCEDURES = "MAINTENANCE_PROCEDURES"
    QUALITY_PROCEDURES = "QUALITY_PROCEDURES"
    OPERATIONAL_RUNBOOKS = "OPERATIONAL_RUNBOOKS"
    HISTORICAL_INCIDENTS = "HISTORICAL_INCIDENTS"
    GOVERNANCE_POLICY_DOCUMENTATION = "GOVERNANCE_POLICY_DOCUMENTATION"
    PLATFORM_INTERNAL_DOCUMENTATION = "PLATFORM_INTERNAL_DOCUMENTATION"


class SourceOrigin(StrEnum):
    INTERNAL_SYNTHETIC = "INTERNAL_SYNTHETIC"
    PUBLIC_REFERENCE = "PUBLIC_REFERENCE"
    PROJECT_DOCUMENTATION = "PROJECT_DOCUMENTATION"
    GENERATED_RUNBOOK = "GENERATED_RUNBOOK"
    VENDOR_STYLE_SIMULATED = "VENDOR_STYLE_SIMULATED"


class AuthorityClass(StrEnum):
    AUTHORITATIVE_POLICY = "AUTHORITATIVE_POLICY"
    AUTHORITATIVE_PROCEDURE = "AUTHORITATIVE_PROCEDURE"
    REFERENCE_MANUAL = "REFERENCE_MANUAL"
    INTERNAL_RUNBOOK = "INTERNAL_RUNBOOK"
    HISTORICAL_RECORD = "HISTORICAL_RECORD"
    INFORMATIVE_REFERENCE = "INFORMATIVE_REFERENCE"


class RightsReviewStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    PROHIBITED = "PROHIBITED"


class DocumentLifecycle(StrEnum):
    DRAFT = "DRAFT"
    REVIEWED = "REVIEWED"
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    RETIRED = "RETIRED"


def _required(value: str, name: str) -> None:
    if not value.strip():
        raise RAGMetadataError(f"{name} must not be blank")


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise RAGMetadataError(f"{name} must include a timezone")


@dataclass(frozen=True, slots=True)
class SourceRights:
    """Ingestion-time rights review, kept separate from source authority.

    ``license_identifier`` and ``terms_reference`` deliberately remain open
    strings while the canonical corpus policy leaves exact sources and licenses
    undecided. An approved declaration must still carry review provenance.
    """

    status: RightsReviewStatus
    license_identifier: str | None = None
    terms_reference: str | None = None
    evidence_reference: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None

    def review_id(self, source_id: str) -> str:
        """Return a stable identity for this exact source-rights decision."""

        _required(source_id, "source_id")
        reviewed_at = (
            self.reviewed_at.astimezone(UTC).isoformat() if self.reviewed_at else None
        )
        identity = json.dumps(
            [
                source_id,
                self.status.value,
                self.license_identifier,
                self.terms_reference,
                self.evidence_reference,
                self.reviewed_by,
                reviewed_at,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return f"sr_{hashlib.sha256(identity).hexdigest()}"

    def require_ingestion_approval(self) -> None:
        if self.status is not RightsReviewStatus.APPROVED:
            raise RAGMetadataError("source rights are not approved for ingestion")
        if not (self.license_identifier or self.terms_reference):
            raise RAGMetadataError(
                "approved rights require a license or terms reference"
            )
        if any(
            value is not None and not value.strip()
            for value in (self.license_identifier, self.terms_reference)
        ):
            raise RAGMetadataError("rights references must not be blank")
        if (
            not self.evidence_reference
            or not self.reviewed_by
            or self.reviewed_at is None
        ):
            raise RAGMetadataError(
                "approved rights require attributable review evidence"
            )
        if not self.evidence_reference.strip() or not self.reviewed_by.strip():
            raise RAGMetadataError(
                "rights review evidence and reviewer must not be blank"
            )
        _aware(self.reviewed_at, "reviewed_at")


@dataclass(frozen=True, slots=True)
class KnowledgeSource:
    source_id: str
    family: SourceFamily
    origin: SourceOrigin
    authority_class: AuthorityClass
    rights: SourceRights

    def __post_init__(self) -> None:
        _required(self.source_id, "source_id")


@dataclass(frozen=True, slots=True)
class Document:
    """Logical documentary artifact, independent of an immutable version."""

    document_id: str
    source_id: str
    title: str

    def __post_init__(self) -> None:
        _required(self.document_id, "document_id")
        _required(self.source_id, "source_id")
        _required(self.title, "title")


@dataclass(frozen=True, slots=True)
class DocumentVersion:
    document_id: str
    version: str
    title: str
    source_id: str
    source_family: SourceFamily
    source_origin: SourceOrigin
    authority_class: AuthorityClass
    rights_review_status: RightsReviewStatus
    rights_review_id: str
    license_identifier: str | None
    terms_reference: str | None
    rights_evidence_reference: str
    rights_reviewed_by: str
    rights_reviewed_at: datetime
    effective_from: datetime
    effective_to: datetime | None
    lifecycle: DocumentLifecycle
    language: str
    content_sha256: str
    ingested_at: datetime
    raw_artifact_reference: str
    parser_version: str
    normalizer_version: str
    chunk_policy_version: str

    def __post_init__(self) -> None:
        for name in (
            "document_id",
            "version",
            "title",
            "source_id",
            "rights_evidence_reference",
            "rights_reviewed_by",
            "language",
            "raw_artifact_reference",
            "parser_version",
            "normalizer_version",
            "chunk_policy_version",
        ):
            _required(getattr(self, name), name)
        _aware(self.effective_from, "effective_from")
        _aware(self.ingested_at, "ingested_at")
        _aware(self.rights_reviewed_at, "rights_reviewed_at")
        if self.rights_review_status is not RightsReviewStatus.APPROVED:
            raise RAGMetadataError("DocumentVersion rights must be approved")
        if len(self.rights_review_id) != 67 or not self.rights_review_id.startswith(
            "sr_"
        ):
            raise RAGMetadataError("rights_review_id must be a stable source-review id")
        if not (self.license_identifier or self.terms_reference):
            raise RAGMetadataError(
                "DocumentVersion requires a license or terms reference"
            )
        review = SourceRights(
            status=self.rights_review_status,
            license_identifier=self.license_identifier,
            terms_reference=self.terms_reference,
            evidence_reference=self.rights_evidence_reference,
            reviewed_by=self.rights_reviewed_by,
            reviewed_at=self.rights_reviewed_at,
        )
        review.require_ingestion_approval()
        if self.rights_review_id != review.review_id(self.source_id):
            raise RAGMetadataError(
                "rights_review_id does not match its review metadata"
            )
        if self.effective_to is not None:
            _aware(self.effective_to, "effective_to")
            if self.effective_to <= self.effective_from:
                raise RAGMetadataError("effective_to must be later than effective_from")
        if len(self.content_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in self.content_sha256
        ):
            raise RAGMetadataError("content_sha256 must be a lowercase SHA-256 digest")

    @property
    def document_version_id(self) -> str:
        identity = json.dumps(
            [self.document_id, self.version], ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        return f"dv_{hashlib.sha256(identity).hexdigest()}"


@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    chunk_id: str
    document_version_id: str
    section_path: tuple[str, ...]
    ordinal: int
    identity_occurrence: int
    content: str
    content_sha256: str
    source_location: str | None
    chunk_policy_version: str

    def __post_init__(self) -> None:
        _required(self.chunk_id, "chunk_id")
        _required(self.document_version_id, "document_version_id")
        _required(self.content, "content")
        _required(self.chunk_policy_version, "chunk_policy_version")
        if self.ordinal < 0 or self.identity_occurrence < 0:
            raise RAGMetadataError(
                "chunk ordinal and identity occurrence must be non-negative"
            )
        if not self.section_path or any(not part.strip() for part in self.section_path):
            raise RAGMetadataError("chunk requires a non-empty semantic section path")
        expected = hashlib.sha256(self.content.encode("utf-8")).hexdigest()
        if self.content_sha256 != expected:
            raise RAGMetadataError("chunk content hash does not match content")
        identity = json.dumps(
            [
                self.document_version_id,
                self.section_path,
                self.content_sha256,
                self.identity_occurrence,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if self.chunk_id != f"kc_{hashlib.sha256(identity).hexdigest()}":
            raise RAGMetadataError("chunk identity does not match its semantic content")


@dataclass(frozen=True, slots=True)
class CorpusVersion:
    """Immutable, exact set of document-version identities."""

    corpus_version_id: str
    document_version_ids: tuple[str, ...]
    content_sha256: str
    created_at: datetime

    def __post_init__(self) -> None:
        _aware(self.created_at, "created_at")
        if (
            not self.document_version_ids
            or tuple(sorted(self.document_version_ids)) != self.document_version_ids
        ):
            raise RAGMetadataError(
                "CorpusVersion members must be a non-empty sorted set"
            )
        if len(self.document_version_ids) != len(set(self.document_version_ids)):
            raise RAGMetadataError(
                "CorpusVersion contains duplicate DocumentVersion identities"
            )
        canonical = json.dumps(
            self.document_version_ids, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        if self.content_sha256 != digest or self.corpus_version_id != f"cv_{digest}":
            raise RAGMetadataError(
                "CorpusVersion identity does not match exact membership"
            )

    @classmethod
    def from_document_versions(
        cls, document_versions: tuple[DocumentVersion, ...], created_at: datetime
    ) -> Self:
        _aware(created_at, "created_at")
        ids = tuple(
            sorted(version.document_version_id for version in document_versions)
        )
        if not ids:
            raise RAGMetadataError(
                "CorpusVersion must contain at least one DocumentVersion"
            )
        if any(
            version.rights_review_status is not RightsReviewStatus.APPROVED
            or version.lifecycle
            not in {
                DocumentLifecycle.REVIEWED,
                DocumentLifecycle.ACTIVE,
                DocumentLifecycle.SUPERSEDED,
            }
            for version in document_versions
        ):
            raise RAGMetadataError(
                "CorpusVersion may contain only rights-approved reviewed document versions"
            )
        if len(ids) != len(set(ids)):
            raise RAGMetadataError(
                "CorpusVersion contains duplicate DocumentVersion identities"
            )
        canonical = json.dumps(ids, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        digest = hashlib.sha256(canonical).hexdigest()
        return cls(
            corpus_version_id=f"cv_{digest}",
            document_version_ids=ids,
            content_sha256=digest,
            created_at=created_at,
        )
