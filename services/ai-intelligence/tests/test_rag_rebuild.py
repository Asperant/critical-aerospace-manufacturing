from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest
from ai_intelligence.rag.rebuild import RebuildError, rebuild_corpus_index
from ai_intelligence.rag.retrieval import (
    QdrantRetriever,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
)
from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    DocumentLifecycle,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    rights_review_identity,
)
from qdrant_client import QdrantClient

NOW = datetime(2026, 12, 10, tzinfo=UTC)


class FixtureEncoder:
    model_id = "rebuild-fixture"
    model_version = "test-v1"
    dimensions = 3

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return [[1.0, 0.0, 1.0] for _ in texts]


def source_records():
    reviewed = NOW - timedelta(days=2)
    source_id = "source_rebuild_fixture"
    version = DocumentVersionRecord(
        document_id="doc_rebuild_fixture",
        version="v1",
        title="Rebuild fixture",
        source_id=source_id,
        source_family="EQUIPMENT_MANUALS",
        source_origin="PUBLIC_REFERENCE",
        authority_class="REFERENCE_MANUAL",
        rights_review_id=rights_review_identity(
            source_id,
            "APPROVED",
            "TEST-ONLY",
            None,
            "fixture://rights",
            "reviewer",
            reviewed,
        ),
        rights_status="APPROVED",
        license_identifier="TEST-ONLY",
        terms_reference=None,
        rights_evidence_reference="fixture://rights",
        rights_reviewed_by="reviewer",
        rights_reviewed_at=reviewed,
        effective_from=NOW - timedelta(days=1),
        effective_to=None,
        lifecycle=DocumentLifecycle.ACTIVE,
        language="en",
        content_sha256=hashlib.sha256(b"source fixture").hexdigest(),
        ingested_at=NOW - timedelta(days=1),
        raw_artifact_reference="fixture://rebuild-source",
        parser_version="fixture-parser/1",
        normalizer_version="fixture-normalizer/1",
        chunk_policy_version="fixture-chunks/1",
    )
    content = "fixture calibration procedure titanium inspection"
    content_sha = hashlib.sha256(content.encode()).hexdigest()
    section = ("procedure", "1")
    identity = json.dumps(
        [version.document_version_id, section, content_sha, 0], separators=(",", ":")
    ).encode()
    chunk = KnowledgeChunkRecord(
        chunk_id=f"kc_{hashlib.sha256(identity).hexdigest()}",
        document_version_id=version.document_version_id,
        section_path=section,
        ordinal=0,
        identity_occurrence=0,
        content=content,
        content_sha256=content_sha,
        source_location="page:1",
        chunk_policy_version="fixture-chunks/1",
    )
    corpus = CorpusVersionRecord.from_document_versions((version,), NOW)
    vocabulary = SparseVocabulary.from_chunks(corpus.corpus_version_id, (chunk,))
    encoder = FixtureEncoder()
    profile = RetrievalProfile(
        corpus_version_id=corpus.corpus_version_id,
        collection_name=RetrievalProfile.collection_for(
            corpus.corpus_version_id,
            vocabulary.vocabulary_id,
            encoder.model_id,
            encoder.model_version,
            encoder.dimensions,
        ),
        mode=RetrievalMode.HYBRID,
        sparse_vocabulary_id=vocabulary.vocabulary_id,
        dense_model_id=encoder.model_id,
        dense_model_version=encoder.model_version,
        dense_dimensions=encoder.dimensions,
        top_k=2,
        candidate_k=2,
    )
    return corpus, version, chunk, vocabulary, encoder, profile


def test_rebuild_is_idempotent_and_manifest_contains_no_source_text() -> None:
    corpus, version, chunk, vocabulary, encoder, profile = source_records()
    client = QdrantClient(":memory:")
    try:
        retriever = QdrantRetriever(client)
        kwargs = {
            "qdrant": retriever,
            "corpus": corpus,
            "chunks": (chunk,),
            "document_versions": {version.document_version_id: version},
            "vocabulary": vocabulary,
            "profile": profile,
            "encoder": encoder,
            "source_revision": "b" * 40,
        }
        first = rebuild_corpus_index(**kwargs)
        second = rebuild_corpus_index(**kwargs)
        assert first.run_id == second.run_id
        assert first.corpus_sha256 == second.corpus_sha256
        assert first.chunk_count == first.indexed_count == 1
        assert retriever.count_corpus(profile) == 1
        manifest = json.dumps(first.manifest())
        assert chunk.content not in manifest
        assert "fixture://" not in manifest
    finally:
        client.close()


def test_rebuild_rejects_incomplete_corpus_before_qdrant_write() -> None:
    corpus, version, chunk, vocabulary, encoder, profile = source_records()
    client = QdrantClient(":memory:")
    try:
        with pytest.raises(RebuildError, match="exact CorpusVersion membership"):
            rebuild_corpus_index(
                qdrant=QdrantRetriever(client),
                corpus=corpus,
                chunks=(),
                document_versions={version.document_version_id: version},
                vocabulary=vocabulary,
                profile=profile,
                encoder=encoder,
                source_revision="b" * 40,
            )
        assert not client.collection_exists(profile.collection_name)
    finally:
        client.close()


@pytest.mark.integration
def test_live_qdrant_drop_rebuild_and_parity() -> None:
    from ai_intelligence.rag.access import (
        PolicyBoundRetriever,
        RetrievalEligibilityPolicy,
    )

    url = os.environ.get("CAP_QDRANT_URL")
    api_key = os.environ.get("CAP_QDRANT_API_KEY")
    if not url or not api_key:
        pytest.skip("CAP_QDRANT_URL and CAP_QDRANT_API_KEY are required")

    corpus, version, chunk, vocabulary, encoder, profile = source_records()
    client = QdrantClient(url=url, api_key=api_key, timeout=30)
    try:
        retriever = QdrantRetriever(client)
        policy_retriever = PolicyBoundRetriever(retriever)
        policy = RetrievalEligibilityPolicy(NOW)
        kwargs = {
            "qdrant": retriever,
            "corpus": corpus,
            "chunks": (chunk,),
            "document_versions": {version.document_version_id: version},
            "vocabulary": vocabulary,
            "profile": profile,
            "encoder": encoder,
            "source_revision": "b" * 40,
        }
        initial = rebuild_corpus_index(**kwargs)
        assert retriever.count_corpus(profile) == 1
        before_hits = [
            hit.payload["chunk_id"]
            for hit in policy_retriever.retrieve(
                query="titanium inspection",
                profile=profile,
                vocabulary=vocabulary,
                encoder=encoder,
                policy=policy,
            ).hits
        ]
        assert before_hits == [chunk.chunk_id]

        assert client.delete_collection(profile.collection_name) is True
        assert not client.collection_exists(profile.collection_name)

        rebuilt = rebuild_corpus_index(**kwargs)
        assert rebuilt.run_id == initial.run_id
        assert rebuilt.corpus_sha256 == initial.corpus_sha256
        assert rebuilt.indexed_count == 1
        assert retriever.count_corpus(profile) == 1
        after_hits = [
            hit.payload["chunk_id"]
            for hit in policy_retriever.retrieve(
                query="titanium inspection",
                profile=profile,
                vocabulary=vocabulary,
                encoder=encoder,
                policy=policy,
            ).hits
        ]
        assert after_hits == before_hits
    finally:
        if client.collection_exists(profile.collection_name):
            client.delete_collection(profile.collection_name)
        client.close()
