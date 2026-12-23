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
operational fact. `CitationResolver` can bind a retrieval hit to the exact
CorpusVersion, its complete canonical DocumentVersion set, chunk spans and
explicit RetrievalProfile identities. The standalone
`validate_documentary_evidence_set` tooling validates records against the
existing `ai.evidence.v1` contract and returns typed, digest-bound evidence for
retrieval and evaluation. WP-RAG-003 binds the resolved values into the optional documentary evidence
collection of RootCauseAssessment v1 under approved CHG-135, with an independent
content digest. Operational evidence remains unchanged.
Retrieval relevance remains separate from truth confidence.

This tooling does not approve sources or create a production CorpusVersion.
Rights and relevance acceptance for candidate documents remains external and
is required before the ingestion boundary can read candidate bytes.
