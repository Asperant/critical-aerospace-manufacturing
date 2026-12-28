"""Isolated live Qdrant verification for WP-RAG-002 retrieval modes and NFR-PERF-006."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ai_intelligence.rag.access import (
    PolicyBoundRetriever,
    RetrievalEligibilityPolicy,
)
from ai_intelligence.rag.retrieval import (
    QdrantRetriever,
    RetrievalEntry,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
    summarize_latencies_ms,
)
from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    KnowledgeChunkRecord,
)
from qdrant_client import QdrantClient


class _DeterministicTestEncoder:
    model_id = "test-only/deterministic-unit-encoder"
    model_version = "wp-rag-002-qdrant-smoke-v1"
    dimensions = 16

    def embed(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            raw = [((digest[idx] / 255.0) * 2.0) - 1.0 for idx in range(self.dimensions)]
            norm = sum(val * val for val in raw) ** 0.5 or 1.0
            vectors.append([val / norm for val in raw])
        return vectors


def _build_chunks(document_version_id: str) -> tuple[KnowledgeChunkRecord, ...]:
    texts = (
        "Titanium Ti-6Al-4V chatter suppression during high-speed end milling.",
        "Spindle bearing thermal drift on CNC-04 triggers tolerance excursion.",
        "Coolant nozzle alignment prevents built-up edge on carbide inserts.",
        "Work order WO-2026-001 tool wear threshold exceeded at 420 minutes.",
        "Vibration harmonic at 1450 Hz indicates regenerative chatter onset.",
        "Surface roughness Ra 1.6 micrometer limit breached on lot LOT-882.",
        "Acoustic emission spike precedes flank wear fracture on roughing pass.",
        "Feed rate reduction by 15 percent stabilizes thin-wall aerospace rib.",
    )
    chunks: list[KnowledgeChunkRecord] = []
    for ordinal, text in enumerate(texts):
        content_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
        identity = json.dumps(
            [document_version_id, ("section", f"p{ordinal + 1}"), content_sha256, 0],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        chunks.append(
            KnowledgeChunkRecord(
                chunk_id=f"kc_{hashlib.sha256(identity).hexdigest()}",
                document_version_id=document_version_id,
                section_path=("section", f"p{ordinal + 1}"),
                ordinal=ordinal,
                identity_occurrence=0,
                content=text,
                content_sha256=content_sha256,
                source_location=f"fixture://wp-rag-002/p{ordinal + 1}",
                chunk_policy_version="wp-rag-002-fixture/1",
            )
        )
    return tuple(chunks)


def run() -> dict[str, Any]:
    url = os.environ["CAP_QDRANT_URL"]
    api_key = os.environ["CAP_QDRANT_API_KEY"]
    client = QdrantClient(url=url, api_key=api_key, timeout=30)
    now = datetime.now(UTC)
    doc_id = "dv_wp_rag_002_qdrant_smoke_v1"
    corpus_digest = hashlib.sha256(
        json.dumps([doc_id], separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    corpus = CorpusVersionRecord(
        corpus_version_id=f"cv_{corpus_digest}",
        document_version_ids=(doc_id,),
        content_sha256=corpus_digest,
        created_at=now,
    )
    chunks = _build_chunks(doc_id)
    vocabulary = SparseVocabulary.from_chunks(corpus.corpus_version_id, chunks)
    restored_vocab = SparseVocabulary.from_json(vocabulary.to_json())
    assert restored_vocab.vocabulary_id == vocabulary.vocabulary_id

    encoder = _DeterministicTestEncoder()
    collection_name = RetrievalProfile.collection_for(
        corpus.corpus_version_id,
        vocabulary.vocabulary_id,
        encoder.model_id,
        encoder.model_version,
        encoder.dimensions,
    )
    retriever = QdrantRetriever(client)
    policy_retriever = PolicyBoundRetriever(retriever)
    policy = RetrievalEligibilityPolicy(now)
    entries = tuple(
        RetrievalEntry(
            chunk,
            {
                "rights_status": "APPROVED",
                "document_lifecycle": "ACTIVE",
                "effective_from_epoch_ms": int((now - timedelta(days=1)).timestamp() * 1000),
                "effective_to_epoch_ms": None,
            },
        )
        for chunk in chunks
    )
    queries = (
        "titanium chatter milling",
        "spindle bearing thermal drift CNC-04",
        "WO-2026-001 tool wear",
        "regenerative chatter 1450 Hz",
        "surface roughness LOT-882",
    )

    indexed = False
    try:
        base_profile = RetrievalProfile(
            corpus_version_id=corpus.corpus_version_id,
            collection_name=collection_name,
            mode=RetrievalMode.HYBRID,
            sparse_vocabulary_id=vocabulary.vocabulary_id,
            dense_model_id=encoder.model_id,
            dense_model_version=encoder.model_version,
            dense_dimensions=encoder.dimensions,
            top_k=3,
            candidate_k=8,
        )
        indexed_count = retriever.index_corpus(
            profile=base_profile,
            corpus=corpus,
            entries=entries,
            vocabulary=vocabulary,
            encoder=encoder,
        )
        indexed = True

        mode_results: dict[str, Any] = {}
        for mode in (RetrievalMode.SPARSE, RetrievalMode.DENSE, RetrievalMode.HYBRID):
            profile = RetrievalProfile.from_json(
                RetrievalProfile(
                    corpus_version_id=corpus.corpus_version_id,
                    collection_name=collection_name,
                    mode=mode,
                    sparse_vocabulary_id=vocabulary.vocabulary_id,
                    dense_model_id=encoder.model_id,
                    dense_model_version=encoder.model_version,
                    dense_dimensions=encoder.dimensions,
                    top_k=3,
                    candidate_k=8,
                ).to_json()
            )
            latencies: list[float] = []
            hit_counts: list[int] = []
            for query in queries:
                res = policy_retriever.retrieve(
                    query=query,
                    profile=profile,
                    vocabulary=vocabulary,
                    encoder=None if mode is RetrievalMode.SPARSE else encoder,
                    policy=policy,
                )
                latencies.append(res.elapsed_ms)
                hit_counts.append(len(res.hits))
            summary = summarize_latencies_ms(latencies)
            assert summary["p95_ms"] <= 2000.0
            mode_results[mode.value] = {
                "profile_id": profile.profile_id,
                "query_count": len(queries),
                "min_hits": min(hit_counts),
                "max_hits": max(hit_counts),
                "latency_ms": summary,
                "nfr_perf_006_p95_le_2000ms": summary["p95_ms"] <= 2000.0,
            }

        return {
            "schema": "wp-rag-002-qdrant-modes-verification/v1",
            "work_package": "WP-RAG-002",
            "executed_at_utc": now.isoformat(),
            "qdrant_image": "qdrant/qdrant:v1.19.2",
            "isolated_ephemeral_container": True,
            "acceptance_claim": False,
            "corpus_version_id": corpus.corpus_version_id,
            "sparse_vocabulary_id": vocabulary.vocabulary_id,
            "collection_name": collection_name,
            "indexed_points": indexed_count,
            "encoder_note": "deterministic fixture encoder used for Qdrant transport/fusion/latency verification; not a relevance quality claim",
            "modes": mode_results,
        }
    finally:
        if indexed and client.collection_exists(collection_name):
            client.delete_collection(collection_name)
        client.close()


if __name__ == "__main__":
    output = run()
    out_path = Path(__file__).with_name("RUN-QDRANT-MODES-20261226.json")
    out_path.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(output, indent=2, sort_keys=True))
