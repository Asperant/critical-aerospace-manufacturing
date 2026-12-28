# Protocol Change Proposal (CHG-160 Draft): Update `RAG-PROPOSED` to `WEIGHTED_RRF` (`0.95 / 0.05`, `candidate_k=20`)

- **WP:** `WP-RAG-007` (`BENCH-RAG-001`)
- **Status:** `PROPOSED_FOR_OWNER_APPROVAL` (CALIBRATION NOT YET RE-RUN; `FINAL_TEST` SEALED)
- **Prior Baseline Preserved:** `BENCH-RAG-001-DEVCAL-RESULTS-20261227.json` (PR #764)

## Proposed Change
Update `RAG-PROPOSED` in `BENCH-RAG-001` from unweighted 1:1 `RRF` (`candidate_k=40`) to:
- `mode`: `HYBRID`
- `fusion`: `WEIGHTED_RRF`
- `dense_weight`: `0.95`
- `sparse_weight`: `0.05`
- `rrf_k`: `60`
- `candidate_k`: `20`
- `top_k`: `5`

## DEV-Only Evidence (`BENCH-RAG-001-DEV-SWEEP-20261227.json`)
- `RAG-B2` (`DENSE`, `k=20`): Recall@5 `0.8167`, MRR@5 `0.8725`, nDCG@5 `0.7815`, EN `0.8333`, TR `0.8000`, p95 `184.5 ms`.
- `RAG-PROPOSED` (`WEIGHTED_RRF` `0.95/0.05`, `k=20`): Recall@5 **`0.8292`**, MRR@5 **`0.8725`**, nDCG@5 **`0.7832`**, EN **`0.8583`**, TR **`0.8000`**, p95 **`184.5 ms`** (`<= 2000 ms` `NFR-PERF-006`).

## Required Decision Before Next Execution
Approve `CHG-160` to authorize re-running `CALIBRATION` (`cal-retrieval-query-set.v1.json`) with `WEIGHTED_RRF` (`0.95/0.05`, `candidate_k=20`) prior to `ExperimentProtocolFreeze`.
