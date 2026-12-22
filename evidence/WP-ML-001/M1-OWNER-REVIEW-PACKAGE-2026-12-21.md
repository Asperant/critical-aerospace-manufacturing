# WP-ML-001 M1 owner review package

**Package status:** prepared for accountable-owner review; no certification or model-promotion decision is asserted.

**Scope:** M1 synthetic Simulator equipment-risk work only. This package does not certify the full WP-ML-001 scope, FR-ML-007/008 acceptance, M2/M3, or a production model.

## Exact dataset and lineage

| Item | Recorded identity |
|---|---|
| DatasetVersion | `m1-sim:023711a08860cadf3e834bdb5503172356c2a650b5771294e802b1c7467b9a0a` |
| SplitManifest | `m1-simulator-seed-split-v1`, SHA-256 `f77e431137ceaf65828aa7acf1e3f2e9879e97a6535d317e43a67e88e400a129` |
| FeatureSetVersion | `M1-SIM-OBSERVED-FEATURES-1` |
| LabelDefinitionVersion | `M1-SIM-FAILURE-LABEL-1` |
| Partition counts | TRAIN 100, VALIDATION 50, TEST 50; validation calibration records 50 per horizon |
| Source histories | Simulator seeds 7/19/43/101; 565 synthetic events total; each record has a source event-history digest |
| Oracle and FINAL | `oracle_data_included=false`; `final_partition_accessed=false` in every preserved run |
| Claim boundary | `SYNTHETIC_SIMULATOR_ONLY`; no factory-performance claim and no promotion decision |

## Preserved MLflow runs and artifact bindings

All three records use MLflow experiment `2`. Their JSON digests and model lineage are recorded here so reviewers can distinguish the historical runs; none replaces another.

| Run date / source | MLflow run ID | Record SHA-256 | Model artifact SHA-256 | Model package SHA-256 |
|---|---|---|---|---|
| 2026-12-18 | `6ddcf5ae121040e6a47e2bd77826fb58` | `c6698e81800dc39e4e018dcae4fdda910230ae2d557d3dde4dced03b6fe05c54` | `804904cef8f160cdcaa66a188f64ed5697503090765e6079d1ae0e2057874363` | `9f4f83744852231038d9d1a29924c7d3f5384140c41231394da4806213f5ac3b` |
| 2026-12-19 | `e040cc1ed460444199afe507e7b644c7` | `eb477a5169a9075ba2c3b700416b6f704f1f8dd696b4770a91e266ec0aa048f9` | `804904cef8f160cdcaa66a188f64ed5697503090765e6079d1ae0e2057874363` | `c7e76edcec1e4ec91de8c81d0e3df5dd2167f95f8da05236665d936bc3733aa6` |
| 2026-12-19 exact-main diagnostic at `e856f708cb332c7b5ebc7e374c9bcb7f7f230ce3` | `dd67626386b344ccad1064f622e79ea1` | `121ee72c01eae210a2b054e2283fddb0ad34e991bb136ea2654d5f9b132712e4` | `804904cef8f160cdcaa66a188f64ed5697503090765e6079d1ae0e2057874363` | `37ff3a24b34843091281f3a18906a730cdb98e96af95f333c5ee29f9c9b5547c` |

The detailed run records are under `evidence/WP-ML-001/M1-MLFLOW-*`. Their four source rows are marked `SYNTHETIC`, each includes its history digest, and no Oracle input is included. The recorded model artifact/package hashes are lineage claims from the run records; the model binaries are not duplicated in this repository.

## Requirement and verification bindings

| Scope | Bound evidence | Current interpretation |
|---|---|---|
| FR-ML-007 | DatasetVersion and SplitManifest identities in all three run records; history and feature/label versions above; `INSP-DATA-PROVENANCE` and M1 evaluation code/tests | M1 lineage is reproducible and explicitly synthetic. Requirement-level evidence remains `EVIDENCE_PENDING` because the canonical requirement also covers M2 and M3. |
| FR-ML-008 | SplitManifest identity; `final_partition_accessed=false`; frozen partition use; M1 leakage tests | M1 reports no FINAL access. Requirement-level evidence remains `EVIDENCE_PENDING` pending the complete M2/M3 evidence and the canonical multi-model acceptance scope. |
| M1 implementation CI | PR #550 post-merge `ci` run `50515009077`, `projectctl-full-regression` run `50515009169`, and `release` run `50515009101`, all recorded successful on merge revision `bf6387ea8f82add3801b62a389c68b4fed6c262a` | Exact merged-code checks passed; they do not turn the M1 diagnostic into a production benchmark or complete M2/M3. |
| M1 focused verification on current main | `test_m1_history.py`, `test_m1_predictive.py`, `test_m1_model_package_serving.py` | 25 passed on current main `8799119d7f3c2c19a50387c1139977d55c85e4a4`. |
| Supported WP gate | `projectctl check-done WP-ML-001` on current main | V1 `PASS` for the existing WP-scoped post-merge record; shadow V2 reports `UNKNOWN` with `V2_STRICTER_THAN_V1`. This is not a lifecycle transition. The RTM still marks FR-ML-007/008 `EVIDENCE_PENDING`. |

The earlier simulator run report and DEV/CAL diagnostic remain preserved. Their TEST results are mixed: the medium-horizon candidate Brier score is worse than its baseline (`0.2048` vs `0.1968`), while short- and long-horizon Brier scores are lower. There are 50 TEST rows per horizon from one held-out seed, so these results do not establish broad generalization. Validation calibration metrics are `VALIDATION_CALIBRATION_ONLY`. No retraining, tuning, acceptance-threshold claim, or promotion is requested.

## Owner decision and remaining acceptance

`docs/08_Definition_of_Ready_and_Done.md` §7.2 and the canonical CHG-081 closure rule state that there is no blanket owner certification; human judgment is required only when the WP's own acceptance explicitly requires it. No M1-specific owner certification gate is identified here, so no signature is fabricated or requested. This document is the review package, not a signed certification.

The WP remains open for the independently required M2/M3 producer-backed dataset and evaluation evidence. M2 must use a corrected authenticated export and matched nominal-work profile; M3 must use authenticated Vision observations and independently verified labels. No training, FINAL access, model promotion, or lifecycle transition is performed by this package.
