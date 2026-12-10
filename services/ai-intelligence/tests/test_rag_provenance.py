from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

import pytest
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
from cap_rag_corpus_registry.records import CorpusVersionRecord, KnowledgeChunkRecord
from qdrant_client import QdrantClient


def fixtures():
    content = "Vibration above the documented threshold requires inspection."
    digest = hashlib.sha256(content.encode()).hexdigest()
    section_path = ("maintenance", "vibration")
    identity = json.dumps(
        ["dv_manual_v1", section_path, digest, 0],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    chunk = KnowledgeChunkRecord(
        chunk_id=f"kc_{hashlib.sha256(identity).hexdigest()}",
        document_version_id="dv_manual_v1",
        section_path=section_path,
        ordinal=0,
        identity_occurrence=0,
        content=content,
        content_sha256=digest,
        source_location="page:4",
        chunk_policy_version="fixture-page-v1",
    )
    members = ("dv_manual_v1",)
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
        CitationResolver(corpus=corpus, canonical_chunks=(chunk,)),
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
