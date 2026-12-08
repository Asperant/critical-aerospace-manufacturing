"""Map RAG domain values to the PostgreSQL corpus-registry package.

The service owns ingestion orchestration. The shared package owns the driver,
migrations and restricted persistence boundary; no database client is imported
from service code.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from cap_rag_corpus_registry import (
    CorpusVersionRecord,
    DocumentRecord,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    KnowledgeSourceRecord,
    Registry,
    RightsReviewRecord,
)
from cap_rag_corpus_registry import (
    DocumentLifecycle as RegistryDocumentLifecycle,
)

from ai_intelligence.rag.ingestion import PreparedIngestion
from ai_intelligence.rag.models import (
    CorpusVersion,
    Document,
    DocumentLifecycle,
    DocumentVersion,
    KnowledgeSource,
    SourceRights,
)


class CorpusRepository:
    """Persist governed sources, immutable ingestions and exact corpus snapshots."""

    def __init__(self, registry: Registry) -> None:
        self.registry = registry

    def register_source(self, source: KnowledgeSource) -> bool:
        return self.registry.register_source(
            KnowledgeSourceRecord(
                source_id=source.source_id,
                family=source.family.value,
                origin=source.origin.value,
                authority_class=source.authority_class.value,
            ),
            self._rights_review(source.source_id, source.rights),
        )

    def record_rights_review(
        self,
        source: KnowledgeSource,
        *,
        expected_current_review_id: str | None,
    ) -> bool:
        """Append a new rights decision against the exact current review identity."""
        return self.registry.record_rights_review(
            source.source_id,
            self._rights_review(source.source_id, source.rights),
            expected_current_review_id=expected_current_review_id,
        )

    @staticmethod
    def _rights_review(source_id: str, rights: SourceRights) -> RightsReviewRecord:
        return RightsReviewRecord(
            review_id=rights.review_id(source_id),
            source_id=source_id,
            status=rights.status.value,
            license_identifier=rights.license_identifier,
            terms_reference=rights.terms_reference,
            evidence_reference=rights.evidence_reference,
            reviewed_by=rights.reviewed_by,
            reviewed_at=rights.reviewed_at,
        )

    def ingest(self, document: Document, prepared: PreparedIngestion) -> bool:
        version = prepared.document_version
        if document.source_id != version.source_id:
            raise ValueError("DocumentVersion references a different KnowledgeSource")
        version_record = DocumentVersionRecord(
            document_id=version.document_id,
            version=version.version,
            title=version.title,
            source_id=version.source_id,
            source_family=version.source_family.value,
            source_origin=version.source_origin.value,
            authority_class=version.authority_class.value,
            rights_review_id=version.rights_review_id,
            rights_status=version.rights_review_status.value,
            license_identifier=version.license_identifier,
            terms_reference=version.terms_reference,
            rights_evidence_reference=version.rights_evidence_reference,
            rights_reviewed_by=version.rights_reviewed_by,
            rights_reviewed_at=version.rights_reviewed_at,
            effective_from=version.effective_from,
            effective_to=version.effective_to,
            lifecycle=RegistryDocumentLifecycle(version.lifecycle.value),
            language=version.language,
            content_sha256=version.content_sha256,
            ingested_at=version.ingested_at,
            raw_artifact_reference=version.raw_artifact_reference,
            parser_version=version.parser_version,
            normalizer_version=version.normalizer_version,
            chunk_policy_version=version.chunk_policy_version,
        )
        chunk_records = tuple(
            KnowledgeChunkRecord(
                chunk_id=chunk.chunk_id,
                document_version_id=chunk.document_version_id,
                section_path=chunk.section_path,
                ordinal=chunk.ordinal,
                identity_occurrence=chunk.identity_occurrence,
                content=chunk.content,
                content_sha256=chunk.content_sha256,
                source_location=chunk.source_location,
                chunk_policy_version=chunk.chunk_policy_version,
            )
            for chunk in prepared.chunks
        )
        return self.registry.save_ingestion(
            DocumentRecord(document.document_id, document.source_id, document.title),
            version_record,
            chunk_records,
        )

    def transition(
        self,
        version: DocumentVersion,
        target: DocumentLifecycle,
        *,
        actor: str,
        evidence_reference: str,
    ) -> DocumentVersion:
        self.registry.transition_document_version(
            version.document_version_id,
            expected_status=RegistryDocumentLifecycle(version.lifecycle.value),
            target_status=RegistryDocumentLifecycle(target.value),
            actor=actor,
            evidence_reference=evidence_reference,
        )
        return replace(version, lifecycle=target)

    def create_corpus_version(
        self,
        versions: tuple[DocumentVersion, ...],
        *,
        created_at: datetime,
        created_by: str,
    ) -> CorpusVersion:
        corpus = CorpusVersion.from_document_versions(versions, created_at)
        records = tuple(
            DocumentVersionRecord(
                document_id=version.document_id,
                version=version.version,
                title=version.title,
                source_id=version.source_id,
                source_family=version.source_family.value,
                source_origin=version.source_origin.value,
                authority_class=version.authority_class.value,
                rights_review_id=version.rights_review_id,
                rights_status=version.rights_review_status.value,
                license_identifier=version.license_identifier,
                terms_reference=version.terms_reference,
                rights_evidence_reference=version.rights_evidence_reference,
                rights_reviewed_by=version.rights_reviewed_by,
                rights_reviewed_at=version.rights_reviewed_at,
                effective_from=version.effective_from,
                effective_to=version.effective_to,
                lifecycle=RegistryDocumentLifecycle(version.lifecycle.value),
                language=version.language,
                content_sha256=version.content_sha256,
                ingested_at=version.ingested_at,
                raw_artifact_reference=version.raw_artifact_reference,
                parser_version=version.parser_version,
                normalizer_version=version.normalizer_version,
                chunk_policy_version=version.chunk_policy_version,
            )
            for version in versions
        )
        registry_corpus = CorpusVersionRecord.from_document_versions(
            records, created_at
        )
        self.registry.create_corpus_version(registry_corpus, created_by=created_by)
        return corpus
