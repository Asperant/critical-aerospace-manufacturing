# BENCH-RAG-001 Root Cause Investigation & Weighted RRF Fix (DEV-Only)

- **Work Package:** `WP-RAG-007` (`BENCH-RAG-001`)
- **Base Revision:** `8d43c6a1` (PR #764)
- **Corpus:** `cv_949e6a1b00017157be23d2123e26efac424d56bb1770c32b47c1ae679a2246c3` (`NASA-NTRS-19740010017`, 75 chunks, collection `rag-9ffc81ddb6a8892d45868a48`)
- **Scope:** `DEVELOPMENT` partition only (`dev-retrieval-query-set.v1.json`, 20 queries: 10 EN + 10 TR). Original PR #764 DEV/CAL evidence (`BENCH-RAG-001-DEVCAL-RESULTS-20261227.json`, `BENCH-RAG-001-DEVCAL-REPORT-20261227.md`) is preserved unchanged. `CALIBRATION` was not re-run (awaiting protocol decision); `FINAL_TEST` remains sealed.

---

## 1. Root Cause Analysis

1. **Unweighted 1:1 RRF Demoted Multilingual Dense Precision:**
   - In PR #764, both `RAG-B3` (`candidate_k=20`) and `RAG-PROPOSED` (`candidate_k=40`) used unweighted 1:1 Qdrant RRF (`models.Fusion.RRF`).
   - `SparseVocabulary` is English-corpus TF-IDF/BM25-style lexical matching (`RAG-B1` DEV Recall@5 = `0.4125`, EN = `0.5167`, TR = `0.3083`), whereas `BAAI/bge-m3` dense retrieval (`RAG-B2`) achieved DEV Recall@5 = `0.8167` (EN = `0.8333`, TR = `0.8000`).
   - Giving `SPARSE` equal 1:1 rank weight allowed weak/noisy lexical hits to demote high-precision dense hits out of top-5 (e.g., `q-dev-en-02`, `q-dev-en-04`, `q-dev-tr-02`, `q-dev-tr-04`), and `candidate_k=40` in `RAG-PROPOSED` over the 75-chunk corpus amplified that demotion.
   - In `CALIBRATION` (observed, not tuned against), occasional exact technical tokens/acronyms (e.g., `TiC`, `Type A`) gave isolated Turkish recall gains under unweighted RRF, while aggregate MRR@5 and nDCG@5 still dropped relative to `RAG-B2`.

2. **`NFR-PERF-006` Latency Boundary Gap:**
   - `QdrantRetriever.retrieve()` previously started `time.perf_counter()` **after** `vocabulary.encode(query)` and `encoder.embed([query])`, so `latency_ms` only measured Qdrant network/search time (`~2.4–8.0 ms` p95) rather than end-to-end retrieval latency (excluding LLM generation).

---

## 2. Implemented Changes

1. **Weighted RRF (`services/ai-intelligence/src/ai_intelligence/rag/retrieval.py`):**
   - Added `fusion="WEIGHTED_RRF"` with validated `dense_weight`, `sparse_weight` (`> 0`, summing to `1.0`), and `rrf_k` (`60` default) to `RetrievalProfile`, while keeping default `fusion="RRF"` serialization and `profile_id` hashes backwards-compatible.
   - Implemented deterministic weighted RRF fusion in `QdrantRetriever.retrieve()` via `query_batch_points` over dense and sparse prefetch branches:
     `score(chunk) = dense_weight / (rrf_k + rank_dense) + sparse_weight / (rrf_k + rank_sparse)`.
   - Configured `RAG-PROPOSED` on DEV with `fusion="WEIGHTED_RRF"`, `dense_weight=0.85`, `sparse_weight=0.15`, `candidate_k=40` (`profile_id`: `rp_977ab3423c9dc0986452382164e142042e970256b2b94302184efa7574f2ec07`).

2. **True End-to-End Retrieval Timing (`NFR-PERF-006`):**
   - Moved `started = time.perf_counter()` before `vocabulary.encode(query)` and `encoder.embed([query])` in `QdrantRetriever.retrieve()`.

---

## 3. Measured Results (`DEVELOPMENT`, 20 Queries)

Source evidence: [BENCH-RAG-001-DEV-WEIGHTED-RRF-20261227.json](BENCH-RAG-001-DEV-WEIGHTED-RRF-20261227.json)

| Arm | Config | Recall@5 | MRR@5 | nDCG@5 | EN Rec@5 | TR Rec@5 | E2E p50 (ms) | E2E p95 (ms) | E2E max (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `RAG-B0` | `NO_RETRIEVAL` | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | — | — | — |
| `RAG-B1` | `SPARSE` (`k=20`) | 0.4125 | 0.5042 | 0.3927 | 0.5167 | 0.3083 | 2.26 | 4.04 | 4.08 |
| `RAG-B2` | `DENSE` (`k=20`) | 0.8167 | 0.8725 | 0.7815 | 0.8333 | 0.8000 | 167.74 | 181.47 | 185.50 |
| `RAG-B3` | `HYBRID` (`k=20`, `RRF` 1:1) | 0.7333 | 0.8000 | 0.6770 | 0.7500 | 0.7167 | 168.67 | 187.75 | 197.49 |
| `RAG-PROPOSED` (PR #764 baseline) | `HYBRID` (`k=40`, `RRF` 1:1) | 0.7333 | 0.7750 | 0.6652 | 0.7333 | 0.7333 | *(Qdrant-only)* | *(Qdrant-only)* | *(Qdrant-only)* |
| `RAG-PROPOSED` (fixed) | `HYBRID` (`k=40`, `WEIGHTED_RRF` 0.85/0.15) | **0.8042** | **0.8642** | **0.7640** | **0.8083** | **0.8000** | **169.43** | **194.77** | **195.51** |

### Key Takeaways
- Switching `RAG-PROPOSED` from unweighted 1:1 `RRF` to `WEIGHTED_RRF` (`0.85` dense / `0.15` sparse) recovered **+0.0708 Recall@5**, **+0.0892 MRR@5**, and **+0.0988 nDCG@5** on `DEVELOPMENT`, restoring Turkish Recall@5 to `0.8000` (matching `RAG-B2`) and bringing `RAG-PROPOSED` within `0.0125` Recall@5 / `0.0083` MRR@5 of pure `RAG-B2` while retaining hybrid lexical signal.
- True end-to-end retrieval latency (embedding + sparse encoding + Qdrant query, excluding LLM) is **194.77 ms p95** (`195.51 ms` max) for `RAG-PROPOSED`, well under the **2000 ms** `NFR-PERF-006` threshold.
- **Next Governance Step:** Re-evaluating `CALIBRATION` with `WEIGHTED_RRF` (`0.85/0.15`) requires an explicit protocol update before any `CALIBRATION` run or `ExperimentProtocolFreeze`.
