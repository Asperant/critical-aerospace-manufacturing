from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime

import pytest
from ai_intelligence.rag.retrieval import (
    QdrantRetriever,
    RetrievalEntry,
    RetrievalError,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
)
from cap_rag_corpus_registry.records import CorpusVersionRecord, KnowledgeChunkRecord
from qdrant_client import QdrantClient, models


class FixtureEncoder:
    model_id = "fixture-hash-embedding"
    model_version = "test-only-v1"
    dimensions = 4

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        vectors = []
        for text in texts:
            normalized = text.casefold()
            vectors.append(
                [
                    float("titanium" in normalized),
                    float("chatter" in normalized),
                    float("inspection" in normalized),
                    float("fixture" in normalized),
                ]
            )
        return vectors


def chunk(
    document_version_id: str, content: str, ordinal: int = 0
) -> KnowledgeChunkRecord:
    section_path = ("test", f"section-{ordinal}")
    content_sha = hashlib.sha256(content.encode()).hexdigest()
    identity = json.dumps(
        [document_version_id, section_path, content_sha, 0],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    return KnowledgeChunkRecord(
        chunk_id=f"kc_{hashlib.sha256(identity).hexdigest()}",
        document_version_id=document_version_id,
        section_path=section_path,
        ordinal=ordinal,
        identity_occurrence=0,
        content=content,
        content_sha256=content_sha,
        source_location=f"page:{ordinal + 1}",
        chunk_policy_version="fixture-page-v1",
    )


def corpus(*document_version_ids: str) -> CorpusVersionRecord:
    members = tuple(sorted(document_version_ids))
    digest = hashlib.sha256(
        json.dumps(members, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    return CorpusVersionRecord(
        corpus_version_id=f"cv_{digest}",
        document_version_ids=members,
        content_sha256=digest,
        created_at=datetime(2026, 12, 10, tzinfo=UTC),
    )


def profile_for(
    version: CorpusVersionRecord,
    vocabulary: SparseVocabulary,
    mode: RetrievalMode = RetrievalMode.HYBRID,
    *,
    collection_name: str | None = None,
) -> RetrievalProfile:
    return RetrievalProfile(
        corpus_version_id=version.corpus_version_id,
        collection_name=collection_name
        or RetrievalProfile.collection_for(
            version.corpus_version_id,
            vocabulary.vocabulary_id,
            FixtureEncoder.model_id,
            FixtureEncoder.model_version,
            FixtureEncoder.dimensions,
        ),
        mode=mode,
        sparse_vocabulary_id=vocabulary.vocabulary_id,
        dense_model_id=FixtureEncoder.model_id,
        dense_model_version=FixtureEncoder.model_version,
        dense_dimensions=FixtureEncoder.dimensions,
        top_k=2,
        candidate_k=4,
    )


def indexed_fixture(collection_name: str | None = None):
    version = corpus("dv_a", "dv_b")
    chunks = (
        chunk("dv_a", "Titanium chatter appears during rough machining.", 0),
        chunk("dv_b", "Inspection confirms a fixture wear observation.", 1),
    )
    vocabulary = SparseVocabulary.from_chunks(version.corpus_version_id, chunks)
    profile = profile_for(version, vocabulary, collection_name=collection_name)
    client = QdrantClient(":memory:")
    retriever = QdrantRetriever(client)
    indexed = retriever.index_corpus(
        profile=profile,
        corpus=version,
        entries=(
            RetrievalEntry(chunks[0], {"rights_status": "APPROVED"}),
            RetrievalEntry(chunks[1], {"rights_status": "APPROVED"}),
        ),
        vocabulary=vocabulary,
        encoder=FixtureEncoder(),
    )
    assert indexed == 2
    return client, retriever, version, vocabulary, profile


def test_profile_identity_binds_mode_corpus_vocabulary_and_embedding() -> None:
    version = corpus("dv_a")
    chunks = (chunk("dv_a", "CNC-5AX-07 chatter fixture"),)
    vocabulary = SparseVocabulary.from_chunks(version.corpus_version_id, chunks)
    base = profile_for(version, vocabulary)
    alternate = profile_for(version, vocabulary, RetrievalMode.DENSE)

    assert base.profile_id.startswith("rp_")
    assert base.profile_id != alternate.profile_id
    assert base.to_dict()["corpus_version_id"] == version.corpus_version_id
    assert base.to_dict()["sparse_vocabulary_id"] == vocabulary.vocabulary_id
    assert base.collection_name != RetrievalProfile.collection_for(
        "cv_other",
        vocabulary.vocabulary_id,
        FixtureEncoder.model_id,
        FixtureEncoder.model_version,
        4,
    )
    other_vocabulary = SparseVocabulary.from_chunks(
        version.corpus_version_id, (chunk("dv_a", "different vocabulary"),)
    )
    assert base.collection_name != RetrievalProfile.collection_for(
        version.corpus_version_id,
        other_vocabulary.vocabulary_id,
        FixtureEncoder.model_id,
        FixtureEncoder.model_version,
        4,
    )


def test_vocabulary_is_stable_and_preserves_exact_identifiers() -> None:
    version = corpus("dv_a")
    chunks = (
        chunk("dv_a", "CNC-5AX-07 uses tool_id=H13."),
        chunk("dv_a", "cnc-5ax-07 wear at 2.1 mm."),
    )
    forward = SparseVocabulary.from_chunks(version.corpus_version_id, chunks)
    reverse = SparseVocabulary.from_chunks(
        version.corpus_version_id, tuple(reversed(chunks))
    )

    assert forward.vocabulary_id == reverse.vocabulary_id
    assert "cnc-5ax-07" in forward.tokens
    assert forward.encode("CNC-5AX-07") is not None
    assert forward.encode("UNKNOWN-CODE-999") is None


def test_qdrant_sparse_dense_and_native_hybrid_modes() -> None:
    client, retriever, version, vocabulary, hybrid = indexed_fixture()
    try:
        for mode in (RetrievalMode.SPARSE, RetrievalMode.DENSE, RetrievalMode.HYBRID):
            profile = profile_for(version, vocabulary, mode)
            result = retriever.retrieve(
                query="titanium chatter rough machining",
                profile=profile,
                vocabulary=vocabulary,
                encoder=FixtureEncoder(),
            )
            assert result.profile_id == profile.profile_id
            assert result.corpus_version_id == version.corpus_version_id
            assert result.mode is mode
            assert result.elapsed_ms >= 0
            assert result.hits
            assert result.hits[0].payload["document_version_id"] == "dv_a"
    finally:
        client.close()


def test_hybrid_scopes_candidates_to_exact_corpus_and_security_filter() -> None:
    client, retriever, version, vocabulary, profile = indexed_fixture()
    other = corpus("dv_c")
    other_chunk = chunk("dv_c", "Titanium chatter is indexed in another corpus.")
    # Simulate a stale or misrouted foreign point. Query-time binding must still
    # exclude it even if another writer bypassed the scoped indexer.
    client.upsert(
        collection_name=profile.collection_name,
        points=[
            models.PointStruct(
                id="00000000-0000-4000-8000-000000000099",
                vector={
                    "dense": [1.0, 0.0, 0.0, 0.0],
                    "lexical": vocabulary.encode(other_chunk.content),
                },
                payload={
                    "corpus_version_id": other.corpus_version_id,
                    "document_version_id": "dv_c",
                    "chunk_id": other_chunk.chunk_id,
                    "content": other_chunk.content,
                    "rights_status": "APPROVED",
                },
            )
        ],
        wait=True,
    )
    try:
        result = retriever.retrieve(
            query="titanium chatter rough machining",
            profile=profile,
            vocabulary=vocabulary,
            encoder=FixtureEncoder(),
            filters=models.Filter(
                must=[
                    models.FieldCondition(
                        key="rights_status",
                        match=models.MatchValue(value="APPROVED"),
                    )
                ]
            ),
        )
        assert result.hits
        assert all(
            hit.payload["corpus_version_id"] == version.corpus_version_id
            for hit in result.hits
        )
        assert "dv_c" not in {hit.payload["document_version_id"] for hit in result.hits}
    finally:
        client.close()


def test_index_rejects_wrong_corpus_and_wrong_dense_model() -> None:
    client, retriever, version, vocabulary, profile = indexed_fixture()
    try:
        other = corpus("dv_c")
        other_chunk = chunk("dv_c", "A different document version.")
        other_vocabulary = SparseVocabulary.from_chunks(
            other.corpus_version_id, (other_chunk,)
        )
        with pytest.raises(RetrievalError, match="different CorpusVersion"):
            retriever.index_corpus(
                profile=profile,
                corpus=other,
                entries=(RetrievalEntry(other_chunk, {}),),
                vocabulary=other_vocabulary,
                encoder=FixtureEncoder(),
            )

        class WrongEncoder(FixtureEncoder):
            model_version = "unbound-v2"

        with pytest.raises(RetrievalError, match="identity does not match profile"):
            retriever.retrieve(
                query="titanium",
                profile=profile,
                vocabulary=vocabulary,
                encoder=WrongEncoder(),
            )
    finally:
        client.close()


def test_entry_metadata_cannot_replace_provenance() -> None:
    with pytest.raises(RetrievalError, match="cannot override"):
        RetrievalEntry(chunk("dv_a", "some text"), {"document_version_id": "dv_fake"})
