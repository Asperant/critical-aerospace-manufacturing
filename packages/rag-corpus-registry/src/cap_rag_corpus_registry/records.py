"""Validated PostgreSQL record shapes for the canonical RAG corpus metadata."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum


class RecordError(ValueError):
    """A registry record is incomplete or internally inconsistent."""


class DocumentLifecycle(StrEnum):
    DRAFT = "DRAFT"
    REVIEWED = "REVIEWED"
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    RETIRED = "RETIRED"


def _required(value: str, name: str) -> None:
    if not value.strip():
        raise RecordError(f"{name} must not be blank")


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise RecordError(f"{name} must include a timezone")


def _sha256(value: str) -> bool:
    return len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _stable_hash(prefix: str, value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return f"{prefix}{hashlib.sha256(encoded).hexdigest()}"


def rights_review_identity(
    source_id: str,
    status: str,
    license_identifier: str | None,
    terms_reference: str | None,
    evidence_reference: str | None,
    reviewed_by: str | None,
    reviewed_at: datetime | None,
) -> str:
    """Match the service's stable source-rights review identity."""
    _required(source_id, "source_id")
    reviewed_at_value = reviewed_at.astimezone(UTC).isoformat() if reviewed_at else None
    return _stable_hash(
        "sr_",
        [
            source_id,
            status,
            license_identifier,
            terms_reference,
            evidence_reference,
            reviewed_by,
            reviewed_at_value,
        ],
    )


@dataclass(frozen=True, slots=True)
class KnowledgeSourceRecord:
    source_id: str
    family: str
    origin: str
    authority_class: str

    def __post_init__(self) -> None:
        _required(self.source_id, "source_id")
        if self.family not in {
            "PROCESS_DOCUMENTATION",
            "EQUIPMENT_MANUALS",
            "MAINTENANCE_PROCEDURES",
            "QUALITY_PROCEDURES",
            "OPERATIONAL_RUNBOOKS",
            "HISTORICAL_INCIDENTS",
            "GOVERNANCE_POLICY_DOCUMENTATION",
            "PLATFORM_INTERNAL_DOCUMENTATION",
        }:
            raise RecordError("unknown KnowledgeSource family")
        if self.origin not in {
            "INTERNAL_SYNTHETIC",
            "PUBLIC_REFERENCE",
            "PROJECT_DOCUMENTATION",
            "GENERATED_RUNBOOK",
            "VENDOR_STYLE_SIMULATED",
        }:
            raise RecordError("unknown KnowledgeSource origin")
        if self.authority_class not in {
            "AUTHORITATIVE_POLICY",
            "AUTHORITATIVE_PROCEDURE",
            "REFERENCE_MANUAL",
            "INTERNAL_RUNBOOK",
            "HISTORICAL_RECORD",
            "INFORMATIVE_REFERENCE",
        }:
            raise RecordError("unknown KnowledgeSource authority class")


@dataclass(frozen=True, slots=True)
class RightsReviewRecord:
    review_id: str
    source_id: str
    status: str
    license_identifier: str | None
    terms_reference: str | None
    evidence_reference: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None

    def __post_init__(self) -> None:
        _required(self.source_id, "source_id")
        if self.reviewed_at is not None:
            _aware(self.reviewed_at, "reviewed_at")
        if self.status not in {"PENDING", "APPROVED", "PROHIBITED"}:
            raise RecordError("unknown source rights status")
        if self.review_id != rights_review_identity(
            self.source_id,
            self.status,
            self.license_identifier,
            self.terms_reference,
            self.evidence_reference,
            self.reviewed_by,
            self.reviewed_at,
        ):
            raise RecordError("rights review id does not match its exact provenance")
        if self.status == "APPROVED":
            if not (self.license_identifier or self.terms_reference):
                raise RecordError(
                    "approved rights require a license or terms reference"
                )
            for name, value in (
                ("evidence_reference", self.evidence_reference),
                ("reviewed_by", self.reviewed_by),
            ):
                if value is None:
                    raise RecordError(f"approved rights require {name}")
                _required(value, name)
            if self.reviewed_at is None:
                raise RecordError("approved rights require reviewed_at")
            _aware(self.reviewed_at, "reviewed_at")


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    document_id: str
    source_id: str
    title: str

    def __post_init__(self) -> None:
        _required(self.document_id, "document_id")
        _required(self.source_id, "source_id")
        _required(self.title, "title")


@dataclass(frozen=True, slots=True)
class DocumentVersionRecord:
    document_id: str
    version: str
    title: str
    source_id: str
    source_family: str
    source_origin: str
    authority_class: str
    rights_review_id: str
    rights_status: str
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
            "rights_review_id",
            "rights_evidence_reference",
            "rights_reviewed_by",
            "language",
            "raw_artifact_reference",
            "parser_version",
            "normalizer_version",
            "chunk_policy_version",
        ):
            _required(getattr(self, name), name)
        if self.rights_status != "APPROVED":
            raise RecordError("DocumentVersion rights must be approved")
        for name, value in (
            ("rights_reviewed_at", self.rights_reviewed_at),
            ("effective_from", self.effective_from),
            ("ingested_at", self.ingested_at),
        ):
            _aware(value, name)
        if self.effective_to is not None:
            _aware(self.effective_to, "effective_to")
            if self.effective_to <= self.effective_from:
                raise RecordError("effective_to must be later than effective_from")
        if not _sha256(self.content_sha256):
            raise RecordError("content_sha256 must be a lowercase SHA-256 digest")
        expected_review = rights_review_identity(
            self.source_id,
            self.rights_status,
            self.license_identifier,
            self.terms_reference,
            self.rights_evidence_reference,
            self.rights_reviewed_by,
            self.rights_reviewed_at,
        )
        if expected_review != self.rights_review_id:
            raise RecordError("DocumentVersion does not match its rights review")

    @property
    def document_version_id(self) -> str:
        return _stable_hash("dv_", [self.document_id, self.version])


@dataclass(frozen=True, slots=True)
class KnowledgeChunkRecord:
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
        if not self.section_path or any(not part.strip() for part in self.section_path):
            raise RecordError("chunk requires a non-empty semantic section path")
        if self.ordinal < 0 or self.identity_occurrence < 0:
            raise RecordError("chunk ordinal and occurrence must be non-negative")
        content_hash = hashlib.sha256(self.content.encode("utf-8")).hexdigest()
        if content_hash != self.content_sha256:
            raise RecordError("chunk content hash does not match content")
        expected = _stable_hash(
            "kc_",
            [
                self.document_version_id,
                self.section_path,
                self.content_sha256,
                self.identity_occurrence,
            ],
        )
        if expected != self.chunk_id:
            raise RecordError("chunk id does not match its stable semantic identity")


@dataclass(frozen=True, slots=True)
class CorpusVersionRecord:
    corpus_version_id: str
    document_version_ids: tuple[str, ...]
    content_sha256: str
    created_at: datetime

    def __post_init__(self) -> None:
        _aware(self.created_at, "created_at")
        if not self.document_version_ids:
            raise RecordError("CorpusVersion must contain at least one DocumentVersion")
        if tuple(sorted(self.document_version_ids)) != self.document_version_ids:
            raise RecordError("CorpusVersion members must be sorted")
        if len(set(self.document_version_ids)) != len(self.document_version_ids):
            raise RecordError("CorpusVersion contains duplicate DocumentVersions")
        digest = hashlib.sha256(
            json.dumps(
                self.document_version_ids, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        if self.content_sha256 != digest or self.corpus_version_id != f"cv_{digest}":
            raise RecordError("CorpusVersion identity does not match exact membership")

    @classmethod
    def from_document_versions(
        cls, versions: tuple[DocumentVersionRecord, ...], created_at: datetime
    ) -> CorpusVersionRecord:
        if any(
            version.rights_status != "APPROVED"
            or version.lifecycle
            not in {
                DocumentLifecycle.REVIEWED,
                DocumentLifecycle.ACTIVE,
                DocumentLifecycle.SUPERSEDED,
            }
            for version in versions
        ):
            raise RecordError(
                "CorpusVersion members must be rights-approved and reviewed"
            )
        ids = tuple(sorted(version.document_version_id for version in versions))
        if not ids:
            raise RecordError("CorpusVersion must contain at least one DocumentVersion")
        if len(ids) != len(set(ids)):
            raise RecordError("CorpusVersion contains duplicate DocumentVersions")
        digest = hashlib.sha256(
            json.dumps(ids, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return cls(f"cv_{digest}", ids, digest, created_at)
