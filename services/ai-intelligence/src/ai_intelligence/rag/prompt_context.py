"""Assemble retrieved documentary evidence as untrusted RCA provider input.

The caller applies the mandatory current-rights retriever, resolves every Qdrant
hit against the canonical CorpusVersion registry, and returns evidence data in a
separate JSON field. Retrieved text never becomes a system instruction or a tool
definition.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from ai_intelligence.rag.access import (
    PolicyBoundRetriever,
    RetrievalEligibilityPolicy,
    UntrustedDocument,
    assemble_untrusted_document_data,
)
from ai_intelligence.rag.provenance import CitationResolver, DocumentaryCitation
from ai_intelligence.rag.retrieval import (
    DenseEncoder,
    RetrievalProfile,
    SparseVocabulary,
)


@dataclass(frozen=True, slots=True)
class RcaProviderContext:
    """One exact retrieval result in explicit instruction/data channels."""

    corpus_version_id: str
    retrieval_profile_id: str
    citations: tuple[DocumentaryCitation, ...]
    untrusted_document_data: str

    def __post_init__(self) -> None:
        if not self.corpus_version_id.strip() or not self.retrieval_profile_id.strip():
            raise ValueError("RCA retrieval binding is required")
        if any(
            item.corpus_version_id != self.corpus_version_id for item in self.citations
        ):
            raise ValueError("RCA citation belongs to a different CorpusVersion")
        try:
            document_data = json.loads(self.untrusted_document_data)
        except (TypeError, ValueError):
            raise ValueError("untrusted document data must be canonical JSON") from None
        if (
            not isinstance(document_data, dict)
            or document_data.get("schema") != "untrusted-document-data/v1"
            or document_data.get("instruction_authority") != "NONE"
        ):
            raise ValueError("untrusted document data contract is invalid")
        rows = document_data.get("documents")
        if not isinstance(rows, list) or len(rows) != len(self.citations):
            raise ValueError("RCA citations and untrusted documents differ")
        for citation, row in zip(self.citations, rows, strict=True):
            if not isinstance(row, dict) or (
                row.get("citation_id") != citation.citation_id
                or row.get("content_sha256") != citation.content_sha256
            ):
                raise ValueError("RCA citation does not bind untrusted document data")

    def provider_input(self) -> dict[str, Any]:
        """Return data fields for an existing provider request, without prompt text."""
        return {
            "schema": "ai.rca-provider-context.v1",
            "corpus_version_id": self.corpus_version_id,
            "retrieval_profile_id": self.retrieval_profile_id,
            "citations": [asdict(citation) for citation in self.citations],
            "untrusted_document_data": json.loads(self.untrusted_document_data),
        }


def retrieve_rca_provider_context(
    *,
    retriever: PolicyBoundRetriever,
    profile: RetrievalProfile,
    vocabulary: SparseVocabulary,
    encoder: DenseEncoder | None,
    as_of: datetime,
    query: str,
    citation_resolver: CitationResolver,
) -> RcaProviderContext:
    """Retrieve only currently eligible documents and bind hits to canonical spans."""
    result = retriever.retrieve(
        query=query,
        profile=profile,
        vocabulary=vocabulary,
        encoder=encoder,
        policy=RetrievalEligibilityPolicy(as_of=as_of),
    )
    if (
        result.corpus_version_id != profile.corpus_version_id
        or result.profile_id != profile.profile_id
    ):
        raise ValueError("retrieval returned a mismatched corpus or profile")
    citation_resolver.require_retrieval_profile(result.profile_id)

    citations: list[DocumentaryCitation] = []
    documents: list[UntrustedDocument] = []
    for hit in result.hits:
        citation = citation_resolver.resolve_hit(hit)
        if citation.corpus_version_id != result.corpus_version_id:
            raise ValueError("retrieval hit resolved outside the requested corpus")
        content = hit.payload.get("content")
        if not isinstance(content, str):
            raise ValueError("canonical retrieved content is missing")
        citations.append(citation)
        documents.append(
            UntrustedDocument(
                citation_id=citation.citation_id,
                content_sha256=citation.content_sha256,
                content=content,
            )
        )
    return RcaProviderContext(
        corpus_version_id=result.corpus_version_id,
        retrieval_profile_id=result.profile_id,
        citations=tuple(citations),
        untrusted_document_data=assemble_untrusted_document_data(documents),
    )


__all__ = ["RcaProviderContext", "retrieve_rca_provider_context"]
