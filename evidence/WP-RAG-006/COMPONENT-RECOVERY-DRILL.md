# WP-RAG-006 component recovery drill

- Source revision under test: current `wp/WP-RAG-006-index-rebuild` branch head.
- Canonical source inputs: exact `CorpusVersionRecord`, approved `DocumentVersionRecord`, full `KnowledgeChunkRecord` membership, corpus-bound `SparseVocabulary`, explicit `RetrievalProfile`, and injected `DenseEncoder`.
- Qdrant boundary: `QdrantRetriever`; fixture test uses isolated in-memory Qdrant. The CI integration lane separately exercises the real shared-platform Qdrant retrieval path under WP-RAG-007.

## Executed component checks

- Rebuild tests: 2 passed. Repeated rebuilds produced the same run ID and corpus digest, wrote one point, and verified exact-corpus point count. The manifest contains neither source text nor artifact references.
- Negative path: incomplete CorpusVersion membership was rejected before collection creation.
- Existing RAG retrieval regression tests: 6 passed.
- Test strategy: PASS, 243 test files / 98 suites, zero violations.
- Ruff: PASS.
- AI service Pyright: PASS, zero errors/warnings/informationals.

## Acceptance limit

The fixture drill is not a final-corpus recovery measurement. The canonical final corpus and shared Qdrant runtime credential are unavailable for this worktree's real recovery run; the saved host key currently differs from the running container key. No final-corpus elapsed time is claimed. NFR-REC-009 requires a ≤60-minute rebuild without manual record reconstruction. DEP-013 remains a HARD INTEGRATION-stage dependency owned by Yavuz, requiring healthy shared-host runtime and CI integration smoke; its later gate is not being bypassed.
