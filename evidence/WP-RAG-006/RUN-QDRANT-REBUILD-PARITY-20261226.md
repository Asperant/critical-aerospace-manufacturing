# WP-RAG-006 Isolated Qdrant Drop, Rebuild, and Parity Verification

- **Executed at**: 2026-12-26T00:50:36Z
- **Work Package**: `WP-RAG-006`
- **Target**: `services/ai-intelligence/tests/test_rag_rebuild.py::test_live_qdrant_drop_rebuild_and_parity`
- **Environment**: Isolated ephemeral `qdrant/qdrant:v1.19.2` container (`127.0.0.1:26398`, torn down after run).
- **Result**: `PASS` (3 passed in `test_rag_rebuild.py`, 10.66s).
- **Verified**:
  - Initial `rebuild_corpus_index` populated the Qdrant collection and returned exact `count_corpus == 1` and expected `chunk_id` hit.
  - `delete_collection` simulated complete Qdrant projection loss.
  - Re-running `rebuild_corpus_index` from canonical `CorpusVersionRecord` / `DocumentVersionRecord` / `KnowledgeChunkRecord` restored identical `run_id`, `corpus_sha256`, `indexed_count == 1`, `count_corpus == 1`, and identical ranked `chunk_id` hit.
- **Boundary / Limitation**: Isolated ephemeral Qdrant container verification using fixture corpus records; does not establish live shared-platform Qdrant acceptance or final-corpus rebuild timing (`NFR-REC-009`).
