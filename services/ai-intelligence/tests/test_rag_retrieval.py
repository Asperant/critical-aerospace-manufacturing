from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from ai_intelligence.rag import bge_m3
from ai_intelligence.rag.bge_m3 import BgeM3ConfigurationError, BgeM3DenseEncoder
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


class FakeBgeM3Model:
    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors
        self.calls: list[dict[str, Any]] = []

    def encode(self, texts: list[str], **kwargs: Any) -> list[list[float]]:
        self.calls.append({"texts": texts, **kwargs})
        return self.vectors


class AmbiguousTruthVector(list[float]):
    def __bool__(self) -> bool:
        raise ValueError("array truth value is ambiguous")


def test_bge_m3_converts_array_vectors_to_safe_sequences() -> None:
    encoder = BgeM3DenseEncoder.__new__(BgeM3DenseEncoder)
    encoder._batch_size = 2
    encoder._model = FakeBgeM3Model(
        [AmbiguousTruthVector([1.0] + [0.0] * 1023)]  # type: ignore[list-item]
    )

    vectors = encoder.embed(["machining tool wear"])

    assert isinstance(vectors[0], tuple)
    assert vectors[0][0] == 1.0


def test_approved_bge_m3_identity_and_shared_normalized_encoding() -> None:
    encoder = BgeM3DenseEncoder.__new__(BgeM3DenseEncoder)
    encoder._batch_size = 2
    encoder._model = FakeBgeM3Model([[1.0] + [0.0] * 1023])
    assert encoder.model_id == "BAAI/bge-m3"
    assert encoder.dimensions == 1024
    assert encoder.model_revision == bge_m3.MODEL_REVISION
    assert bge_m3.MODEL_REVISION in encoder.model_version
    assert "torch-2.7.1" in encoder.model_version
    assert "transformers-5.27.0" in encoder.model_version
    assert "float32:l2:max-seq-512" in encoder.model_version
    assert encoder.embed(["machining tool wear"])[0][0] == 1.0
    call = encoder._model.calls[0]
    assert call["texts"] == ["machining tool wear"]
    assert call["batch_size"] == 2
    assert call["normalize_embeddings"] is True


def test_approved_bge_m3_rejects_non_normalized_or_invalid_vectors() -> None:
    encoder = BgeM3DenseEncoder.__new__(BgeM3DenseEncoder)
    encoder._batch_size = 1
    encoder._model = FakeBgeM3Model([[0.5] + [0.0] * 1023])
    with pytest.raises(BgeM3ConfigurationError, match="non-normalized"):
        encoder.embed(["query"])
    encoder._model = FakeBgeM3Model([[1.0] + [0.0] * 1022])
    with pytest.raises(BgeM3ConfigurationError, match="invalid dense vector"):
        encoder.embed(["query"])


def test_approved_bge_m3_artifact_verification_checks_actual_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"approved-model-artifact"
    (tmp_path / "model.safetensors").write_bytes(payload)
    monkeypatch.setattr(
        bge_m3,
        "MODEL_ARTIFACT_SHA256",
        {"model.safetensors": hashlib.sha256(payload).hexdigest()},
    )
    bge_m3.verify_artifacts(tmp_path)
    (tmp_path / "model.safetensors").write_bytes(b"tampered")
    with pytest.raises(BgeM3ConfigurationError, match="checksum mismatch"):
        bge_m3.verify_artifacts(tmp_path)


@pytest.mark.parametrize("batch_size,threads", [(0, 2), (9, 2), (2, 0), (2, 5)])
def test_approved_bge_m3_enforces_runtime_resource_bounds(
    batch_size: int, threads: int
) -> None:
    # Bounds are validated before the optional torch import or model download.
    with pytest.raises(BgeM3ConfigurationError):
        BgeM3DenseEncoder(batch_size=batch_size, torch_threads=threads)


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
    lexical_vector = vocabulary.encode(other_chunk.content)
    assert lexical_vector is not None
    client.upsert(
        collection_name=profile.collection_name,
        points=[
            models.PointStruct(
                id="00000000-0000-4000-8000-000000000099",
                vector={
                    "dense": [1.0, 0.0, 0.0, 0.0],
                    "lexical": lexical_vector,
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


def test_retrieval_profile_and_vocabulary_artifact_round_trip() -> None:
    from ai_intelligence.rag.retrieval import summarize_latencies_ms

    chunks = (
        chunk("dv_a", "chatter suppression in Ti-6Al-4V milling"),
        chunk("dv_a", "work-order WO-9001 spindle speed"),
    )
    vocab = SparseVocabulary.from_chunks("cv_a", chunks)
    restored_vocab = SparseVocabulary.from_json(vocab.to_json())
    assert restored_vocab == vocab
    assert restored_vocab.vocabulary_id == vocab.vocabulary_id

    tampered_vocab = vocab.to_dict()
    tampered_vocab["vocabulary_id"] = "sv_tampered"
    with pytest.raises(RetrievalError, match="canonical hash"):
        SparseVocabulary.from_dict(tampered_vocab)

    encoder = FixtureEncoder()
    collection = RetrievalProfile.collection_for(
        "cv_a",
        vocab.vocabulary_id,
        encoder.model_id,
        encoder.model_version,
        encoder.dimensions,
    )
    profile = RetrievalProfile(
        corpus_version_id="cv_a",
        collection_name=collection,
        mode=RetrievalMode.HYBRID,
        sparse_vocabulary_id=vocab.vocabulary_id,
        dense_model_id=encoder.model_id,
        dense_model_version=encoder.model_version,
        dense_dimensions=encoder.dimensions,
        top_k=5,
        candidate_k=20,
    )
    restored_profile = RetrievalProfile.from_json(profile.to_json())
    assert restored_profile == profile
    assert restored_profile.profile_id == profile.profile_id

    tampered_profile = profile.to_artifact_dict()
    tampered_profile["profile_id"] = "rp_tampered"
    with pytest.raises(RetrievalError, match="canonical hash"):
        RetrievalProfile.from_dict(tampered_profile)

    summary = summarize_latencies_ms([10.0, 20.0, 30.0, 40.0, 50.0])
    assert summary["count"] == 5.0
    assert summary["min_ms"] == 10.0
    assert summary["p50_ms"] == 30.0
    assert summary["p95_ms"] == 48.0
    assert summary["max_ms"] == 50.0
    with pytest.raises(RetrievalError, match="at least one"):
        summarize_latencies_ms([])


def test_weighted_rrf_profile_and_retrieval() -> None:
    corpus_rec = corpus("dv_a")
    chunks = (
        chunk("dv_a", "chatter suppression in titanium machining", ordinal=0),
        chunk("dv_a", "flank wear inspection fixture curve", ordinal=1),
    )
    vocab = SparseVocabulary.from_chunks(corpus_rec.corpus_version_id, chunks)
    encoder = FixtureEncoder()
    collection = RetrievalProfile.collection_for(
        corpus_rec.corpus_version_id,
        vocab.vocabulary_id,
        encoder.model_id,
        encoder.model_version,
        encoder.dimensions,
    )
    profile = RetrievalProfile(
        corpus_version_id=corpus_rec.corpus_version_id,
        collection_name=collection,
        mode=RetrievalMode.HYBRID,
        sparse_vocabulary_id=vocab.vocabulary_id,
        dense_model_id=encoder.model_id,
        dense_model_version=encoder.model_version,
        dense_dimensions=encoder.dimensions,
        top_k=2,
        candidate_k=2,
        fusion="WEIGHTED_RRF",
        dense_weight=0.85,
        sparse_weight=0.15,
    )
    restored = RetrievalProfile.from_json(profile.to_json())
    assert restored == profile
    assert restored.profile_id == profile.profile_id

    with pytest.raises(RetrievalError, match="summing to 1.0"):
        RetrievalProfile(
            corpus_version_id=corpus_rec.corpus_version_id,
            collection_name=collection,
            mode=RetrievalMode.HYBRID,
            sparse_vocabulary_id=vocab.vocabulary_id,
            dense_model_id=encoder.model_id,
            dense_model_version=encoder.model_version,
            dense_dimensions=encoder.dimensions,
            top_k=2,
            candidate_k=2,
            fusion="WEIGHTED_RRF",
            dense_weight=0.5,
            sparse_weight=0.1,
        )

    client = QdrantClient(":memory:")
    try:
        retriever = QdrantRetriever(client)
        retriever.index_corpus(
            profile=profile,
            corpus=corpus_rec,
            entries=tuple(RetrievalEntry(c, {}) for c in chunks),
            vocabulary=vocab,
            encoder=encoder,
        )
        res = retriever.retrieve(
            query="titanium chatter",
            profile=profile,
            vocabulary=vocab,
            encoder=encoder,
        )
        assert len(res.hits) == 2
        assert res.elapsed_ms > 0.0
        assert res.profile_id == profile.profile_id
    finally:
        client.close()
