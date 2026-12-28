# Protocol Change Record (CHG-160): Update `RAG-PROPOSED` to `WEIGHTED_RRF` (`0.95 / 0.05`, `candidate_k=20`)

- **WP:** `WP-RAG-007` (`BENCH-RAG-001`)
- **Status:** `APPROVED_AND_EXECUTED_DEVCAL` (Approved by Asrın in Campaign-16; `FINAL_TEST` remains SEALED)
- **Prior Baseline Preserved:** `BENCH-RAG-001-DEVCAL-RESULTS-20261227.json` (PR #764)
- **New Measured Evidence:** [BENCH-RAG-001-DEVCAL-WEIGHTED-RRF-20261228.json](BENCH-RAG-001-DEVCAL-WEIGHTED-RRF-20261228.json)

## Approved Protocol Configuration
- `mode`: `HYBRID`
- `fusion`: `WEIGHTED_RRF`
- `dense_weight`: `0.95`
- `sparse_weight`: `0.05`
- `rrf_k`: `60`
- `candidate_k`: `20`
- `top_k`: `5`
- `profile_id`: `rp_f7c4758681b8066fdad9878d447479baf20f6ed2b65caa890e12aaccd56f47de`

## Measured DEV & CAL Results (`NFR-PERF-006 <= 2000 ms`)

### `DEVELOPMENT` (20 Queries: 10 EN + 10 TR)
| Arm | Recall@5 | MRR@5 | nDCG@5 | EN Rec@5 | TR Rec@5 | E2E p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `RAG-B0` | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | — |
| `RAG-B1` (`SPARSE`) | 0.4125 | 0.5042 | 0.3927 | 0.5167 | 0.3083 | 4.10 |
| `RAG-B2` (`DENSE`) | 0.8167 | 0.8725 | 0.7815 | 0.8333 | 0.8000 | 187.80 |
| `RAG-B3` (`HYBRID` 1:1 `RRF`) | 0.7333 | 0.8250 | 0.6856 | 0.7500 | 0.7167 | 205.77 |
| `RAG-PROPOSED` (`WEIGHTED_RRF` 0.95/0.05, `k=20`) | **0.8292** | **0.8725** | **0.7832** | **0.8583** | **0.8000** | **195.77** |

### `CALIBRATION` (20 Queries: 10 EN + 10 TR)
| Arm | Recall@5 | MRR@5 | nDCG@5 | EN Rec@5 | TR Rec@5 | E2E p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `RAG-B0` | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | — |
| `RAG-B1` (`SPARSE`) | 0.4167 | 0.3517 | 0.3225 | 0.5833 | 0.2500 | 2.54 |
| `RAG-B2` (`DENSE`) | 0.6733 | 0.7375 | 0.6557 | 0.7567 | 0.5900 | 200.60 |
| `RAG-B3` (`HYBRID` 1:1 `RRF`) | 0.6467 | 0.5892 | 0.5441 | 0.6533 | 0.6400 | 185.14 |
| `RAG-PROPOSED` (`WEIGHTED_RRF` 0.95/0.05, `k=20`) | **0.6383** | **0.7042** | **0.6260** | **0.6867** | **0.5900** | **178.33** |

- Compared to PR #764 unweighted `RAG-PROPOSED` on CAL (`MRR@5=0.5950`, `nDCG@5=0.5442`), `WEIGHTED_RRF` `0.95/0.05` improved CAL MRR@5 by `+0.1092` and nDCG@5 by `+0.0818`, while `RAG-B2` (`DENSE`) retains a slight lead on CAL Recall@5 (`0.6733` vs `0.6383`).
- `FINAL_TEST` remains sealed (`final_test_accessed=false`).
