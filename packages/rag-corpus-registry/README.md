# cap-rag-corpus-registry — WP-RAG-001

This package stores canonical RAG metadata in PostgreSQL: KnowledgeSource,
append-only rights reviews, logical Documents, immutable DocumentVersions,
semantic KnowledgeChunks and exact CorpusVersion membership. Raw bytes remain
ArtifactReference objects; parsed/chunked forms are derived; Qdrant and lexical
indices remain rebuildable projections.

The AI service imports this package's typed registry API. Psycopg, schema
migrations and the restricted persistence boundary stay inside `packages/`,
consistent with the service database-driver boundary.

## Schema and identity

`migrations/0001_corpus_registry.sql` creates a checksummed migration ledger and
schema `rag`. A distinct, non-administrative migration role owns that schema; the
runtime role cannot create or drop schema objects. The migration uses an
advisory lock and verifies the migration checksum and runtime-role binding on
replay.

The runtime has SELECT/INSERT and the narrow rights-review pointer update on the
source records. Rights decisions, lifecycle events and corpus membership are
append-only. DocumentVersion content/provenance and chunk identity are guarded
by database triggers. Lifecycle moves go through a SECURITY DEFINER function
with expected-state comparison and an actor/evidence event in the same
transaction. Corpus construction is an atomic function that admits only the
exact sorted set of currently rights-approved, reviewed versions.

IDs are content/provenance-bound SHA-256 identities, not display labels.
DocumentVersion identity remains `document_id + version`; chunk identity binds
document version, semantic section path, content digest and duplicate
occurrence; CorpusVersion identity binds the exact sorted DocumentVersion set.

## Integration verification

The REAL PostgreSQL tests require both an explicit admin DSN and an explicit
disposable-database opt-in:

```sh
CAP_RAG_PG_DSN=... CAP_RAG_CORPUS_TEST_DISPOSABLE=1 \
  uv run --project ci --locked python -m pytest \
  -c packages/rag-corpus-registry/pyproject.toml \
  packages/rag-corpus-registry/tests -m integration -q
```

The test fixture creates a random database and two restricted roles, applies the
migration, and drops only those resources. Missing PostgreSQL or missing opt-in
fails instead of being reported as a skip.

No production or research source set is bundled. Tests use explicit
TEST-ONLY-FIXTURE rights metadata and synthetic text. A real corpus still needs
reviewed eligible sources and real integration evidence.
