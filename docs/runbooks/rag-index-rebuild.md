# RAG index rebuild and recovery

The Qdrant knowledge index is a rebuildable RC-C projection. PostgreSQL corpus registry records and retained source artifacts remain the source of truth. The rebuild runner accepts an exact `CorpusVersion`, its complete `KnowledgeChunk` set, the corresponding rights-reviewed `DocumentVersion` records, a corpus-bound lexical vocabulary, a pinned `RetrievalProfile`, and the profile's `DenseEncoder`. It validates membership and rights before writing, upserts deterministic Qdrant point IDs, then checks the exact-corpus point count.

## RecoveryDependencyGraph entry

```mermaid
flowchart LR
  PG[(PostgreSQL: CorpusVersion, DocumentVersion, rights and chunk metadata)]
  OBJ[(Retained source artifacts)]
  CFG[(Versioned parser, normalizer, chunk, vocabulary and embedding profile)]
  JOB[Deterministic RAG index rebuild]
  Q[(Qdrant RC-C retrieval projection)]
  PG --> JOB
  OBJ -->|reparse only when retained chunk artifacts are unavailable| JOB
  CFG --> JOB
  JOB -->|exact CorpusVersion collection; verified point count| Q
  Q -.->|forbidden as canonical rebuild input| JOB
```

Recovery dependencies:

| Projection | Canonical recovery inputs | Rebuild operation | Verification |
|---|---|---|---|
| Qdrant collection for one retrieval profile | PostgreSQL `CorpusVersion`/rights metadata, exact retained chunk set and immutable source artifacts, versioned retrieval profile | `ai_intelligence.rag.rebuild.rebuild_corpus_index` | Every chunk is inside the exact corpus, every member has an approved reviewed record, and indexed plus exact-corpus point counts equal the source chunk count |

Never restore a Qdrant snapshot as the authoritative corpus. Never use another Qdrant collection as rebuild input. The rebuild is idempotent for an unchanged corpus, profile and Git revision. A changed corpus, chunk policy, vocabulary or embedding identity requires a new immutable profile/collection identity.

## Operator procedure

1. Confirm PostgreSQL registry and retained source artifacts are readable and their checksums match the canonical records.
2. Resolve the immutable `CorpusVersion`, complete chunks and reviewed `DocumentVersion` records from those canonical sources.
3. Load the exact versioned parser/chunk/vocabulary/embedding profile and the matching encoder artifact. Record the source Git SHA; never choose a different model or chunk policy during recovery.
4. Run the rebuild against the intended Qdrant endpoint using a scoped credential. Retain the text-free `RebuildReport.manifest()` and the runner logs as the drill record.
5. Verify corpus membership, rights/effectivity filtering, exact point count, and a query smoke test. Keep the old collection available until checks pass, then route the application to the verified profile according to the runtime deployment procedure.
6. Record elapsed time, corpus/profile IDs, counts, failures, and operator actions. Escalate when the final-corpus rebuild exceeds 60 minutes or cannot complete without manual record reconstruction.

## Evidence status

The CI fixture drill verifies deterministic IDs, exact-corpus count checks, idempotent upsert behavior, and rejection of incomplete corpus membership. It is not a final-corpus performance measurement. The canonical final corpus and runtime integration credential are not currently available in this worktree, so the ≤60 minute NFR-REC-009 measurement and shared-host recovery drill remain unexecuted. `DEP-013` remains a HARD INTEGRATION-stage dependency owned by Yavuz; this WP's START check is independent of that later runtime acceptance gate.
