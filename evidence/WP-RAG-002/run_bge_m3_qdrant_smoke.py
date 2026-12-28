"""Run a bounded BGE-M3 and Qdrant smoke on the existing reviewed corpus.

The measurement deliberately separates raw profile retrieval from the
mandatory active/rights eligibility filter. The current NASA corpus record is
REVIEWED, so it is expected to yield zero policy-eligible results until its
canonical lifecycle changes through its own authorized workflow.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import resource
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ai_intelligence.rag.access import (
    PolicyBoundRetriever,
    RetrievalEligibilityPolicy,
)
from ai_intelligence.rag.bge_m3 import (
    MAX_SEQUENCE_LENGTH,
    MODEL_ARTIFACT_SHA256_HEX_PARTS,
    MODEL_REVISION,
    TORCH_VERSION,
    BgeM3DenseEncoder,
)
from ai_intelligence.rag.ingestion import PageTextNormalizer, PdfTextParser
from ai_intelligence.rag.provenance import CitationResolver
from ai_intelligence.rag.retrieval import (
    QdrantRetriever,
    RetrievalEntry,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
)
from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    KnowledgeChunkRecord,
)
from qdrant_client import QdrantClient

SOURCE_URL = "https://ntrs.nasa.gov/api/citations/19740010017/downloads/19740010017.pdf"
SOURCE_SHA256 = "45802e731a08e096420e320ebee00e15c082a2960664b2f499ec1295860c9b9d"
DOCUMENT_VERSION_ID = (
    "dv_93bfe343e92f475bbbe02fa7b00db7ad2f6c99281d0fefc4e0abb544103f7143"
)
CORPUS_VERSION_ID = (
    "cv_bbe22ead92779f24b0b5caaad632b33eecae8af597035470101ba312d60d48a9"
)
CORPUS_DIGEST = "bbe22ead92779f24b0b5caaad632b33eecae8af597035470101ba312d60d48a9"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _read_source() -> bytes:
    request = urllib.request.Request(
        SOURCE_URL, headers={"User-Agent": "Campaign02-WP-RAG-002/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        source = response.read()
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise RuntimeError("source differs from the reviewed rights-bound corpus")
    return source


def _chunks(source: bytes) -> tuple[KnowledgeChunkRecord, ...]:
    units = PageTextNormalizer().normalize(PdfTextParser().parse(source))
    if len(units) != 75:
        raise RuntimeError(f"expected 75 reviewed page chunks, received {len(units)}")
    chunks: list[KnowledgeChunkRecord] = []
    for ordinal, unit in enumerate(units):
        digest = hashlib.sha256(unit.content.encode("utf-8")).hexdigest()
        identity = json.dumps(
            [DOCUMENT_VERSION_ID, unit.section_path, digest, 0],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        chunk_id = f"kc_{hashlib.sha256(identity).hexdigest()}"
        chunks.append(
            KnowledgeChunkRecord(
                chunk_id=chunk_id,
                document_version_id=DOCUMENT_VERSION_ID,
                section_path=unit.section_path,
                ordinal=ordinal,
                identity_occurrence=0,
                content=unit.content,
                content_sha256=digest,
                source_location=unit.source_location,
                chunk_policy_version="pdf-page-preserving/1",
            )
        )
    return tuple(chunks)


def run() -> dict[str, Any]:
    qdrant_url = os.environ.get("QDRANT_URL", "http://localhost:6333")
    api_key_file = os.environ.get("QDRANT_API_KEY_FILE")
    api_key = (
        Path(api_key_file).read_text(encoding="utf-8").strip()
        if api_key_file
        else os.environ.get("QDRANT_API_KEY")
    )
    client = QdrantClient(url=qdrant_url, api_key=api_key, timeout=20)
    collection_name = ""
    preexisting_collection = False
    try:
        source = _read_source()
        chunks = _chunks(source)
        corpus = CorpusVersionRecord(
            corpus_version_id=CORPUS_VERSION_ID,
            document_version_ids=(DOCUMENT_VERSION_ID,),
            content_sha256=CORPUS_DIGEST,
            created_at=datetime.now(UTC),
        )
        vocabulary = SparseVocabulary.from_chunks(CORPUS_VERSION_ID, chunks)
        process_rss_before_model_kib = resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss
        encoder = BgeM3DenseEncoder(
            batch_size=2, torch_threads=2, cache_dir=os.getenv("HF_HOME")
        )
        profile_collection = RetrievalProfile.collection_for(
            CORPUS_VERSION_ID,
            vocabulary.vocabulary_id,
            encoder.model_id,
            encoder.model_version,
            encoder.dimensions,
        )
        collection_name = profile_collection
        preexisting_collection = client.collection_exists(collection_name)
        if preexisting_collection:
            raise RuntimeError(
                "refusing to mutate the existing versioned retrieval collection"
            )
        profile = RetrievalProfile(
            corpus_version_id=CORPUS_VERSION_ID,
            collection_name=collection_name,
            mode=RetrievalMode.HYBRID,
            sparse_vocabulary_id=vocabulary.vocabulary_id,
            dense_model_id=encoder.model_id,
            dense_model_version=encoder.model_version,
            dense_dimensions=encoder.dimensions,
            top_k=5,
            candidate_k=20,
        )
        retriever = QdrantRetriever(client)
        entries = [
            RetrievalEntry(
                chunk,
                {
                    "source_id": "NASA-NTRS-19740010017",
                    "rights_status": "APPROVED",
                    "document_lifecycle": "REVIEWED",
                    "effective_from_epoch_ms": 126230400000,
                    "effective_to_epoch_ms": None,
                    "authority_class": "INFORMATIVE_REFERENCE",
                    "source_origin": "PUBLIC_REFERENCE",
                    "documentary_evidence": True,
                    "operational_evidence": False,
                },
            )
            for chunk in chunks
        ]
        indexing_started = time.perf_counter()
        indexed_count = retriever.index_corpus(
            profile=profile,
            corpus=corpus,
            entries=entries,
            vocabulary=vocabulary,
            encoder=encoder,
        )
        indexing_seconds = time.perf_counter() - indexing_started
        queries = (
            "titanium machining chatter and tool wear",
            "cutting speed and feed rate",
            "tool vibration and surface finish",
        )
        raw_results = [
            retriever.retrieve(
                query=query,
                profile=profile,
                vocabulary=vocabulary,
                encoder=encoder,
            )
            for query in queries
        ]
        citation_resolver = CitationResolver(corpus=corpus, canonical_chunks=chunks)
        citations = [
            citation_resolver.resolve_hit(hit)
            for result in raw_results[:1]
            for hit in result.hits
        ]
        policy_retriever = PolicyBoundRetriever(retriever)
        policy_result = policy_retriever.retrieve(
            query=queries[0],
            profile=profile,
            vocabulary=vocabulary,
            encoder=encoder,
            policy=RetrievalEligibilityPolicy(as_of=datetime.now(UTC)),
        )
        latencies_ms: list[float] = []
        for query in queries:
            started = time.perf_counter()
            retriever.retrieve(
                query=query,
                profile=profile,
                vocabulary=vocabulary,
                encoder=encoder,
            )
            latencies_ms.append((time.perf_counter() - started) * 1000)
        peak_rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {
            "run_timestamp_utc": datetime.now(UTC).isoformat(),
            "runtime_lock_sha256": hashlib.sha256(
                (REPOSITORY_ROOT / "services/ai-intelligence/uv.lock").read_bytes()
            ).hexdigest(),
            "source_sha256": SOURCE_SHA256,
            "corpus_version_id": CORPUS_VERSION_ID,
            "document_version_id": DOCUMENT_VERSION_ID,
            "canonical_chunk_count": len(chunks),
            "indexed_points": indexed_count,
            "qdrant_url": qdrant_url,
            "collection_name": profile.collection_name,
            "retrieval_profile_id": profile.profile_id,
            "embedding_model_id": encoder.model_id,
            "embedding_model_version": encoder.model_version,
            "model_revision": MODEL_REVISION,
            "model_artifact_sha256_hex_parts": MODEL_ARTIFACT_SHA256_HEX_PARTS,
            "model_artifact_checksum_join_rule": "concatenate each file's four 16-hex-character parts in listed order",
            "torch_version": TORCH_VERSION,
            "sentence_transformers_version": "5.2.0",
            "dimensions": encoder.dimensions,
            "normalized_dense_vectors": True,
            "maximum_sequence_length": MAX_SEQUENCE_LENGTH,
            "inference_device": "cpu",
            "python_version": platform.python_version(),
            "host_platform": platform.platform(),
            "container_memory_limit_gib": 8,
            "container_cpu_limit": 2,
            "batch_size": 2,
            "torch_threads": 2,
            "indexing_seconds": indexing_seconds,
            "indexing_chunks_per_second": indexed_count / indexing_seconds,
            "raw_hybrid_query_latency_ms": [
                result.elapsed_ms for result in raw_results
            ],
            "end_to_end_query_latency_ms": latencies_ms,
            "end_to_end_query_latency_p50_ms": sorted(latencies_ms)[
                len(latencies_ms) // 2
            ],
            "citation_count_resolved_against_canonical_chunks": len(citations),
            "policy_eligible_hits_for_reviewed_source": len(policy_result.hits),
            "expected_policy_boundary": "REVIEWED is not ACTIVE; default-current policy returns no eligible hits",
            "process_peak_rss_kib": peak_rss_kib,
            "process_rss_before_model_kib": process_rss_before_model_kib,
            "process_peak_rss_delta_kib": max(
                0, peak_rss_kib - process_rss_before_model_kib
            ),
            "quality_evaluation": "NOT_RUN_NO_AUTHORIZED_DEV_CAL_RELEVANCE_PARTITION",
            "final_partition_accessed": False,
            "acceptance_claim": False,
        }
    finally:
        if (
            collection_name
            and not preexisting_collection
            and client.collection_exists(collection_name)
        ):
            client.delete_collection(collection_name)
        client.close()


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, indent=2))
