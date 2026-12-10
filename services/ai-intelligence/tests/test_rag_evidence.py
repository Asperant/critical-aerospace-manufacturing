from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import jsonschema
import pytest
from ai_intelligence.rag.evidence import (
    DocumentaryEvidence,
    OperationalEvidence,
    OperationalSourceType,
    evidence_payload,
)
from ai_intelligence.rag.provenance import DocumentaryCitation
from ai_intelligence.rag.retrieval import RetrievalError, RetrievalMode
from cap_rag_corpus_registry.records import (
    DocumentLifecycle,
    DocumentVersionRecord,
    rights_review_identity,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA = json.loads(
    (
        REPO_ROOT / "services/ai-intelligence/contracts/v1/evidence.v1.schema.json"
    ).read_text(encoding="utf-8")
)
NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)
EXCERPT = "Vibration above the documented threshold requires inspection."
EXCERPT_HASH = hashlib.sha256(EXCERPT.encode()).hexdigest()


def version_record() -> DocumentVersionRecord:
    reviewed_at = datetime(2026, 12, 8, 12, tzinfo=UTC)
    review_id = rights_review_identity(
        "source_fixture",
        "APPROVED",
        "TEST-ONLY",
        None,
        "fixture://rights",
        "fixture-reviewer",
        reviewed_at,
    )
    return DocumentVersionRecord(
        document_id="doc_fixture",
        version="v1",
        title="Fixture maintenance procedure",
        source_id="source_fixture",
        source_family="MAINTENANCE_PROCEDURES",
        source_origin="PUBLIC_REFERENCE",
        authority_class="AUTHORITATIVE_PROCEDURE",
        rights_review_id=review_id,
        rights_status="APPROVED",
        license_identifier="TEST-ONLY",
        terms_reference=None,
        rights_evidence_reference="fixture://rights",
        rights_reviewed_by="fixture-reviewer",
        rights_reviewed_at=reviewed_at,
        effective_from=datetime(2026, 12, 1, tzinfo=UTC),
        effective_to=None,
        lifecycle=DocumentLifecycle.ACTIVE,
        language="en",
        content_sha256=hashlib.sha256(b"whole document").hexdigest(),
        ingested_at=reviewed_at,
        raw_artifact_reference="fixture://source",
        parser_version="fixture-parser/1",
        normalizer_version="fixture-normalizer/1",
        chunk_policy_version="fixture-chunks/1",
    )


def citation() -> DocumentaryCitation:
    return DocumentaryCitation(
        citation_id="dc_fixture_001",
        evidence_type="DOCUMENTARY",
        corpus_version_id="cv_fixture_001",
        document_version_id=version_record().document_version_id,
        chunk_id="kc_fixture_001",
        section_path=("maintenance", "vibration"),
        source_location="page:4",
        content_sha256=EXCERPT_HASH,
    )


def documentary() -> DocumentaryEvidence:
    return DocumentaryEvidence(
        citation=citation(),
        document_version=version_record(),
        retrieval_method=RetrievalMode.HYBRID,
        retrieval_profile_id="rp_fixture_001",
        rank=1,
        relevance_score=0.81,
        excerpt=EXCERPT,
    )


def test_documentary_and_operational_payloads_validate_as_disjoint_types() -> None:
    documentary_payload = evidence_payload(documentary())
    operational_payload = evidence_payload(
        OperationalEvidence(
            evidence_id="ev_fixture_001",
            source_type=OperationalSourceType.VISION_OBSERVATION,
            source_reference="inspection-observation:fixture-001",
            source_revision="revision-7",
            world_id="world_fixture_001",
            observed_at=NOW,
            summary="A structured inspection observation was recorded.",
        )
    )

    jsonschema.validate(documentary_payload, SCHEMA)
    jsonschema.validate(operational_payload, SCHEMA)
    assert documentary_payload["evidence_class"] == "DOCUMENTARY"
    assert documentary_payload["score_semantics"] == "RELEVANCE_ONLY"
    assert documentary_payload["document_version_id"] != ""
    assert operational_payload["evidence_class"] == "OPERATIONAL"
    assert operational_payload["world_id"] == "world_fixture_001"
    assert "document_version_id" not in operational_payload


@pytest.mark.parametrize(
    "payload,field",
    [
        (dict(evidence_payload(documentary()), world_id="world_live"), "world_id"),
        (
            dict(
                evidence_payload(
                    OperationalEvidence(
                        evidence_id="ev_fixture_001",
                        source_type=OperationalSourceType.CORE_FACT,
                        source_reference="core-event:fixture-001",
                        source_revision="revision-2",
                        world_id="world_fixture_001",
                        observed_at=NOW,
                        summary="A canonical observation was recorded.",
                    )
                ),
                document_version_id="dv_fabricated",
            ),
            "document_version_id",
        ),
    ],
)
def test_contract_rejects_cross_class_fields(
    payload: dict[str, object], field: str
) -> None:
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(payload, SCHEMA)
    assert field in payload


def test_documentary_evidence_rejects_wrong_version_or_excerpt() -> None:
    with pytest.raises(RetrievalError, match="identities differ"):
        DocumentaryEvidence(
            citation=citation(),
            document_version=replace(version_record(), version="v2"),
            retrieval_method=RetrievalMode.HYBRID,
            retrieval_profile_id="rp_fixture_001",
            rank=1,
            relevance_score=0.5,
            excerpt=EXCERPT,
        )

    with pytest.raises(RetrievalError, match="differs from cited"):
        DocumentaryEvidence(
            citation=citation(),
            document_version=version_record(),
            retrieval_method=RetrievalMode.SPARSE,
            retrieval_profile_id="rp_fixture_001",
            rank=1,
            relevance_score=0.5,
            excerpt="Changed text",
        )


def test_contract_rejects_truth_probability_scores_and_unbound_operational_refs() -> (
    None
):
    false_probability = dict(
        evidence_payload(documentary()), score_semantics="TRUTH_PROBABILITY"
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(false_probability, SCHEMA)

    unbound_operation = evidence_payload(
        OperationalEvidence(
            evidence_id="ev_fixture_002",
            source_type=OperationalSourceType.TELEMETRY_SUMMARY,
            source_reference="telemetry:fixture-002",
            source_revision="revision-8",
            world_id="world_fixture_001",
            observed_at=NOW,
            summary="A telemetry summary was recorded.",
        )
    )
    unbound_operation.pop("source_revision")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(unbound_operation, SCHEMA)
