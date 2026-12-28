"""Execute BENCH-RAG-001 (RAG-B0..B3 + RAG-PROPOSED) on DEV and CAL partitions.

Reads the active NASA-NTRS-19740010017 corpus metadata from PostgreSQL and
queries the live Qdrant collection strictly read-only. Never touches FINAL_TEST.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from ai_intelligence.rag.access import (
    PolicyBoundRetriever,
    RetrievalEligibilityPolicy,
)
from ai_intelligence.rag.bge_m3 import (
    EMBEDDING_VERSION,
    MODEL_DIMENSIONS,
    MODEL_ID,
    BgeM3DenseEncoder,
)
from ai_intelligence.rag.evaluation import (
    AblationArm,
    AblationArmId,
    ArmAvailability,
    RetrievalAblationPlan,
    RetrievalBinding,
    RetrievalQuery,
    RetrievalQuerySet,
    run_retrieval_ablation,
)
from ai_intelligence.rag.retrieval import (
    QdrantRetriever,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
)
from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    KnowledgeChunkRecord,
)
from qdrant_client import QdrantClient

CORPUS_VERSION_ID = (
    "cv_949e6a1b00017157be23d2123e26efac424d56bb1770c32b47c1ae679a2246c3"
)
DOCUMENT_VERSION_ID = (
    "dv_33f85534369f44eb396dd118564f427a43e9df73b2d19a9c41ee7cb8e8aab254"
)
EXPECTED_COLLECTION = "rag-9ffc81ddb6a8892d45868a48"
TOP_K = 5


def _load_active_chunks(
    dsn: str,
) -> tuple[CorpusVersionRecord, tuple[KnowledgeChunkRecord, ...]]:
    with (
        psycopg.connect(dsn, options="-c default_transaction_read_only=on") as conn,
        conn.cursor() as cur,
    ):
        cur.execute(
            """
                SELECT content_sha256, created_at
                FROM rag.corpus_version
                WHERE corpus_version_id = %s
                """,
            (CORPUS_VERSION_ID,),
        )
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("active CorpusVersion not found in PostgreSQL")
        corpus_sha256, created_at = row
        cur.execute(
            """
                SELECT chunk_id, section_path, ordinal, content, content_sha256,
                       source_location, chunk_policy_version
                FROM rag.knowledge_chunk
                WHERE document_version_id = %s
                ORDER BY ordinal
                """,
            (DOCUMENT_VERSION_ID,),
        )
        rows = cur.fetchall()
    chunks = tuple(
        KnowledgeChunkRecord(
            chunk_id=r[0],
            document_version_id=DOCUMENT_VERSION_ID,
            section_path=tuple(r[1]),
            ordinal=int(r[2]),
            identity_occurrence=0,
            content=r[3],
            content_sha256=r[4],
            source_location=r[5],
            chunk_policy_version=r[6],
        )
        for r in rows
    )
    corpus = CorpusVersionRecord(
        corpus_version_id=CORPUS_VERSION_ID,
        document_version_ids=(DOCUMENT_VERSION_ID,),
        content_sha256=corpus_sha256,
        created_at=created_at,
    )
    return corpus, chunks


def _build_query_sets(raw_path: Path) -> tuple[RetrievalQuerySet, RetrievalQuerySet]:
    payload = json.loads(raw_path.read_text(encoding="utf-8"))
    dev_queries: list[RetrievalQuery] = []
    cal_queries: list[RetrievalQuery] = []
    for item in payload["queries"]:
        rq = RetrievalQuery(
            query_id=item["query_id"],
            text=item["text"],
            relevant_chunk_ids=tuple(sorted(item["proposed_relevant_chunk_ids"])),
            language=item["language"],
        )
        if item["partition"] == "DEVELOPMENT":
            dev_queries.append(rq)
        elif item["partition"] == "CALIBRATION":
            cal_queries.append(rq)
        else:
            raise RuntimeError(f"forbidden partition: {item['partition']}")
    dev_qs = RetrievalQuerySet(
        corpus_version_id=CORPUS_VERSION_ID,
        queries=tuple(sorted(dev_queries, key=lambda q: q.query_id)),
    )
    cal_qs = RetrievalQuerySet(
        corpus_version_id=CORPUS_VERSION_ID,
        queries=tuple(sorted(cal_queries, key=lambda q: q.query_id)),
    )
    return dev_qs, cal_qs


def _summarize_partition(report: dict[str, Any]) -> dict[str, Any]:
    arms_out: dict[str, Any] = {}
    for arm_id, arm in report["arms"].items():
        arms_out[arm_id] = {
            "status": arm["status"],
            "profile_id": arm.get("profile_id"),
            "query_count": arm.get("query_count"),
            "recall_at_k": arm.get("recall_at_k"),
            "mrr_at_k": arm.get("mrr_at_k"),
            "ndcg_at_k": arm.get("ndcg_at_k"),
            "by_language": arm.get("by_language"),
            "latency_ms": arm.get("latency_ms"),
        }
    return {
        "run_id": report["run_id"],
        "query_set_id": report["query_set_id"],
        "query_set_sha256": report["query_set_sha256"],
        "top_k": report["top_k"],
        "profile_ids": report["profile_ids"],
        "arms": arms_out,
    }


def main() -> None:
    ev_dir = Path(__file__).resolve().parent
    repo_root = ev_dir.parents[1]
    source_rev = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo_root, text=True
    ).strip()

    corpus, chunks = _load_active_chunks(os.environ["CAP_RAG_RUNTIME_DSN"])
    vocabulary = SparseVocabulary.from_chunks(corpus.corpus_version_id, chunks)
    collection = RetrievalProfile.collection_for(
        corpus.corpus_version_id,
        vocabulary.vocabulary_id,
        MODEL_ID,
        EMBEDDING_VERSION,
        MODEL_DIMENSIONS,
    )
    if collection != EXPECTED_COLLECTION:
        raise RuntimeError(
            f"collection mismatch: {collection} != {EXPECTED_COLLECTION}"
        )

    encoder = BgeM3DenseEncoder(batch_size=2, torch_threads=2)
    client = QdrantClient(
        url=os.environ["CAP_QDRANT_URL"],
        api_key=os.environ["CAP_QDRANT_READ_API_KEY"],
        timeout=30,
    )
    now = datetime.now(UTC)
    retriever = PolicyBoundRetriever(QdrantRetriever(client))
    eligibility = RetrievalEligibilityPolicy(now)

    def _profile(mode: RetrievalMode, candidate_k: int) -> RetrievalProfile:
        return RetrievalProfile(
            corpus_version_id=corpus.corpus_version_id,
            collection_name=collection,
            mode=mode,
            sparse_vocabulary_id=vocabulary.vocabulary_id,
            dense_model_id=encoder.model_id,
            dense_model_version=encoder.model_version,
            dense_dimensions=encoder.dimensions,
            top_k=TOP_K,
            candidate_k=candidate_k,
        )

    bindings = {
        AblationArmId.SPARSE: RetrievalBinding(
            _profile(RetrievalMode.SPARSE, 20), vocabulary, None
        ),
        AblationArmId.DENSE: RetrievalBinding(
            _profile(RetrievalMode.DENSE, 20), vocabulary, encoder
        ),
        AblationArmId.HYBRID: RetrievalBinding(
            _profile(RetrievalMode.HYBRID, 20), vocabulary, encoder
        ),
        AblationArmId.PROPOSED: RetrievalBinding(
            _profile(RetrievalMode.HYBRID, 40), vocabulary, encoder
        ),
    }
    plan = RetrievalAblationPlan(
        corpus_version_id=corpus.corpus_version_id,
        top_k=TOP_K,
        arms=(
            AblationArm(AblationArmId.NO_RETRIEVAL, None, ArmAvailability.AVAILABLE),
            AblationArm(
                AblationArmId.SPARSE, RetrievalMode.SPARSE, ArmAvailability.AVAILABLE
            ),
            AblationArm(
                AblationArmId.DENSE, RetrievalMode.DENSE, ArmAvailability.AVAILABLE
            ),
            AblationArm(
                AblationArmId.HYBRID, RetrievalMode.HYBRID, ArmAvailability.AVAILABLE
            ),
            AblationArm(
                AblationArmId.PROPOSED, RetrievalMode.HYBRID, ArmAvailability.AVAILABLE
            ),
        ),
    )

    dev_qs, cal_qs = _build_query_sets(ev_dir / "candidate-dev-cal-query-set-40.json")
    for fname, qs in (
        ("dev-retrieval-query-set.v1.json", dev_qs),
        ("cal-retrieval-query-set.v1.json", cal_qs),
    ):
        data = qs.canonical_data()
        data["query_set_id"] = qs.query_set_id
        data["sha256"] = qs.sha256
        data["authorization"] = ["CHG-158", "CHG-159"]
        (ev_dir / fname).write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    try:
        dev_det = run_retrieval_ablation(
            plan=plan,
            query_set=dev_qs,
            bindings=bindings,
            retriever=retriever,
            eligibility=eligibility,
            source_revision=source_rev,
            include_latency=False,
        )
        dev_lat = run_retrieval_ablation(
            plan=plan,
            query_set=dev_qs,
            bindings=bindings,
            retriever=retriever,
            eligibility=eligibility,
            source_revision=source_rev,
            include_latency=True,
        )
        cal_det = run_retrieval_ablation(
            plan=plan,
            query_set=cal_qs,
            bindings=bindings,
            retriever=retriever,
            eligibility=eligibility,
            source_revision=source_rev,
            include_latency=False,
        )
        cal_lat = run_retrieval_ablation(
            plan=plan,
            query_set=cal_qs,
            bindings=bindings,
            retriever=retriever,
            eligibility=eligibility,
            source_revision=source_rev,
            include_latency=True,
        )
    finally:
        client.close()

    # Preserve deterministic run_id from include_latency=False while attaching latency_ms
    dev_summary = _summarize_partition(dev_lat)
    dev_summary["run_id"] = dev_det["run_id"]
    cal_summary = _summarize_partition(cal_lat)
    cal_summary["run_id"] = cal_det["run_id"]

    output = {
        "schema": "bench-rag-001-devcal-results/v1",
        "work_package": "WP-RAG-007",
        "benchmark": "BENCH-RAG-001",
        "executed_at_utc": now.isoformat(),
        "source_revision": source_rev,
        "authorization": ["CHG-158", "CHG-159"],
        "corpus_version_id": corpus.corpus_version_id,
        "document_version_id": DOCUMENT_VERSION_ID,
        "collection_name": collection,
        "sparse_vocabulary_id": vocabulary.vocabulary_id,
        "dense_model_id": encoder.model_id,
        "dense_model_version": encoder.model_version,
        "final_partition_accessed": False,
        "oracle_data_included": False,
        "partitions": {
            "DEVELOPMENT": dev_summary,
            "CALIBRATION": cal_summary,
        },
    }
    out_path = ev_dir / "BENCH-RAG-001-DEVCAL-RESULTS-20261227.json"
    out_path.write_text(
        json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
