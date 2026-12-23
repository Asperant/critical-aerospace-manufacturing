from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

import pytest
from ai_intelligence.rag.citation_validation import validate_documentary_evidence_set
from ai_intelligence.rag.provenance import CitationResolver, DocumentaryCitation
from ai_intelligence.rag.retrieval import (
    QdrantRetriever,
    RetrievalEntry,
    RetrievalError,
    RetrievalMode,
    RetrievalProfile,
    SearchHit,
    SparseVocabulary,
)
from ai_intelligence.root_cause_assessment import (
    AssessmentError,
    build_assessment_v2,
    validate_persisted_assessment_binding,
)
from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    DocumentLifecycle,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    rights_review_identity,
)
from qdrant_client import QdrantClient


def fixtures():
    content = "Vibration above the documented threshold requires inspection."
    digest = hashlib.sha256(content.encode()).hexdigest()
    reviewed_at = datetime(2026, 12, 10, tzinfo=UTC)
    document = DocumentVersionRecord(
        document_id="doc_manual",
        version="1",
        title="Synthetic Manual Fixture",
        source_id="source_synthetic_fixture",
        source_family="EQUIPMENT_MANUALS",
        source_origin="INTERNAL_SYNTHETIC",
        authority_class="REFERENCE_MANUAL",
        rights_review_id=rights_review_identity(
            "source_synthetic_fixture",
            "APPROVED",
            "fixture-license",
            None,
            "fixture-rights-record",
            "test-fixture",
            reviewed_at,
        ),
        rights_status="APPROVED",
        license_identifier="fixture-license",
        terms_reference=None,
        rights_evidence_reference="fixture-rights-record",
        rights_reviewed_by="test-fixture",
        rights_reviewed_at=reviewed_at,
        effective_from=reviewed_at,
        effective_to=None,
        lifecycle=DocumentLifecycle.ACTIVE,
        language="en",
        content_sha256=digest,
        ingested_at=reviewed_at,
        raw_artifact_reference="fixture://synthetic-manual",
        parser_version="fixture-parser-v1",
        normalizer_version="fixture-normalizer-v1",
        chunk_policy_version="fixture-page-v1",
    )
    section_path = ("maintenance", "vibration")
    identity = json.dumps(
        [document.document_version_id, section_path, digest, 0],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    chunk = KnowledgeChunkRecord(
        chunk_id=f"kc_{hashlib.sha256(identity).hexdigest()}",
        document_version_id=document.document_version_id,
        section_path=section_path,
        ordinal=0,
        identity_occurrence=0,
        content=content,
        content_sha256=digest,
        source_location="page:4",
        chunk_policy_version="fixture-page-v1",
    )
    members = (document.document_version_id,)
    corpus_digest = hashlib.sha256(
        json.dumps(members, separators=(",", ":")).encode()
    ).hexdigest()
    corpus = CorpusVersionRecord(
        corpus_version_id=f"cv_{corpus_digest}",
        document_version_ids=members,
        content_sha256=corpus_digest,
        created_at=datetime(2026, 12, 10, tzinfo=UTC),
    )
    payload = {
        "corpus_version_id": corpus.corpus_version_id,
        "document_version_id": chunk.document_version_id,
        "chunk_id": chunk.chunk_id,
        "content": chunk.content,
        "content_sha256": chunk.content_sha256,
        "section_path": list(chunk.section_path),
        "ordinal": chunk.ordinal,
        "source_location": chunk.source_location,
        "chunk_policy_version": chunk.chunk_policy_version,
    }
    return (
        corpus,
        chunk,
        CitationResolver(
            corpus=corpus,
            canonical_document_versions=(document,),
            canonical_chunks=(chunk,),
            retrieval_profile_ids=("rp_fixture_1",),
        ),
        payload,
    )


def test_retrieval_hit_resolves_to_stable_canonical_citation() -> None:
    corpus, chunk, resolver, payload = fixtures()
    citation = resolver.resolve_hit(SearchHit("point-1", 0.8, payload))

    assert citation.evidence_type == "DOCUMENTARY"
    assert citation.corpus_version_id == corpus.corpus_version_id
    assert citation.document_version_id == chunk.document_version_id
    assert citation.chunk_id == chunk.chunk_id
    assert citation.source_location == "page:4"
    assert citation.section_path == chunk.section_path
    assert resolver.resolve_reference(citation) == citation


def test_resolver_rejects_fabricated_chunk_and_foreign_corpus() -> None:
    corpus, _, resolver, payload = fixtures()
    fabricated = dict(payload, chunk_id="kc_fabricated")
    with pytest.raises(RetrievalError, match="does not exist"):
        resolver.resolve_hit(SearchHit("point-2", 0.8, fabricated))

    foreign = dict(payload, corpus_version_id="cv_foreign")
    with pytest.raises(RetrievalError, match="outside the exact CorpusVersion"):
        resolver.resolve_hit(SearchHit("point-3", 0.8, foreign))
    assert corpus.corpus_version_id != "cv_foreign"


def test_resolver_rejects_tampered_text_or_span_and_fabricated_reference() -> None:
    _, _, resolver, payload = fixtures()
    tampered = dict(payload, source_location="page:999")
    with pytest.raises(RetrievalError, match="conflicts with canonical chunk"):
        resolver.resolve_hit(SearchHit("point-4", 0.8, tampered))

    real = resolver.resolve_hit(SearchHit("point-5", 0.8, payload))
    invented = DocumentaryCitation(
        citation_id=real.citation_id,
        evidence_type=real.evidence_type,
        corpus_version_id=real.corpus_version_id,
        document_version_id=real.document_version_id,
        chunk_id=real.chunk_id,
        section_path=real.section_path,
        source_location="page:999",
        content_sha256=real.content_sha256,
    )
    with pytest.raises(RetrievalError, match="differs from registry"):
        resolver.resolve_reference(invented)


def test_qdrant_retrieval_hit_resolves_to_canonical_citation() -> None:
    class Encoder:
        model_id = "citation-fixture-encoder"
        model_version = "test-v1"
        dimensions = 3

        def embed(self, texts):
            return [[1.0, 0.0, 1.0] for _ in texts]

    corpus, chunk_record, resolver, _ = fixtures()
    vocabulary = SparseVocabulary.from_chunks(corpus.corpus_version_id, (chunk_record,))
    profile = RetrievalProfile(
        corpus_version_id=corpus.corpus_version_id,
        collection_name=RetrievalProfile.collection_for(
            corpus.corpus_version_id,
            vocabulary.vocabulary_id,
            Encoder.model_id,
            Encoder.model_version,
            Encoder.dimensions,
        ),
        mode=RetrievalMode.HYBRID,
        sparse_vocabulary_id=vocabulary.vocabulary_id,
        dense_model_id=Encoder.model_id,
        dense_model_version=Encoder.model_version,
        dense_dimensions=Encoder.dimensions,
        top_k=1,
        candidate_k=2,
    )
    client = QdrantClient(":memory:")
    try:
        retriever = QdrantRetriever(client)
        retriever.index_corpus(
            profile=profile,
            corpus=corpus,
            entries=(RetrievalEntry(chunk_record, {}),),
            vocabulary=vocabulary,
            encoder=Encoder(),
        )
        result = retriever.retrieve(
            query="vibration inspection",
            profile=profile,
            vocabulary=vocabulary,
            encoder=Encoder(),
        )
        assert len(result.hits) == 1
        citation = resolver.resolve_hit(result.hits[0])
        assert citation.chunk_id == chunk_record.chunk_id
        assert citation.source_location == "page:4"
    finally:
        client.close()


def test_documentary_evidence_set_requires_canonical_reference_validation() -> None:
    corpus, chunk, resolver, payload = fixtures()
    citation = resolver.resolve_hit(SearchHit("point-6", 0.8, payload))
    evidence = {
        "evidence_class": "DOCUMENTARY",
        "evidence_id": citation.citation_id,
        "corpus_version_id": citation.corpus_version_id,
        "document_id": "doc_manual",
        "document_version_id": citation.document_version_id,
        "chunk_id": citation.chunk_id,
        "section_path": list(citation.section_path),
        "source_location": citation.source_location,
        "authority_class": "REFERENCE_MANUAL",
        "effective_status": "ACTIVE",
        "retrieval_method": "HYBRID",
        "rank": 1,
        "relevance_score": 0.8,
        "score_semantics": "RELEVANCE_ONLY",
        "content_sha256": citation.content_sha256,
        "excerpt": chunk.content,
        "retrieval_profile_id": "rp_fixture_1",
    }
    result = validate_documentary_evidence_set(
        (evidence,), corpus=corpus, resolver=resolver
    )
    assert result.corpus_version_id == corpus.corpus_version_id
    assert result.evidence[0].citation == citation
    assert len(result.evidence_set_sha256) == 64

    tampered = dict(evidence, source_location="page:999")
    with pytest.raises(RetrievalError, match="reference is unresolved"):
        validate_documentary_evidence_set((tampered,), corpus=corpus, resolver=resolver)

    wrong_document = dict(evidence, document_id="doc_fabricated")
    with pytest.raises(RetrievalError, match="differs from canonical"):
        validate_documentary_evidence_set(
            (wrong_document,), corpus=corpus, resolver=resolver
        )

    wrong_excerpt = dict(evidence, excerpt="tampered documentary text")
    with pytest.raises(RetrievalError, match="evidence values are invalid"):
        validate_documentary_evidence_set(
            (wrong_excerpt,), corpus=corpus, resolver=resolver
        )

    wrong_profile = dict(evidence, retrieval_profile_id="rp_unbound")
    with pytest.raises(RetrievalError, match="reference is unresolved"):
        validate_documentary_evidence_set(
            (wrong_profile,), corpus=corpus, resolver=resolver
        )


def test_resolved_documentary_evidence_binds_into_rca_output() -> None:
    corpus, chunk, resolver, payload = fixtures()
    citation = resolver.resolve_hit(SearchHit("point-7", 0.8, payload))
    documentary = {
        "evidence_class": "DOCUMENTARY",
        "evidence_id": citation.citation_id,
        "corpus_version_id": citation.corpus_version_id,
        "document_id": "doc_manual",
        "document_version_id": citation.document_version_id,
        "chunk_id": citation.chunk_id,
        "section_path": list(citation.section_path),
        "source_location": citation.source_location,
        "authority_class": "REFERENCE_MANUAL",
        "effective_status": "ACTIVE",
        "retrieval_method": "HYBRID",
        "rank": 1,
        "relevance_score": 0.8,
        "score_semantics": "RELEVANCE_ONLY",
        "content_sha256": citation.content_sha256,
        "excerpt": chunk.content,
        "retrieval_profile_id": "rp_fixture_1",
    }
    resolved = validate_documentary_evidence_set(
        (documentary,), corpus=corpus, resolver=resolver
    )
    assessment = build_assessment_v2(
        incident_id="incident-doc-1",
        world_id="world-doc-1",
        base_revision="twin-r1",
        evidence=(),
        documentary_evidence=resolved,
        hypotheses=(
            {
                "hypothesis_id": "H-doc-1",
                "rank": 1,
                "statement": "A documented threshold may be relevant for review.",
                "supporting_evidence_ids": [citation.citation_id],
                "counter_evidence_ids": [],
                "confidence_context": "LOW",
                "alternatives": ["The source may not describe this component."],
            },
        ),
        created_at=datetime(2026, 12, 23, tzinfo=UTC),
    )

    assert assessment["evidence"] == []
    assert assessment["contract_version"] == "ai.root-cause-assessment.v2"
    assert assessment["documentary_evidence"] == [documentary]
    assert assessment["documentary_evidence_set_sha256"] == resolved.evidence_set_sha256
    validate_persisted_assessment_binding(assessment, expected_world_id="world-doc-1")

    tampered = json.loads(json.dumps(assessment))
    tampered["documentary_evidence"][0]["excerpt"] = "changed"
    with pytest.raises(AssessmentError, match="CONTRACT_INVALID|DIGEST_MISMATCH"):
        validate_persisted_assessment_binding(tampered, expected_world_id="world-doc-1")

    unknown = dict(assessment)
    unknown["hypotheses"] = [dict(assessment["hypotheses"][0])]
    unknown["hypotheses"][0]["supporting_evidence_ids"] = ["fabricated"]
    with pytest.raises(AssessmentError, match="BINDING_INVALID"):
        validate_persisted_assessment_binding(unknown, expected_world_id="world-doc-1")
