"""Canonical, citation-bearing references for retrieved documentary chunks."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    KnowledgeChunkRecord,
)

from ai_intelligence.rag.retrieval import RetrievalError, SearchHit


@dataclass(frozen=True, slots=True)
class DocumentaryCitation:
    """A citation to one canonical chunk span in an immutable corpus snapshot."""

    citation_id: str
    evidence_type: str
    corpus_version_id: str
    document_version_id: str
    chunk_id: str
    section_path: tuple[str, ...]
    source_location: str
    content_sha256: str

    def __post_init__(self) -> None:
        if self.evidence_type != "DOCUMENTARY":
            raise RetrievalError("documentary citation has an invalid evidence type")
        if not all(
            value.strip()
            for value in (
                self.citation_id,
                self.corpus_version_id,
                self.document_version_id,
                self.chunk_id,
                self.source_location,
            )
        ):
            raise RetrievalError("citation identity and span fields are required")
        if not self.section_path:
            raise RetrievalError("citation section_path must not be empty")
        if len(self.content_sha256) != 64 or any(
            char not in "0123456789abcdef" for char in self.content_sha256
        ):
            raise RetrievalError("citation content hash must be a lowercase SHA-256")


class CitationResolver:
    """Resolve retrieval payloads against canonical registry records.

    ``canonical_chunks`` must come from the PostgreSQL corpus registry. The
    Qdrant payload is treated as an untrusted projection and is accepted only
    when its exact identifiers and span still match that canonical record.
    """

    def __init__(
        self,
        *,
        corpus: CorpusVersionRecord,
        canonical_chunks: Sequence[KnowledgeChunkRecord],
    ) -> None:
        self._corpus = corpus
        if not canonical_chunks:
            raise RetrievalError("citation resolver needs canonical chunk records")
        members = set(corpus.document_version_ids)
        by_id: dict[str, KnowledgeChunkRecord] = {}
        for chunk in canonical_chunks:
            if chunk.document_version_id not in members:
                raise RetrievalError("canonical chunk is outside CorpusVersion")
            if chunk.chunk_id in by_id:
                raise RetrievalError("canonical chunk ids must be unique")
            by_id[chunk.chunk_id] = chunk
        self._chunks: Mapping[str, KnowledgeChunkRecord] = by_id

    def resolve_hit(self, hit: SearchHit) -> DocumentaryCitation:
        payload = hit.payload
        chunk_id = payload.get("chunk_id")
        document_version_id = payload.get("document_version_id")
        if not isinstance(chunk_id, str) or not isinstance(document_version_id, str):
            raise RetrievalError("retrieval result lacks canonical chunk identity")
        if payload.get("corpus_version_id") != self._corpus.corpus_version_id:
            raise RetrievalError("retrieval result is outside the exact CorpusVersion")
        if document_version_id not in self._corpus.document_version_ids:
            raise RetrievalError("document version is not a CorpusVersion member")
        chunk = self._chunks.get(chunk_id)
        if chunk is None:
            raise RetrievalError("retrieved chunk does not exist in canonical registry")
        if chunk.source_location is None or not chunk.source_location.strip():
            raise RetrievalError("canonical chunk lacks a citable source location")
        self._validate_payload(payload, chunk)
        return self._citation(chunk)

    def resolve_reference(self, citation: DocumentaryCitation) -> DocumentaryCitation:
        """Revalidate an RCA reference before accepting or rendering it."""
        if citation.corpus_version_id != self._corpus.corpus_version_id:
            raise RetrievalError("citation is bound to a different CorpusVersion")
        chunk = self._chunks.get(citation.chunk_id)
        if chunk is None:
            raise RetrievalError("citation references an unknown canonical chunk")
        expected = self._citation(chunk)
        if citation != expected:
            raise RetrievalError("citation span or identity differs from registry")
        return expected

    @staticmethod
    def _validate_payload(
        payload: Mapping[str, object], chunk: KnowledgeChunkRecord
    ) -> None:
        expected: dict[str, object] = {
            "document_version_id": chunk.document_version_id,
            "chunk_id": chunk.chunk_id,
            "content": chunk.content,
            "content_sha256": chunk.content_sha256,
            "section_path": list(chunk.section_path),
            "ordinal": chunk.ordinal,
            "source_location": chunk.source_location,
            "chunk_policy_version": chunk.chunk_policy_version,
        }
        if any(payload.get(key) != value for key, value in expected.items()):
            raise RetrievalError("retrieval payload conflicts with canonical chunk")
        digest = hashlib.sha256(chunk.content.encode("utf-8")).hexdigest()
        if digest != chunk.content_sha256:
            raise RetrievalError("canonical chunk content hash is inconsistent")

    def _citation(self, chunk: KnowledgeChunkRecord) -> DocumentaryCitation:
        source_location = chunk.source_location
        if source_location is None or not source_location.strip():
            raise RetrievalError("canonical chunk lacks a citable source location")
        identity = json.dumps(
            [
                self._corpus.corpus_version_id,
                chunk.document_version_id,
                chunk.chunk_id,
                list(chunk.section_path),
                source_location,
                chunk.content_sha256,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return DocumentaryCitation(
            citation_id=f"dc_{hashlib.sha256(identity).hexdigest()}",
            evidence_type="DOCUMENTARY",
            corpus_version_id=self._corpus.corpus_version_id,
            document_version_id=chunk.document_version_id,
            chunk_id=chunk.chunk_id,
            section_path=chunk.section_path,
            source_location=source_location,
            content_sha256=chunk.content_sha256,
        )
