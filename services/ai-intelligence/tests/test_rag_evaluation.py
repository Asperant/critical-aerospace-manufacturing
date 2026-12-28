from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime, timedelta

import pytest
from ai_intelligence.rag.access import (
    PolicyBoundRetriever,
    RetrievalEligibilityPolicy,
)
from ai_intelligence.rag.evaluation import (
    AblationArm,
    AblationArmId,
    AblationError,
    ArmAvailability,
    RetrievalAblationPlan,
    RetrievalBinding,
    RetrievalQuery,
    RetrievalQuerySet,
    run_retrieval_ablation,
)
from ai_intelligence.rag.retrieval import (
    QdrantRetriever,
    RetrievalEntry,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
)
from cap_rag_corpus_registry.records import CorpusVersionRecord, KnowledgeChunkRecord
from qdrant_client import QdrantClient

NOW = datetime(2026, 12, 10, tzinfo=UTC)


class _FixtureEncoder:
    model_id = "rag-007-fixture-hash"
    model_version = "test-only-v1"
    dimensions = 3

    def embed(self, texts):
        return [[1.0, 0.0, 1.0] for _ in texts]


def _chunk(document_id: str, ordinal: int, content: str) -> KnowledgeChunkRecord:
    section = ("evaluation-fixture", str(ordinal))
    digest = hashlib.sha256(content.encode()).hexdigest()
    identity = json.dumps(
        [document_id, section, digest, 0], separators=(",", ":")
    ).encode()
    return KnowledgeChunkRecord(
        chunk_id=f"kc_{hashlib.sha256(identity).hexdigest()}",
        document_version_id=document_id,
        section_path=section,
        ordinal=ordinal,
        identity_occurrence=0,
        content=content,
        content_sha256=digest,
        source_location=f"fixture:{ordinal}",
        chunk_policy_version="test-fixture-v1",
    )


def test_ablation_is_corpus_bound_reproducible_and_reports_unresolved_arms() -> None:
    members = ("dv_a", "dv_b")
    corpus_digest = hashlib.sha256(
        json.dumps(members, separators=(",", ":")).encode()
    ).hexdigest()
    corpus = CorpusVersionRecord(
        corpus_version_id=f"cv_{corpus_digest}",
        document_version_ids=members,
        content_sha256=corpus_digest,
        created_at=NOW,
    )
    chunks = (
        _chunk("dv_a", 0, "titanium chatter machining procedure"),
        _chunk("dv_b", 1, "inspection fixture wear"),
    )
    vocabulary = SparseVocabulary.from_chunks(corpus.corpus_version_id, chunks)
    profile = RetrievalProfile(
        corpus_version_id=corpus.corpus_version_id,
        collection_name=RetrievalProfile.collection_for(
            corpus.corpus_version_id, vocabulary.vocabulary_id, "fixture", "v1", 3
        ),
        mode=RetrievalMode.SPARSE,
        sparse_vocabulary_id=vocabulary.vocabulary_id,
        dense_model_id="fixture",
        dense_model_version="v1",
        dense_dimensions=3,
        top_k=2,
        candidate_k=2,
    )
    client = QdrantClient(":memory:")
    try:
        indexer = QdrantRetriever(client)
        indexer.index_corpus(
            profile=profile,
            corpus=corpus,
            entries=tuple(
                RetrievalEntry(
                    chunk,
                    {
                        "rights_status": "APPROVED",
                        "document_lifecycle": "ACTIVE",
                        "effective_from_epoch_ms": int(
                            (NOW - timedelta(days=1)).timestamp() * 1000
                        ),
                        "effective_to_epoch_ms": None,
                    },
                )
                for chunk in chunks
            ),
            vocabulary=vocabulary,
            encoder=type(
                "Encoder",
                (),
                {
                    "model_id": "fixture",
                    "model_version": "v1",
                    "dimensions": 3,
                    "embed": lambda self, texts: [[1.0, 0.0, 0.0] for _ in texts],
                },
            )(),
        )
        query_set = RetrievalQuerySet(
            corpus_version_id=corpus.corpus_version_id,
            queries=(RetrievalQuery("q1", "titanium chatter", (chunks[0].chunk_id,)),),
        )
        arms = (
            AblationArm(AblationArmId.NO_RETRIEVAL, None, ArmAvailability.AVAILABLE),
            AblationArm(
                AblationArmId.SPARSE, RetrievalMode.SPARSE, ArmAvailability.AVAILABLE
            ),
            AblationArm(
                AblationArmId.DENSE,
                RetrievalMode.DENSE,
                ArmAvailability.WAITING_DECISION,
                ("OD-RAG-02 embedding identity",),
            ),
            AblationArm(
                AblationArmId.HYBRID,
                RetrievalMode.HYBRID,
                ArmAvailability.WAITING_DECISION,
                ("OD-RAG-02 embedding identity",),
            ),
            AblationArm(
                AblationArmId.PROPOSED,
                RetrievalMode.HYBRID,
                ArmAvailability.WAITING_DECISION,
                ("OD-RAG-02 production profile",),
            ),
        )
        plan = RetrievalAblationPlan(corpus.corpus_version_id, 2, arms)
        encoder = type(
            "Encoder",
            (),
            {
                "model_id": "fixture",
                "model_version": "v1",
                "dimensions": 3,
                "embed": lambda self, texts: [[1.0, 0.0, 0.0] for _ in texts],
            },
        )()
        bound = PolicyBoundRetriever(indexer)
        eligibility = RetrievalEligibilityPolicy(NOW)
        first = run_retrieval_ablation(
            plan=plan,
            query_set=query_set,
            bindings={
                AblationArmId.SPARSE: RetrievalBinding(profile, vocabulary, encoder)
            },
            retriever=bound,
            eligibility=eligibility,
            source_revision="a" * 40,
        )
        second = run_retrieval_ablation(
            plan=plan,
            query_set=query_set,
            bindings={
                AblationArmId.SPARSE: RetrievalBinding(profile, vocabulary, encoder)
            },
            retriever=bound,
            eligibility=eligibility,
            source_revision="a" * 40,
        )
        assert first == second
        assert first["arms"]["RAG-B1"]["recall_at_k"] == 1.0
        assert first["arms"]["RAG-B0"]["recall_at_k"] == 0.0
        assert first["arms"]["RAG-B2"]["status"] == "WAITING_DECISION"
        assert first["eligibility_as_of"] == NOW.isoformat()
        assert "titanium chatter" not in json.dumps(first)
    finally:
        client.close()


def test_ablation_rejects_profiles_outside_plan_corpus() -> None:
    query = RetrievalQuerySet("cv_a", (RetrievalQuery("q1", "x", ("kc_x",)),))
    arms = (
        AblationArm(AblationArmId.NO_RETRIEVAL, None, ArmAvailability.AVAILABLE),
        AblationArm(
            AblationArmId.SPARSE,
            RetrievalMode.SPARSE,
            ArmAvailability.WAITING_DECISION,
            ("fixture",),
        ),
        AblationArm(
            AblationArmId.DENSE,
            RetrievalMode.DENSE,
            ArmAvailability.WAITING_DECISION,
            ("fixture",),
        ),
        AblationArm(
            AblationArmId.HYBRID,
            RetrievalMode.HYBRID,
            ArmAvailability.WAITING_DECISION,
            ("fixture",),
        ),
        AblationArm(
            AblationArmId.PROPOSED,
            RetrievalMode.HYBRID,
            ArmAvailability.WAITING_DECISION,
            ("fixture",),
        ),
    )
    with pytest.raises(AblationError, match="different CorpusVersions"):
        run_retrieval_ablation(
            plan=RetrievalAblationPlan("cv_b", 1, arms),
            query_set=query,
            bindings={},
            retriever=PolicyBoundRetriever(QdrantRetriever(QdrantClient(":memory:"))),
            eligibility=RetrievalEligibilityPolicy(NOW),
            source_revision="a" * 40,
            include_latency=True,
        )


@pytest.mark.integration
def test_live_qdrant_index_and_policy_bound_retrieval() -> None:
    url = os.environ.get("CAP_QDRANT_URL")
    api_key = os.environ.get("CAP_QDRANT_API_KEY")
    if not url or not api_key:
        pytest.skip("CAP_QDRANT_URL and CAP_QDRANT_API_KEY are required")
    # Cold Qdrant startup can take longer than the fast unit-test budget while
    # creating payload indexes; this is a smoke test, not a latency benchmark.
    client = QdrantClient(url=url, api_key=api_key, timeout=30)
    members = ("dv_live_fixture",)
    corpus_digest = hashlib.sha256(
        json.dumps(members, separators=(",", ":")).encode()
    ).hexdigest()
    corpus = CorpusVersionRecord(
        corpus_version_id=f"cv_{corpus_digest}",
        document_version_ids=members,
        content_sha256=corpus_digest,
        created_at=NOW,
    )
    item = _chunk(members[0], 0, "live Qdrant fixture titanium inspection")
    vocabulary = SparseVocabulary.from_chunks(corpus.corpus_version_id, (item,))
    encoder = _FixtureEncoder()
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
        top_k=1,
        candidate_k=1,
    )
    indexer = QdrantRetriever(client)
    indexed = False
    try:
        indexer.index_corpus(
            profile=profile,
            corpus=corpus,
            entries=(
                RetrievalEntry(
                    item,
                    {
                        "rights_status": "APPROVED",
                        "document_lifecycle": "ACTIVE",
                        "effective_from_epoch_ms": int(
                            (NOW - timedelta(days=1)).timestamp() * 1000
                        ),
                        "effective_to_epoch_ms": None,
                    },
                ),
            ),
            vocabulary=vocabulary,
            encoder=encoder,
        )
        indexed = True
        result = PolicyBoundRetriever(indexer).retrieve(
            query="titanium inspection",
            profile=profile,
            vocabulary=vocabulary,
            encoder=encoder,
            policy=RetrievalEligibilityPolicy(NOW),
        )
        assert [hit.payload["chunk_id"] for hit in result.hits] == [item.chunk_id]
        assert result.corpus_version_id == corpus.corpus_version_id
    finally:
        if indexed and client.collection_exists(profile.collection_name):
            client.delete_collection(profile.collection_name)


def test_ablation_reports_language_slices_and_latency_summary() -> None:
    members = ("dv_lang",)
    corpus_digest = hashlib.sha256(
        json.dumps(members, separators=(",", ":")).encode()
    ).hexdigest()
    corpus = CorpusVersionRecord(
        corpus_version_id=f"cv_{corpus_digest}",
        document_version_ids=members,
        content_sha256=corpus_digest,
        created_at=NOW,
    )
    chunk_a = _chunk(members[0], 0, "titanium chatter suppression")
    chunk_b = _chunk(members[0], 1, "flank wear land tool life")
    vocabulary = SparseVocabulary.from_chunks(
        corpus.corpus_version_id, (chunk_a, chunk_b)
    )
    encoder = _FixtureEncoder()
    collection = RetrievalProfile.collection_for(
        corpus.corpus_version_id,
        vocabulary.vocabulary_id,
        encoder.model_id,
        encoder.model_version,
        encoder.dimensions,
    )
    client = QdrantClient(":memory:")
    try:
        retriever = QdrantRetriever(client)
        sparse_profile = RetrievalProfile(
            corpus_version_id=corpus.corpus_version_id,
            collection_name=collection,
            mode=RetrievalMode.SPARSE,
            sparse_vocabulary_id=vocabulary.vocabulary_id,
            dense_model_id=encoder.model_id,
            dense_model_version=encoder.model_version,
            dense_dimensions=encoder.dimensions,
            top_k=2,
            candidate_k=2,
        )
        retriever.index_corpus(
            profile=sparse_profile,
            corpus=corpus,
            entries=(
                RetrievalEntry(
                    chunk_a,
                    {
                        "rights_status": "APPROVED",
                        "document_lifecycle": "ACTIVE",
                        "effective_from_epoch_ms": int(
                            (NOW - timedelta(days=1)).timestamp() * 1000
                        ),
                        "effective_to_epoch_ms": None,
                    },
                ),
                RetrievalEntry(
                    chunk_b,
                    {
                        "rights_status": "APPROVED",
                        "document_lifecycle": "ACTIVE",
                        "effective_from_epoch_ms": int(
                            (NOW - timedelta(days=1)).timestamp() * 1000
                        ),
                        "effective_to_epoch_ms": None,
                    },
                ),
            ),
            vocabulary=vocabulary,
            encoder=encoder,
        )
        query_set = RetrievalQuerySet(
            corpus_version_id=corpus.corpus_version_id,
            queries=(
                RetrievalQuery(
                    "q-en", "titanium chatter", (chunk_a.chunk_id,), language="en"
                ),
                RetrievalQuery(
                    "q-tr", "flank wear tool", (chunk_b.chunk_id,), language="tr"
                ),
            ),
        )
        plan = RetrievalAblationPlan(
            corpus_version_id=corpus.corpus_version_id,
            top_k=2,
            arms=(
                AblationArm(
                    AblationArmId.NO_RETRIEVAL, None, ArmAvailability.AVAILABLE
                ),
                AblationArm(
                    AblationArmId.SPARSE,
                    RetrievalMode.SPARSE,
                    ArmAvailability.AVAILABLE,
                ),
                AblationArm(
                    AblationArmId.DENSE,
                    RetrievalMode.DENSE,
                    ArmAvailability.WAITING_DECISION,
                    ("test",),
                ),
                AblationArm(
                    AblationArmId.HYBRID,
                    RetrievalMode.HYBRID,
                    ArmAvailability.WAITING_DECISION,
                    ("test",),
                ),
                AblationArm(
                    AblationArmId.PROPOSED,
                    RetrievalMode.HYBRID,
                    ArmAvailability.WAITING_DECISION,
                    ("test",),
                ),
            ),
        )
        report = run_retrieval_ablation(
            plan=plan,
            query_set=query_set,
            bindings={
                AblationArmId.SPARSE: RetrievalBinding(sparse_profile, vocabulary, None)
            },
            retriever=PolicyBoundRetriever(retriever),
            eligibility=RetrievalEligibilityPolicy(NOW),
            source_revision="a" * 40,
            include_latency=True,
        )
        sparse_arm = report["arms"]["RAG-B1"]
        assert "latency_ms" in sparse_arm
        assert sparse_arm["latency_ms"]["p95_ms"] >= 0.0
        assert set(sparse_arm["by_language"]) == {"en", "tr"}
        assert sparse_arm["by_language"]["en"]["recall_at_k"] == 1.0
    finally:
        client.close()
        client.close()
