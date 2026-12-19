# M1 DEV/CAL diagnostic

Date: 2026-12-19  
WP: WP-ML-001  
Dataset: `m1-sim:023711a08860cadf3e834bdb5503172356c2a650b5771294e802b1c7467b9a0a`  
Split: `m1-simulator-seed-split-v1`, SHA-256 `f77e431137ceaf65828aa7acf1e3f2e9879e97a6535d317e43a67e88e400a129`

## Reproducible source

This diagnostic reads the preserved run report `M1-SIM-2026-12-18/run-report.json` (SHA-256 `697fd327de60842e71fe9f01441b3be5e050e6f09f7ab0d5c204a3896f6e19d1`) and the preserved MLflow run record `M1-MLFLOW-2026-12-19/m1-mlflow-run.json` (SHA-256 `eb477a5169a9075ba2c3b700416b6f704f1f8dd696b4770a91e266ec0aa048f9`). The run uses four synthetic Simulator seeds: 7 and 19 for TRAIN, 43 for VALIDATION, and 101 for TEST. Oracle data was excluded; FINAL was not accessed.

## DEV/CAL observations

| Horizon | VALIDATION positives / rows | TRAIN positives / rows | TEST positives / rows |
|---|---:|---:|---:|
| 10 us | 2 / 50 (4%) | 8 / 100 (8%) | 2 / 50 (4%) |
| 30 us | 6 / 50 (12%) | 19 / 100 (19%) | 12 / 50 (24%) |
| 60 us | 10 / 50 (20%) | 34 / 100 (34%) | 23 / 50 (46%) |

The validation partition has only 2 positive short-horizon examples and 6 medium-horizon examples. It is one independently held-out seed, so these counts have weak support for estimating class prevalence or calibration. The long-horizon positive rate rises from 20% in VALIDATION to 46% in the single TEST seed. The data therefore shows substantial seed-level outcome variation; this is a concrete limitation of the current four-seed dataset, not evidence that one feature or threshold caused the difference.

The training code calibrates on VALIDATION and then computes validation diagnostics on that same partition. The existing MLflow summary preserved only the calibration sample counts, not the per-horizon validation metric details. PR #544 adds those computed metrics to future run reports with a `VALIDATION_CALIBRATION_ONLY` scope marker. They must not be treated as independent acceptance or promotion evidence.

## Interpretation boundary

The existing TEST report shows mixed candidate outcomes: medium-horizon Brier is worse than the historical-prior reference (0.2048 vs 0.1968), while short and long Brier are lower. The test set contains 50 rows per horizon and comes from a single seed. These results are retained as reported and were not used for tuning. The short-horizon test set has only 2 positives, which makes ranking and recall comparisons especially unstable. The medium candidate recall is 1/12 at the reported operating point. No threshold, acceptance rule, feature, split assignment, or model was changed as part of this diagnostic.

The present evidence supports these follow-up needs: add more independently generated, governed seeds; inspect calibration only on DEV/CAL with the newly serialized diagnostics; then use a fresh non-FINAL held-out set for a later evaluation. No retraining, promotion, or real-factory performance claim is made here.
