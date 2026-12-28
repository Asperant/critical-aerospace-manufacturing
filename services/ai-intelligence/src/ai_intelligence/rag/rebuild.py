"""Rebuild a Qdrant retrieval projection from immutable corpus registry data."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Any

from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
)

from ai_intelligence.rag.access import PolicyBoundRetriever
from ai_intelligence.rag.retrieval import (
    DenseEncoder,
    QdrantRetriever,
    RetrievalProfile,
    SparseVocabulary,
)


class RebuildError(ValueError):
    """A canonical source snapshot cannot safely produce the requested index."""


@dataclass(frozen=True, slots=True)
class RebuildReport:
    run_id: str
    source_revision: str
    corpus_version_id: str
    corpus_sha256: str
    profile_id: str
    chunk_count: int
    indexed_count: int
    elapsed_ms: float

    def manifest(self) -> dict[str, Any]:
        """Return a text-free rebuild record safe for evidence retention."""
        return {
            "schema": "rag-index-rebuild/v1",
            "run_id": self.run_id,
            "source_revision": self.source_revision,
            "corpus_version_id": self.corpus_version_id,
            "corpus_sha256": self.corpus_sha256,
            "profile_id": self.profile_id,
            "chunk_count": self.chunk_count,
            "indexed_count": self.indexed_count,
            "elapsed_ms": self.elapsed_ms,
        }


def rebuild_corpus_index(
    *,
    qdrant: QdrantRetriever,
    corpus: CorpusVersionRecord,
    chunks: tuple[KnowledgeChunkRecord, ...],
    document_versions: dict[str, DocumentVersionRecord],
    vocabulary: SparseVocabulary,
    profile: RetrievalProfile,
    encoder: DenseEncoder,
    source_revision: str,
) -> RebuildReport:
    """Reconstruct one exact, rights-reviewed Qdrant projection.

    Callers supply source records loaded from the canonical registry and retained
    artifacts. Existing Qdrant points are never read as rebuild input.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", source_revision):
        raise RebuildError("source_revision must be a full Git commit SHA")
    if profile.corpus_version_id != corpus.corpus_version_id:
        raise RebuildError("retrieval profile uses a different CorpusVersion")
    if vocabulary.corpus_version_id != corpus.corpus_version_id:
        raise RebuildError("sparse vocabulary uses a different CorpusVersion")
    expected_members = set(corpus.document_version_ids)
    found_members = {chunk.document_version_id for chunk in chunks}
    if found_members != expected_members:
        raise RebuildError("rebuild chunks do not cover exact CorpusVersion membership")
    if len({chunk.chunk_id for chunk in chunks}) != len(chunks):
        raise RebuildError("rebuild input contains duplicate chunk identities")
    try:
        entries = PolicyBoundRetriever.bind_entries(
            corpus=corpus,
            chunks=chunks,
            versions=document_versions,
        )
    except ValueError as exc:
        raise RebuildError(str(exc)) from exc

    started = time.perf_counter()
    indexed_count = qdrant.index_corpus(
        profile=profile,
        corpus=corpus,
        entries=entries,
        vocabulary=vocabulary,
        encoder=encoder,
    )
    actual_count = qdrant.count_corpus(profile)
    elapsed_ms = (time.perf_counter() - started) * 1000
    if indexed_count != len(chunks) or actual_count != len(chunks):
        raise RebuildError(
            f"rebuild count mismatch: expected {len(chunks)}, wrote {indexed_count}, found {actual_count}"
        )

    corpus_sha = hashlib.sha256(
        json.dumps(
            {
                "corpus_version_id": corpus.corpus_version_id,
                "corpus_content_sha256": corpus.content_sha256,
                "chunk_ids": sorted(chunk.chunk_id for chunk in chunks),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    identity = json.dumps(
        [source_revision, corpus_sha, profile.profile_id], separators=(",", ":")
    ).encode("utf-8")
    return RebuildReport(
        run_id=f"rir_{hashlib.sha256(identity).hexdigest()}",
        source_revision=source_revision,
        corpus_version_id=corpus.corpus_version_id,
        corpus_sha256=corpus_sha,
        profile_id=profile.profile_id,
        chunk_count=len(chunks),
        indexed_count=indexed_count,
        elapsed_ms=round(elapsed_ms, 3),
    )
