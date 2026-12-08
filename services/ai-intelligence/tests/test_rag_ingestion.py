from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from ai_intelligence.rag.ingestion import (
    PageTextNormalizer,
    PdfTextParser,
    PreparedIngestion,
    SemanticUnit,
    prepare_ingestion,
)
from ai_intelligence.rag.models import (
    AuthorityClass,
    CorpusVersion,
    Document,
    DocumentLifecycle,
    KnowledgeSource,
    RAGMetadataError,
    RightsReviewStatus,
    SourceFamily,
    SourceOrigin,
    SourceRights,
)
from cap_artifacts import BUCKETS, ArtifactReference, object_key

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
ARTIFACT_ID = "3f2b6c1e-8d4a-4e7b-9a21-5c0d7e9f1a42"
OBJECT_ID = "9c1d2e3f-4a5b-4c6d-8e7f-0a1b2c3d4e5f"


class FixtureParser:
    version = "fixture-parser/1"

    def __init__(self, units: tuple[SemanticUnit, ...]) -> None:
        self.units = units
        self.calls = 0

    def parse(self, source_bytes: bytes) -> tuple[SemanticUnit, ...]:
        assert source_bytes
        self.calls += 1
        return self.units


class IdentityNormalizer:
    version = "fixture-normalizer/1"

    def normalize(self, units: tuple[SemanticUnit, ...]) -> tuple[SemanticUnit, ...]:
        return units


class FixtureArtifactReader:
    def __init__(self, content: bytes) -> None:
        self.content = content
        self.calls = 0

    def read(self, ref: ArtifactReference) -> bytes:
        assert ref.artifact_id == ARTIFACT_ID
        self.calls += 1
        return self.content


def artifact_reference(
    content: bytes,
    *,
    lifecycle: str = "AVAILABLE",
    classification: str = "INTERNAL",
) -> ArtifactReference:
    return ArtifactReference.from_dict(
        {
            "schema": "cap.artifact-ref/v1",
            "artifact_id": ARTIFACT_ID,
            "version": 1,
            "artifact_type": "knowledge_document",
            "artifact_class": "SOURCE_CANONICAL",
            "format_version": "text/1",
            "content_type": "text/plain",
            "size_bytes": len(content),
            "checksum": {
                "algorithm": "sha256",
                "value": hashlib.sha256(content).hexdigest(),
            },
            "logical_owner": "ai-intelligence",
            "producer": {"service": "ai-intelligence", "version": "0.1.0"},
            "created_at": "2026-12-07T12:00:00Z",
            "context": {"world_id": None, "simulation_run_id": None, "branch_id": None},
            "classification": classification,
            "retention_class": "RC-B",
            "storage": {
                "bucket": BUCKETS["RC-B"],
                "key": object_key("knowledge_document", ARTIFACT_ID, 1, OBJECT_ID),
                "object_id": OBJECT_ID,
            },
            "lifecycle_status": lifecycle,
            "provenance": {"source_artifacts": [], "source_refs": []},
        }
    )


def rights(status: RightsReviewStatus = RightsReviewStatus.APPROVED) -> SourceRights:
    if status is not RightsReviewStatus.APPROVED:
        return SourceRights(status=status)
    return SourceRights(
        status=status,
        license_identifier="TEST-ONLY-FIXTURE",
        evidence_reference="fixture://rights-review",
        reviewed_by="fixture-reviewer",
        reviewed_at=NOW,
    )


def source(status: RightsReviewStatus = RightsReviewStatus.APPROVED) -> KnowledgeSource:
    return KnowledgeSource(
        source_id="source-fixture-001",
        family=SourceFamily.OPERATIONAL_RUNBOOKS,
        origin=SourceOrigin.INTERNAL_SYNTHETIC,
        authority_class=AuthorityClass.INTERNAL_RUNBOOK,
        rights=rights(status),
    )


def prepare(
    *,
    parser: FixtureParser | None = None,
    version: str = "v1",
    source_status: RightsReviewStatus = RightsReviewStatus.APPROVED,
    content: bytes = b"TEST FIXTURE ONLY",
    ingested_at: datetime = NOW,
    artifact_content: bytes | None = None,
    artifact_lifecycle: str = "AVAILABLE",
    artifact_classification: str = "INTERNAL",
    reader: FixtureArtifactReader | None = None,
) -> PreparedIngestion:
    selected_parser = parser or FixtureParser(
        (SemanticUnit(("Fixture", "Section A"), "Synthetic procedure text."),)
    )
    selected_reader = reader or FixtureArtifactReader(
        content if artifact_content is None else artifact_content
    )
    return prepare_ingestion(
        source=source(source_status),
        document=Document("doc-fixture-001", "source-fixture-001", "Fixture runbook"),
        version=version,
        raw_artifact_reference=artifact_reference(
            content,
            lifecycle=artifact_lifecycle,
            classification=artifact_classification,
        ),
        artifact_reader=selected_reader,
        parser=selected_parser,
        normalizer=IdentityNormalizer(),
        chunk_policy_version="semantic-fixture/1",
        language="en",
        effective_from=NOW,
        effective_to=None,
        ingested_at=ingested_at,
    )


def minimal_pdf(text: str) -> bytes:
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(content)).encode("ascii")
        + b" >>\nstream\n"
        + content
        + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode("ascii"))
        pdf.extend(body)
        pdf.extend(b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(pdf)


@pytest.mark.parametrize(
    "status", [RightsReviewStatus.PENDING, RightsReviewStatus.PROHIBITED]
)
def test_unapproved_source_is_rejected_before_parser_receives_bytes(
    status: RightsReviewStatus,
) -> None:
    parser = FixtureParser((SemanticUnit(("Fixture",), "must not be parsed"),))
    reader = FixtureArtifactReader(b"TEST FIXTURE ONLY")

    with pytest.raises(RAGMetadataError, match="rights are not approved"):
        prepare(parser=parser, source_status=status, reader=reader)

    assert parser.calls == 0
    assert reader.calls == 0


@pytest.mark.parametrize("classification", ["SENSITIVE", "RESTRICTED_ORACLE"])
def test_ineligible_artifact_classification_is_rejected_before_read(
    classification: str,
) -> None:
    reader = FixtureArtifactReader(b"TEST FIXTURE ONLY")
    with pytest.raises(RAGMetadataError, match="canonical content"):
        prepare(artifact_classification=classification, reader=reader)
    assert reader.calls == 0


def test_unavailable_raw_artifact_is_rejected_before_read() -> None:
    reader = FixtureArtifactReader(b"TEST FIXTURE ONLY")
    with pytest.raises(RAGMetadataError, match="not available"):
        prepare(artifact_lifecycle="RETIRED", reader=reader)
    assert reader.calls == 0


def test_raw_artifact_bytes_must_match_reference_checksum() -> None:
    reader = FixtureArtifactReader(b"tampered fixture")
    with pytest.raises(RAGMetadataError, match="checksum validation failed"):
        prepare(reader=reader)
    assert reader.calls == 1


def test_pdf_parser_preserves_page_identity_and_layout_text() -> None:
    units = PdfTextParser().parse(minimal_pdf("Titanium machining"))
    normalized = PageTextNormalizer().normalize(units)

    assert PdfTextParser.version.startswith("pypdf/")
    assert normalized == (SemanticUnit(("Page", "1"), "Titanium machining", "page:1"),)


def test_pdf_parser_rejects_invalid_and_textless_documents() -> None:
    parser = PdfTextParser()
    with pytest.raises(RAGMetadataError, match="could not be parsed"):
        parser.parse(b"not a PDF")

    with pytest.raises(RAGMetadataError, match="no extractable text"):
        parser.parse(minimal_pdf(""))


def test_approved_source_requires_attributable_rights_evidence() -> None:
    incomplete = SourceRights(
        status=RightsReviewStatus.APPROVED,
        license_identifier="TEST-ONLY-FIXTURE",
    )
    fixture_source = replace(source(), rights=incomplete)

    with pytest.raises(RAGMetadataError, match="attributable review evidence"):
        fixture_source.rights.require_ingestion_approval()


def test_rights_review_identity_binds_source_and_provenance() -> None:
    baseline = rights()

    assert baseline.review_id("source-fixture-001") == baseline.review_id(
        "source-fixture-001"
    )
    assert baseline.review_id("source-fixture-001") != baseline.review_id(
        "source-fixture-002"
    )
    changed = replace(baseline, evidence_reference="fixture://another-review")
    assert changed.review_id("source-fixture-001") != baseline.review_id(
        "source-fixture-001"
    )


def test_ingestion_preserves_parser_units_and_records_all_pipeline_versions() -> None:
    table = "Code | Meaning | Action\nE-1 | Fixture error | Inspect fixture"
    parser = FixtureParser(
        (
            SemanticUnit(("Fixture", "Overview"), "Synthetic fixture overview."),
            SemanticUnit(("Fixture", "Error table"), table, "page:2/table:1"),
        )
    )

    prepared = prepare(parser=parser)

    assert parser.calls == 1
    assert prepared.raw_source_bytes == b"TEST FIXTURE ONLY"
    assert prepared.document_version.lifecycle is DocumentLifecycle.DRAFT
    assert prepared.document_version.parser_version == "fixture-parser/1"
    assert prepared.document_version.normalizer_version == "fixture-normalizer/1"
    assert prepared.document_version.chunk_policy_version == "semantic-fixture/1"
    assert prepared.document_version.rights_review_id == source().rights.review_id(
        source().source_id
    )
    assert prepared.document_version.rights_reviewed_by == "fixture-reviewer"
    assert prepared.document_version.rights_reviewed_at == NOW
    assert [chunk.content for chunk in prepared.chunks] == [
        "Synthetic fixture overview.",
        table,
    ]
    assert prepared.chunks[1].source_location == "page:2/table:1"


def test_chunk_identity_is_deterministic_and_independent_of_ordinal_and_location() -> (
    None
):
    unchanged = SemanticUnit(
        ("Fixture", "Section A"), "Stable semantic unit.", "page:1"
    )
    baseline = prepare(parser=FixtureParser((unchanged,)))
    shifted = prepare(
        parser=FixtureParser(
            (
                SemanticUnit(
                    ("Fixture", "Intro"), "Inserted before the stable section."
                ),
                replace(unchanged, source_location="page:9"),
            )
        )
    )

    assert baseline.chunks[0].chunk_id == shifted.chunks[1].chunk_id
    assert baseline.chunks[0].ordinal == 0
    assert shifted.chunks[1].ordinal == 1


def test_new_document_version_changes_document_and_chunk_identity() -> None:
    first = prepare(version="v1")
    second = prepare(version="v2")

    assert (
        first.document_version.document_version_id
        != second.document_version.document_version_id
    )
    assert first.chunks[0].chunk_id != second.chunks[0].chunk_id


def test_corpus_version_is_a_stable_sorted_exact_membership_snapshot() -> None:
    first = replace(
        prepare(version="v1").document_version, lifecycle=DocumentLifecycle.REVIEWED
    )
    second = replace(
        prepare(version="v2").document_version, lifecycle=DocumentLifecycle.ACTIVE
    )
    later = NOW + timedelta(minutes=5)

    forward = CorpusVersion.from_document_versions((first, second), NOW)
    reversed_order = CorpusVersion.from_document_versions((second, first), later)
    changed_membership = CorpusVersion.from_document_versions((first,), NOW)

    assert forward == replace(reversed_order, created_at=NOW)
    assert forward.document_version_ids == tuple(
        sorted((first.document_version_id, second.document_version_id))
    )
    assert forward.corpus_version_id != changed_membership.corpus_version_id

    with pytest.raises(RAGMetadataError, match="duplicate"):
        CorpusVersion.from_document_versions((first, first), NOW)
    with pytest.raises(RAGMetadataError, match="at least one"):
        CorpusVersion.from_document_versions((), NOW)
    with pytest.raises(RAGMetadataError, match="rights-approved reviewed"):
        CorpusVersion.from_document_versions(
            (prepare(version="draft").document_version,), NOW
        )


def test_document_version_content_hash_and_effective_dates_are_validated() -> None:
    prepared = prepare()
    version = prepared.document_version

    with pytest.raises(RAGMetadataError, match="effective_to"):
        replace(version, effective_to=version.effective_from)
    with pytest.raises(RAGMetadataError, match="lowercase SHA-256"):
        replace(version, content_sha256="A" * 64)
