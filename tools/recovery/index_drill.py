#!/usr/bin/env python3
"""Retrieval index rebuild drill (WP-DR-003: RES-IDXREBUILD-001, NFR-REC-009).

Qdrant retrieval indexes are RC-C: they are rebuilt from the canonical RAG
corpus registry, never restored as truth (DR-INV-08). The drill:

1. loads the CorpusVersion, its DocumentVersions and KnowledgeChunks from the
   registry; every record re-validates its own identity hash on load;
2. derives the sparse vocabulary and retrieval profile exactly as the AI
   runtime does (vocabulary from the chunks, profile from vocabulary + pinned
   encoder identity), and checks the profile id the runtime is configured with;
3. runs ``rebuild_corpus_index`` into a target Qdrant that does not hold the
   collection (a fresh instance, or ``--replace`` to delete it first: the loss
   being drilled); existing points are never read as rebuild input;
4. fingerprints the rebuilt collection (point ids and payloads) and, when a
   reference Qdrant is given, compares it with the live index read-only;
5. writes a ``cap.rebuild-drill/v1`` record with the measured duration.

NFR-REC-009 (<= 60 min) is only judged for a run declared on the final corpus
with ``--final-corpus``; any other run reports ``NOT_FINAL_CORPUS`` and never
claims the target. Exit 0 on PASS, 1 on FAIL, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ai_intelligence.rag.rebuild import RebuildError, rebuild_corpus_index
from ai_intelligence.rag.retrieval import (
    DenseEncoder,
    QdrantRetriever,
    RetrievalError,
    RetrievalMode,
    RetrievalProfile,
    SparseVocabulary,
)
from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    DocumentLifecycle,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    RecordError,
)
from qdrant_client import QdrantClient, models

SCHEMA = "cap.rebuild-drill/v1"
TARGET_S = 3600.0
DOCUMENT_VERSION_FIELDS = tuple(
    name for name in DocumentVersionRecord.__dataclass_fields__ if name != "lifecycle"
)


class Unreadable(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Snapshot:
    corpus: CorpusVersionRecord
    chunks: tuple[KnowledgeChunkRecord, ...]
    versions: dict[str, DocumentVersionRecord]


class RegistryReader(Protocol):
    """The read surface of ``cap_rag_corpus_registry.registry.Registry`` used here."""

    def corpus_members(self, corpus_version_id: str) -> tuple[str, ...] | None: ...
    def corpus_row(self, corpus_version_id: str) -> dict[str, Any] | None: ...
    def get_document_version(
        self, document_version_id: str
    ) -> dict[str, Any] | None: ...
    def list_chunks(self, document_version_id: str) -> list[dict[str, Any]]: ...


class PostgresRegistry:
    def __init__(self, dsn: str) -> None:
        from cap_rag_corpus_registry.registry import Registry

        self._registry = Registry.connect(dsn)

    def corpus_members(self, corpus_version_id: str) -> tuple[str, ...] | None:
        return self._registry.corpus_members(corpus_version_id)

    def corpus_row(self, corpus_version_id: str) -> dict[str, Any] | None:
        return self._registry.conn.execute(
            "SELECT content_sha256, created_at FROM rag.corpus_version "
            "WHERE corpus_version_id = %s",
            (corpus_version_id,),
        ).fetchone()

    def get_document_version(self, document_version_id: str) -> dict[str, Any] | None:
        return self._registry.get_document_version(document_version_id)

    def list_chunks(self, document_version_id: str) -> list[dict[str, Any]]:
        return self._registry.list_chunks(document_version_id)

    def close(self) -> None:
        self._registry.close()


def load_snapshot(registry: RegistryReader, corpus_version_id: str) -> Snapshot:
    """Load one CorpusVersion; RecordError means the registry content is inconsistent."""
    members = registry.corpus_members(corpus_version_id)
    row = registry.corpus_row(corpus_version_id)
    if not members or row is None:
        raise Unreadable(f"CorpusVersion {corpus_version_id} is not in the registry")
    corpus = CorpusVersionRecord(
        corpus_version_id=corpus_version_id,
        document_version_ids=tuple(members),
        content_sha256=row["content_sha256"],
        created_at=row["created_at"],
    )
    versions: dict[str, DocumentVersionRecord] = {}
    chunks: list[KnowledgeChunkRecord] = []
    for member in corpus.document_version_ids:
        version_row = registry.get_document_version(member)
        if version_row is None:
            raise RecordError(f"CorpusVersion member {member} has no DocumentVersion")
        version = DocumentVersionRecord(
            **{name: version_row[name] for name in DOCUMENT_VERSION_FIELDS},
            lifecycle=DocumentLifecycle(version_row["lifecycle"]),
        )
        if version.document_version_id != member:
            raise RecordError(f"DocumentVersion {member} does not match its identity")
        versions[member] = version
        for chunk_row in registry.list_chunks(member):
            chunks.append(
                KnowledgeChunkRecord(
                    chunk_id=chunk_row["chunk_id"],
                    document_version_id=chunk_row["document_version_id"],
                    section_path=tuple(chunk_row["section_path"]),
                    ordinal=chunk_row["ordinal"],
                    identity_occurrence=chunk_row["identity_occurrence"],
                    content=chunk_row["content"],
                    content_sha256=chunk_row["content_sha256"],
                    source_location=chunk_row["source_location"],
                    chunk_policy_version=chunk_row["chunk_policy_version"],
                )
            )
    return Snapshot(corpus, tuple(chunks), versions)


def derive_profile(
    snapshot: Snapshot,
    encoder: DenseEncoder,
    options: Mapping[str, Any] | None = None,
) -> tuple[SparseVocabulary, RetrievalProfile]:
    """Mirror the AI runtime: nothing beyond canonical data and the pinned encoder.

    ``options`` are the runtime's retrieval settings (mode, fusion, weights,
    rrf_k, top_k, candidate_k). They change the profile id, never the
    collection or its points.
    """
    settings: dict[str, Any] = {"mode": RetrievalMode.HYBRID, **(options or {})}
    corpus_id = snapshot.corpus.corpus_version_id
    vocabulary = SparseVocabulary.from_chunks(corpus_id, snapshot.chunks)
    profile = RetrievalProfile(
        corpus_version_id=corpus_id,
        collection_name=RetrievalProfile.collection_for(
            corpus_id,
            vocabulary.vocabulary_id,
            encoder.model_id,
            encoder.model_version,
            encoder.dimensions,
        ),
        sparse_vocabulary_id=vocabulary.vocabulary_id,
        dense_model_id=encoder.model_id,
        dense_model_version=encoder.model_version,
        dense_dimensions=encoder.dimensions,
        **settings,
    )
    return vocabulary, profile


def runtime_profile_options(environ: Mapping[str, str]) -> dict[str, Any]:
    """The AI runtime's own parser of CAP_RAG_RETRIEVAL_MODE, CAP_RAG_FUSION, ..."""
    from ai_intelligence.application import (  # pyright: ignore[reportPrivateUsage]
        _rag_profile_options_from_env,
    )

    return _rag_profile_options_from_env(environ, RetrievalMode)


def fingerprint(client: QdrantClient, profile: RetrievalProfile) -> dict[str, Any]:
    """Point ids and payloads of the profile's corpus; vectors are not compared."""
    if not client.collection_exists(profile.collection_name):
        return {"points": 0, "sha256": None, "chunk_ids": []}
    flt = models.Filter(
        must=[
            models.FieldCondition(
                key="corpus_version_id",
                match=models.MatchValue(value=profile.corpus_version_id),
            )
        ]
    )
    rows: list[tuple[str, str]] = []
    offset: Any = None
    while True:
        records, offset = client.scroll(
            collection_name=profile.collection_name,
            scroll_filter=flt,
            limit=256,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        for record in records:
            payload = json.dumps(
                record.payload or {}, sort_keys=True, ensure_ascii=False, default=str
            )
            rows.append((str(record.id), payload))
        if offset is None:
            break
    rows.sort()
    digest = hashlib.sha256(
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    chunk_ids = sorted(str(json.loads(p).get("chunk_id")) for _, p in rows)
    return {"points": len(rows), "sha256": digest, "chunk_ids": chunk_ids}


def _check(name: str, ok: bool, **facts: Any) -> dict[str, Any]:
    return {"check": name, **facts, "result": "PASS" if ok else "FAIL"}


def drill(
    *,
    registry: RegistryReader,
    corpus_version_id: str,
    encoder: DenseEncoder,
    target: QdrantClient,
    reference: QdrantClient | None,
    replace: bool,
    expected_profile_id: str | None,
    final_corpus: str | None,
    source_revision: str,
    environment_id: str,
    release_id: str,
    profile_options: Mapping[str, Any] | None = None,
    clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC).replace(
        microsecond=0
    ),
    perf: Callable[[], float] = time.perf_counter,
) -> dict[str, Any]:
    started = clock()
    t0 = perf()
    checks: list[dict[str, Any]] = []
    scope: dict[str, Any] = {"corpus_version_id": corpus_version_id}
    rebuild_manifest: dict[str, Any] | None = None
    rebuilt: dict[str, Any] | None = None
    reference_fp: dict[str, Any] | None = None
    elapsed: float | None = None
    try:
        snapshot = load_snapshot(registry, corpus_version_id)
        vocabulary, profile = derive_profile(snapshot, encoder, profile_options)
    except (RecordError, RetrievalError) as exc:
        checks.append(
            _check(
                "registry snapshot is consistent and derives a retrieval profile",
                False,
                error=str(exc),
            )
        )
    else:
        scope |= {
            "collection_name": profile.collection_name,
            "profile_id": profile.profile_id,
            "sparse_vocabulary_id": vocabulary.vocabulary_id,
            "dense_model_id": encoder.model_id,
            "dense_model_version": encoder.model_version,
            "retrieval_mode": profile.mode.value,
            "fusion": profile.fusion,
            "document_versions": len(snapshot.versions),
        }
        if expected_profile_id is not None:
            checks.append(
                _check(
                    "derived profile equals the runtime-configured profile",
                    profile.profile_id == expected_profile_id,
                    expected_profile_id=expected_profile_id,
                    derived_profile_id=profile.profile_id,
                )
            )
        if reference is not None:
            reference_fp = fingerprint(reference, profile)
        if target.collection_exists(profile.collection_name):
            if not replace:
                raise Unreadable(
                    f"target Qdrant already holds {profile.collection_name}: "
                    "use a fresh instance or --replace"
                )
            target.delete_collection(profile.collection_name)
        try:
            report = rebuild_corpus_index(
                qdrant=QdrantRetriever(target),
                corpus=snapshot.corpus,
                chunks=snapshot.chunks,
                document_versions=snapshot.versions,
                vocabulary=vocabulary,
                profile=profile,
                encoder=encoder,
                source_revision=source_revision,
            )
        except (RebuildError, RetrievalError) as exc:
            checks.append(
                _check("rebuild from the registry snapshot", False, error=str(exc))
            )
        else:
            elapsed = round(perf() - t0, 3)
            rebuild_manifest = report.manifest()
            rebuilt = fingerprint(target, profile)
            canonical = sorted(chunk.chunk_id for chunk in snapshot.chunks)
            checks.append(
                _check(
                    "rebuilt index holds exactly the canonical chunks",
                    rebuilt["chunk_ids"] == canonical,
                    chunks=len(canonical),
                    points=rebuilt["points"],
                )
            )
            if reference_fp is not None:
                checks.append(
                    _check(
                        "rebuilt index equals the reference index",
                        reference_fp["sha256"] == rebuilt["sha256"],
                        reference_points=reference_fp["points"],
                        rebuilt_points=rebuilt["points"],
                    )
                )
            if final_corpus:
                checks.append(
                    _check(
                        "NFR-REC-009 rebuild within 60 minutes for the final corpus",
                        elapsed <= TARGET_S,
                        elapsed_s=elapsed,
                    )
                )
    ended = clock()
    result = "PASS" if checks and all(c["result"] == "PASS" for c in checks) else "FAIL"

    def strip(fp: dict[str, Any] | None) -> dict[str, Any] | None:
        return None if fp is None else {k: fp[k] for k in ("points", "sha256")}

    return {
        "schema": SCHEMA,
        "drill_id": f"RBD-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}",
        "drill_type": "RES-IDXREBUILD-001",
        "store": "volume:qdrant-data",
        "rebuild_source": "postgres:cap (rag corpus registry)",
        "scope": scope,
        "source_revision": source_revision,
        "environment_id": environment_id,
        "target_release": release_id,
        "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ended_at": ended.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rebuild_elapsed_s": elapsed,
        "rebuild": rebuild_manifest,
        "fingerprints": {"rebuilt": strip(rebuilt), "reference": strip(reference_fp)},
        "scale": {
            "final_corpus": final_corpus,
            "chunks": None
            if rebuild_manifest is None
            else rebuild_manifest["chunk_count"],
            "measurement_status": "MEASURED" if final_corpus else "NOT_FINAL_CORPUS",
            "target_s": TARGET_S,
        },
        "checks": checks,
        "validation_result": result,
    }


def _bge_m3() -> DenseEncoder:
    from ai_intelligence.rag.bge_m3 import BgeM3DenseEncoder

    return BgeM3DenseEncoder(
        cache_dir=os.environ.get("HF_HUB_CACHE") or os.environ.get("HF_HOME")
    )


def _git_head() -> str:
    done = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise Unreadable("cannot resolve the source revision: pass --source-revision")
    return done.stdout.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Retrieval index rebuild drill (WP-DR-003)"
    )
    parser.add_argument("--corpus-version-id", required=True)
    parser.add_argument(
        "--target-qdrant-url",
        required=True,
        help="Qdrant to rebuild into (CAP_QDRANT_API_KEY)",
    )
    parser.add_argument(
        "--reference-qdrant-url",
        help="live Qdrant to compare against, read-only (CAP_QDRANT_READ_API_KEY)",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="delete the target collection first (the loss being drilled)",
    )
    parser.add_argument(
        "--expected-profile-id", help="CAP_RAG_RETRIEVAL_PROFILE_ID of the runtime"
    )
    parser.add_argument(
        "--final-corpus", help="final corpus identity (judges NFR-REC-009)"
    )
    parser.add_argument("--source-revision")
    parser.add_argument("--environment-id", default="integration")
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    dsn = os.environ.get("CAP_RAG_RUNTIME_DSN")
    if not dsn:
        parser.error("CAP_RAG_RUNTIME_DSN must name the RAG corpus registry")
    registry: PostgresRegistry | None = None
    try:
        source_revision = args.source_revision or _git_head()
        registry = PostgresRegistry(dsn)
        target = QdrantClient(
            url=args.target_qdrant_url,
            api_key=os.environ.get("CAP_QDRANT_API_KEY"),
            timeout=60,
        )
        reference = (
            QdrantClient(
                url=args.reference_qdrant_url,
                api_key=os.environ.get("CAP_QDRANT_READ_API_KEY"),
                timeout=60,
            )
            if args.reference_qdrant_url
            else None
        )
        record = drill(
            registry=registry,
            corpus_version_id=args.corpus_version_id,
            encoder=_bge_m3(),
            target=target,
            reference=reference,
            replace=args.replace,
            expected_profile_id=args.expected_profile_id,
            profile_options=runtime_profile_options(os.environ),
            final_corpus=args.final_corpus,
            source_revision=source_revision,
            environment_id=args.environment_id,
            release_id=args.release_id,
        )
    except Unreadable as exc:
        print(f"index drill UNREADABLE: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # registry/Qdrant connectivity or encoder loading
        print(f"index drill UNREADABLE: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    finally:
        if registry is not None:
            registry.close()
    text = json.dumps(record, indent=2, sort_keys=True)
    if args.out:
        args.out.write_text(text + "\n", "utf-8")
    print(text)
    return 0 if record["validation_result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
