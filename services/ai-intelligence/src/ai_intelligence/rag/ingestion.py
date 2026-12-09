"""Rights-gated, deterministic ingestion over versioned parser adapters.

The adapter protocols keep parser and chunk-policy choices explicit. This
module consumes semantic units from those adapters; it does not select a parser,
embedding model, retrieval profile, or external source set.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from typing import Protocol

from cap_artifacts import ArtifactReference, ArtifactStore
from pypdf import PdfReader
from pypdf import __version__ as PYPDF_VERSION
from pypdf.errors import PdfReadError

from ai_intelligence.rag.models import (
    Document,
    DocumentLifecycle,
    DocumentVersion,
    KnowledgeChunk,
    KnowledgeSource,
    RAGMetadataError,
)


@dataclass(frozen=True, slots=True)
class SemanticUnit:
    """A parser's structure-preserving unit, such as a section or table."""

    section_path: tuple[str, ...]
    content: str
    source_location: str | None = None


class Parser(Protocol):
    version: str

    def parse(self, source_bytes: bytes) -> Sequence[SemanticUnit]: ...


class Normalizer(Protocol):
    version: str

    def normalize(self, units: Sequence[SemanticUnit]) -> Sequence[SemanticUnit]: ...


class RawArtifactReader(Protocol):
    def read(self, ref: ArtifactReference) -> bytes: ...


class ArtifactStoreReader:
    """Read canonical raw sources through the approved artifact store boundary."""

    def __init__(self, store: ArtifactStore) -> None:
        self.store = store

    def read(self, ref: ArtifactReference) -> bytes:
        return self.store.read(ref)


class PdfTextParser:
    """Extract text in source order, preserving page identity and layout."""

    version = f"pypdf/{PYPDF_VERSION}:layout-page/1"

    def parse(self, source_bytes: bytes) -> tuple[SemanticUnit, ...]:
        try:
            reader = PdfReader(BytesIO(source_bytes), strict=True)
            if reader.is_encrypted:
                raise RAGMetadataError("encrypted source PDFs are not ingestible")
            units = tuple(
                SemanticUnit(
                    section_path=("Page", str(index + 1)),
                    content=text,
                    source_location=f"page:{index + 1}",
                )
                for index, page in enumerate(reader.pages)
                if (text := page.extract_text(extraction_mode="layout"))
                and text.strip()
            )
        except (PdfReadError, ValueError, OSError) as exc:
            raise RAGMetadataError("source PDF could not be parsed") from exc
        if not units:
            raise RAGMetadataError("source PDF contains no extractable text")
        return units


class PageTextNormalizer:
    """Normalize line endings and trailing whitespace without flattening pages."""

    version = "page-text-whitespace/1"

    def normalize(self, units: Sequence[SemanticUnit]) -> tuple[SemanticUnit, ...]:
        return tuple(
            SemanticUnit(
                section_path=unit.section_path,
                content="\n".join(
                    line.rstrip()
                    for line in unit.content.replace("\r\n", "\n").split("\n")
                ).strip(),
                source_location=unit.source_location,
            )
            for unit in units
        )


@dataclass(frozen=True, slots=True)
class PreparedIngestion:
    document_version: DocumentVersion
    chunks: tuple[KnowledgeChunk, ...]
    raw_source_bytes: bytes


def _chunk_id(
    document_version_id: str,
    section_path: tuple[str, ...],
    content_sha256: str,
    duplicate_index: int,
) -> str:
    identity = json.dumps(
        [document_version_id, section_path, content_sha256, duplicate_index],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"kc_{hashlib.sha256(identity).hexdigest()}"


def prepare_ingestion(
    *,
    source: KnowledgeSource,
    document: Document,
    version: str,
    raw_artifact_reference: ArtifactReference,
    artifact_reader: RawArtifactReader,
    parser: Parser,
    normalizer: Normalizer,
    chunk_policy_version: str,
    language: str,
    effective_from: datetime,
    effective_to: datetime | None,
    ingested_at: datetime,
) -> PreparedIngestion:
    """Prepare one immutable document version and semantic chunks.

    Rights are checked before the artifact reader or parser receives source
    bytes. The supplied ArtifactReference must identify canonical RC-B source
    content, and its stored bytes are verified before parsing.
    """

    source.rights.require_ingestion_approval()
    if source.rights.reviewed_at is None or source.rights.reviewed_by is None:
        raise RAGMetadataError("approved rights require attributable review evidence")
    if source.source_id != document.source_id:
        raise RAGMetadataError("document references a different KnowledgeSource")
    try:
        raw_artifact_reference.require_consumable()
    except ValueError as exc:
        raise RAGMetadataError("raw source artifact is not available") from exc
    artifact_data = raw_artifact_reference.data
    if (
        artifact_data.get("artifact_class") != "SOURCE_CANONICAL"
        or artifact_data.get("retention_class") != "RC-B"
        or artifact_data.get("classification") in {"SENSITIVE", "RESTRICTED_ORACLE"}
    ):
        raise RAGMetadataError(
            "raw source artifact must be eligible canonical content, not sensitive or Oracle data"
        )
    content = artifact_reader.read(raw_artifact_reference)
    try:
        raw_artifact_reference.verify_bytes(content)
    except ValueError as exc:
        raise RAGMetadataError(
            "raw source artifact checksum validation failed"
        ) from exc
    if not content:
        raise RAGMetadataError("source document must not be empty")
    if not parser.version.strip() or not normalizer.version.strip():
        raise RAGMetadataError("parser and normalizer versions are required")
    if not chunk_policy_version.strip():
        raise RAGMetadataError("chunk policy version is required")

    raw_hash = hashlib.sha256(content).hexdigest()
    parsed = tuple(parser.parse(content))
    normalized = tuple(normalizer.normalize(parsed))
    if not normalized:
        raise RAGMetadataError("parser pipeline produced no semantic units")

    document_version = DocumentVersion(
        document_id=document.document_id,
        version=version,
        title=document.title,
        source_id=source.source_id,
        source_family=source.family,
        source_origin=source.origin,
        authority_class=source.authority_class,
        rights_review_status=source.rights.status,
        rights_review_id=source.rights.review_id(source.source_id),
        license_identifier=source.rights.license_identifier,
        terms_reference=source.rights.terms_reference,
        rights_evidence_reference=source.rights.evidence_reference or "",
        rights_reviewed_by=source.rights.reviewed_by,
        rights_reviewed_at=source.rights.reviewed_at,
        effective_from=effective_from,
        effective_to=effective_to,
        lifecycle=DocumentLifecycle.DRAFT,
        language=language,
        content_sha256=raw_hash,
        ingested_at=ingested_at,
        raw_artifact_reference=json.dumps(
            raw_artifact_reference.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        parser_version=parser.version,
        normalizer_version=normalizer.version,
        chunk_policy_version=chunk_policy_version,
    )

    duplicate_counts: defaultdict[tuple[tuple[str, ...], str], int] = defaultdict(int)
    chunks: list[KnowledgeChunk] = []
    for ordinal, unit in enumerate(normalized):
        if not unit.content.strip():
            raise RAGMetadataError("semantic units must contain non-blank content")
        if not unit.section_path or any(not part.strip() for part in unit.section_path):
            raise RAGMetadataError("semantic units require a section path")
        content_hash = hashlib.sha256(unit.content.encode("utf-8")).hexdigest()
        identity_key = (unit.section_path, content_hash)
        occurrence = duplicate_counts[identity_key]
        duplicate_counts[identity_key] += 1
        chunks.append(
            KnowledgeChunk(
                chunk_id=_chunk_id(
                    document_version.document_version_id,
                    unit.section_path,
                    content_hash,
                    occurrence,
                ),
                document_version_id=document_version.document_version_id,
                section_path=unit.section_path,
                ordinal=ordinal,
                identity_occurrence=occurrence,
                content=unit.content,
                content_sha256=content_hash,
                source_location=unit.source_location,
                chunk_policy_version=chunk_policy_version,
            )
        )

    return PreparedIngestion(
        document_version=document_version,
        chunks=tuple(chunks),
        raw_source_bytes=content,
    )
