"""PostgreSQL metadata registry for governed documentary RAG corpora."""

from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    DocumentLifecycle,
    DocumentRecord,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    KnowledgeSourceRecord,
    RightsReviewRecord,
)
from cap_rag_corpus_registry.registry import (
    DuplicateRecordError,
    Registry,
    RegistryError,
    StaleLifecycleError,
    migrate,
)

__all__ = [
    "CorpusVersionRecord",
    "DocumentLifecycle",
    "DocumentRecord",
    "DocumentVersionRecord",
    "DuplicateRecordError",
    "KnowledgeChunkRecord",
    "KnowledgeSourceRecord",
    "Registry",
    "RegistryError",
    "RightsReviewRecord",
    "StaleLifecycleError",
    "migrate",
]
