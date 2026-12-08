# Governed documentary corpus ingestion

This package prepares immutable `DocumentVersion` records and semantic chunks
from approved source artifacts. PostgreSQL metadata in `cap-rag-corpus-registry`
is canonical; Qdrant and lexical indexes are downstream projections.

## Ingestion boundary

1. Review a source's use terms and record an attributable `SourceRights`
   decision. Ingestion refuses `PENDING` and `PROHIBITED` sources before reading
   source bytes.
2. Store the untouched source as an `ArtifactReference` with class
   `SOURCE_CANONICAL`, retention `RC-B`, an `AVAILABLE` lifecycle, and a
   non-sensitive classification. Oracle material is never eligible.
3. Read through `ArtifactStoreReader`; the artifact store verifies the exact
   size and SHA-256 before a parser receives the bytes.
4. Use versioned parser and normalizer adapters. `PdfTextParser` extracts PDF
   text in layout mode and preserves page locations. `PageTextNormalizer`
   normalizes line endings and trailing whitespace without flattening pages.
5. Persist the source, append-only rights review, immutable document version,
   chunks, lifecycle events, and exact corpus membership through
   `CorpusRepository` and the restricted PostgreSQL registry.

Document and chunk identities bind to their version/content/provenance. A
corpus snapshot can contain only rights-approved, reviewed versions and records
its exact sorted membership. Lifecycle transitions require an expected current
state, actor, and evidence reference.

Documentary text remains untrusted reference material. It cannot change
manufacturing state, override executable policy, or establish a present
operational fact. Retrieval, access filtering, citation validation, and
experiment `RetrievalProfile` binding are separate RAG work-package slices.
