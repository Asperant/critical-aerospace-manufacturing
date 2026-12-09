from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest
from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    DocumentLifecycle,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    KnowledgeSourceRecord,
    RecordError,
    RightsReviewRecord,
    rights_review_identity,
)

NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


def source_record() -> KnowledgeSourceRecord:
    return KnowledgeSourceRecord(
        "source-test-001",
        "PLATFORM_INTERNAL_DOCUMENTATION",
        "PROJECT_DOCUMENTATION",
        "INFORMATIVE_REFERENCE",
    )


def rights_review(source_id: str = "source-test-001") -> RightsReviewRecord:
    review_id = rights_review_identity(
        source_id,
        "APPROVED",
        "TEST-ONLY",
        None,
        "fixture://rights-review",
        "fixture-reviewer",
        NOW,
    )
    return RightsReviewRecord(
        review_id,
        source_id,
        "APPROVED",
        "TEST-ONLY",
        None,
        "fixture://rights-review",
        "fixture-reviewer",
        NOW,
    )


def version_record(
    version: str = "v1", lifecycle: DocumentLifecycle = DocumentLifecycle.DRAFT
) -> DocumentVersionRecord:
    source = source_record()
    review = rights_review(source.source_id)
    return DocumentVersionRecord(
        document_id="doc-test-001",
        version=version,
        title="Test-only source fixture",
        source_id=source.source_id,
        source_family=source.family,
        source_origin=source.origin,
        authority_class=source.authority_class,
        rights_review_id=review.review_id,
        rights_status=review.status,
        license_identifier=review.license_identifier,
        terms_reference=review.terms_reference,
        rights_evidence_reference=review.evidence_reference or "",
        rights_reviewed_by=review.reviewed_by or "",
        rights_reviewed_at=review.reviewed_at or NOW,
        effective_from=NOW,
        effective_to=None,
        lifecycle=lifecycle,
        language="en",
        content_sha256=hashlib.sha256(b"source fixture").hexdigest(),
        ingested_at=NOW,
        raw_artifact_reference="fixture://raw/source-fixture",
        parser_version="fixture-parser/1",
        normalizer_version="fixture-normalizer/1",
        chunk_policy_version="fixture-chunks/1",
    )


def test_rights_review_identity_uses_normalized_utc_and_all_provenance() -> None:
    local = datetime(2026, 12, 8, 13, 0, tzinfo=timezone(timedelta(hours=3)))
    normalized = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)

    assert rights_review_identity(
        "source", "APPROVED", "L", None, "evidence", "reviewer", local
    ) == rights_review_identity(
        "source", "APPROVED", "L", None, "evidence", "reviewer", normalized
    )
    assert rights_review_identity(
        "source", "APPROVED", "L", None, "different", "reviewer", normalized
    ) != rights_review_identity(
        "source", "APPROVED", "L", None, "evidence", "reviewer", normalized
    )


def test_rights_review_cannot_claim_approval_without_attribution() -> None:
    with pytest.raises(RecordError, match="require evidence_reference"):
        RightsReviewRecord(
            review_id=rights_review_identity(
                "source", "APPROVED", "L", None, None, "reviewer", NOW
            ),
            source_id="source",
            status="APPROVED",
            license_identifier="L",
            terms_reference=None,
            evidence_reference=None,
            reviewed_by="reviewer",
            reviewed_at=NOW,
        )


def test_document_version_identity_does_not_change_with_lifecycle() -> None:
    draft = version_record()
    reviewed = replace(draft, lifecycle=DocumentLifecycle.REVIEWED)

    assert draft.document_version_id == reviewed.document_version_id


def test_document_version_requires_exact_rights_review_binding() -> None:
    with pytest.raises(RecordError, match="does not match its rights review"):
        replace(version_record(), rights_review_id="sr_" + "0" * 64)


def test_chunk_identity_binds_semantic_content_and_occurrence() -> None:
    version_id = version_record().document_version_id
    content = "Fixture section content."
    digest = hashlib.sha256(content.encode()).hexdigest()
    canonical = json.dumps(
        [version_id, ("Manual", "Section 1"), digest, 0],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    chunk = KnowledgeChunkRecord(
        "kc_" + hashlib.sha256(canonical).hexdigest(),
        version_id,
        ("Manual", "Section 1"),
        0,
        0,
        content,
        digest,
        "section:1",
        "fixture-chunks/1",
    )

    assert chunk.chunk_id.startswith("kc_")
    with pytest.raises(RecordError, match="content hash"):
        replace(chunk, content="changed")


def test_corpus_identity_is_the_sorted_exact_reviewed_membership() -> None:
    first = replace(version_record("v1"), lifecycle=DocumentLifecycle.REVIEWED)
    second = replace(version_record("v2"), lifecycle=DocumentLifecycle.ACTIVE)

    corpus = CorpusVersionRecord.from_document_versions((first, second), NOW)
    same_membership = CorpusVersionRecord.from_document_versions((second, first), NOW)
    assert corpus == same_membership
    assert corpus.document_version_ids == tuple(
        sorted((first.document_version_id, second.document_version_id))
    )

    with pytest.raises(RecordError, match="reviewed"):
        CorpusVersionRecord.from_document_versions((version_record(),), NOW)
    with pytest.raises(RecordError, match="duplicate"):
        CorpusVersionRecord.from_document_versions((first, first), NOW)


def test_corpus_record_rejects_unsorted_or_tampered_membership() -> None:
    first = replace(version_record("v1"), lifecycle=DocumentLifecycle.REVIEWED)
    second = replace(version_record("v2"), lifecycle=DocumentLifecycle.REVIEWED)
    canonical = CorpusVersionRecord.from_document_versions((first, second), NOW)
    unsorted_ids = tuple(reversed(canonical.document_version_ids))

    with pytest.raises(RecordError, match="sorted"):
        replace(canonical, document_version_ids=unsorted_ids)
    with pytest.raises(RecordError, match="identity"):
        replace(canonical, content_sha256="0" * 64)
