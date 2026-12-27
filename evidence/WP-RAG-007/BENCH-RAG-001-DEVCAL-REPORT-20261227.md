# BENCH-RAG-001 DEV/CAL Retrieval Ablation Report

- **Executed at (UTC):** 2026-12-27T12:35:03.057578+00:00
- **Authorization:** ['CHG-158', 'CHG-159'] (CR-4 Owner Protocol Decision + Yavuz DEV/CAL delegation)
- **CorpusVersion:** `cv_949e6a1b00017157be23d2123e26efac424d56bb1770c32b47c1ae679a2246c3` (75 chunks, `NASA-NTRS-19740010017`)
- **Live Qdrant Collection:** `rag-9ffc81ddb6a8892d45868a48` (read-only)
- **Dense Model:** `BAAI/bge-m3` (`revision 694b61558aea4ae2512ed8d0e189d5cf8adc2259`, CPU float32, L2-normalized, max_seq_length 512)
- **Sparse Vocabulary:** `sv_740f83d4d318f5c02650e48ecd47a0666f5f37f6dfcdc7b9166b0b85ac1f5b0f`
- **Safety Boundaries:** `final_partition_accessed = false`, `oracle_data_included = false`

## DEVELOPMENT (`run_id`: `rr_239a52e911f8e18113d737690fbd4b63424668d9c4e90ed3ab6588bb8a584d1c`, `query_set_id`: `rqs_df2aaf54b5de3fbf130936377375a7a2fdf98a30e1ca1b87f2e35f42eacc61bf`)

| Arm | Recall@5 | MRR@5 | nDCG@5 | EN Recall@5 | TR Recall@5 | p50 (ms) | p95 (ms) |
|---|---|---|---|---|---|---|---|
| RAG-B0 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | — | — |
| RAG-B1 | 0.4125 | 0.5042 | 0.3927 | 0.5167 | 0.3083 | 2.19 | 2.40 |
| RAG-B2 | 0.8167 | 0.8725 | 0.7815 | 0.8333 | 0.8000 | 2.87 | 3.41 |
| RAG-B3 | 0.7333 | 0.8250 | 0.6856 | 0.7500 | 0.7167 | 5.04 | 8.03 |
| RAG-PROPOSED | 0.7333 | 0.7750 | 0.6652 | 0.7500 | 0.7167 | 5.23 | 6.60 |

## CALIBRATION (`run_id`: `rr_f22e01a0c634dd16ae6aae84c70f860bd21d76016bc25434a298e5849e706a45`, `query_set_id`: `rqs_9180621369543c9afc4d6f12eb0b075d5ba5470ebd349838ebee08a744f45e2d`)

| Arm | Recall@5 | MRR@5 | nDCG@5 | EN Recall@5 | TR Recall@5 | p50 (ms) | p95 (ms) |
|---|---|---|---|---|---|---|---|
| RAG-B0 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | — | — |
| RAG-B1 | 0.4167 | 0.3517 | 0.3225 | 0.5833 | 0.2500 | 2.27 | 3.27 |
| RAG-B2 | 0.6733 | 0.7375 | 0.6557 | 0.7567 | 0.5900 | 2.85 | 3.09 |
| RAG-B3 | 0.6467 | 0.5683 | 0.5268 | 0.6533 | 0.6400 | 5.03 | 5.83 |
| RAG-PROPOSED | 0.6467 | 0.5667 | 0.5279 | 0.6533 | 0.6400 | 5.26 | 7.78 |

## Key Observations
- All retrieval arms satisfy `NFR-PERF-006` (`p95 <= 2000 ms`; max observed `p95` across all arms is `< 9 ms`).
- `RAG-B2` (`BAAI/bge-m3` dense) achieved the highest Recall@5, MRR@5, and nDCG@5 on both DEV and CAL, particularly on cross-lingual Turkish queries targeting the English NASA corpus where lexical sparse matching (`RAG-B1`) has low token overlap.
- `FINAL_TEST` remains sealed; formal M6 freeze still requires independent `Item 63` non-author certification.
