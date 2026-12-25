"""Governed documentary corpus primitives for the AI intelligence service."""

from ai_intelligence.rag.access import (
    DocumentEligibility,
    PolicyBoundRetriever,
    RetrievalEligibilityPolicy,
    UntrustedDocument,
    assemble_untrusted_document_data,
)
from ai_intelligence.rag.application_caller import (
    BoundRcaDocumentaryContextSource,
    RcaDocumentaryContextSource,
    RcaProviderCaller,
)
from ai_intelligence.rag.citation_validation import (
    ResolvedDocumentaryEvidenceSet,
    validate_documentary_evidence_set,
)
from ai_intelligence.rag.evidence import (
    DocumentaryEvidence,
    EvidenceClass,
    OperationalEvidence,
    OperationalSourceType,
    evidence_payload,
)
from ai_intelligence.rag.models import (
    AuthorityClass,
    CorpusVersion,
    Document,
    DocumentLifecycle,
    DocumentVersion,
    KnowledgeChunk,
    KnowledgeSource,
    RightsReviewStatus,
    SourceFamily,
    SourceOrigin,
    SourceRights,
)
from ai_intelligence.rag.prompt_context import (
    RcaProviderContext,
    retrieve_rca_provider_context,
)
from ai_intelligence.rag.provenance import CitationResolver, DocumentaryCitation
from ai_intelligence.rag.retrieval import (
    DenseEncoder,
    QdrantRetriever,
    RetrievalEntry,
    RetrievalError,
    RetrievalMode,
    RetrievalProfile,
    RetrievalResult,
    SearchHit,
    SparseVocabulary,
    summarize_latencies_ms,
)

__all__ = [
    "AuthorityClass",
    "BoundRcaDocumentaryContextSource",
    "CitationResolver",
    "CorpusVersion",
    "Document",
    "DocumentEligibility",
    "DocumentLifecycle",
    "DocumentVersion",
    "DocumentaryCitation",
    "DocumentaryEvidence",
    "DenseEncoder",
    "EvidenceClass",
    "KnowledgeChunk",
    "KnowledgeSource",
    "OperationalEvidence",
    "OperationalSourceType",
    "PolicyBoundRetriever",
    "QdrantRetriever",
    "RetrievalEntry",
    "RetrievalError",
    "RetrievalEligibilityPolicy",
    "RetrievalMode",
    "RetrievalProfile",
    "RetrievalResult",
    "ResolvedDocumentaryEvidenceSet",
    "RightsReviewStatus",
    "RcaProviderContext",
    "RcaDocumentaryContextSource",
    "RcaProviderCaller",
    "SearchHit",
    "SparseVocabulary",
    "SourceFamily",
    "SourceOrigin",
    "SourceRights",
    "UntrustedDocument",
    "assemble_untrusted_document_data",
    "evidence_payload",
    "retrieve_rca_provider_context",
    "summarize_latencies_ms",
    "validate_documentary_evidence_set",
]
