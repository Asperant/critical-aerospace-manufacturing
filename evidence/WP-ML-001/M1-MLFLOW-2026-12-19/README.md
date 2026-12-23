# M1 post-merge MLflow training artifact

Captured from successful exact-main CI run [50416008935](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/50416008935) on code revision `d2daab79634797127c0982ded2f0f798a82cbab2` (the merged WP-ML-005 revision). The MLflow run is `e040cc1ed460444199afe507e7b644c7` in experiment `2`.

The preserved artifact is `m1-mlflow-run.json` (SHA-256 `eb477a5169a9075ba2c3b700416b6f704f1f8dd696b4770a91e266ec0aa048f9`). It binds DatasetVersion `m1-sim:023711a08860cadf3e834bdb5503172356c2a650b5771294e802b1c7467b9a0a`, SplitManifest `m1-simulator-seed-split-v1` (`f77e431137ceaf65828aa7acf1e3f2e9879e97a6535d317e43a67e88e400a129`), model artifact/package digests, and four Simulator source runs across 565 events. Partitions are TRAIN/VALIDATION/TEST = 100/50/50; calibration used VALIDATION.

All sources are synthetic Simulator histories. The report explicitly says `SYNTHETIC_SIMULATOR_ONLY`; Oracle data is excluded and `final_partition_accessed` is false. Evaluation records comparisons for the three short/medium/long horizons. The medium-horizon Brier score is worse for the candidate than the reference (0.2048 vs 0.1968), while the other recorded outcomes are mixed. No promotion decision was made. This is reproducible pipeline/lineage evidence, not factory-performance evidence or benchmark acceptance.

## Reproduction checks

The exact local AI predictive suites ran against the checked-in code:

```text
PYTHONPATH=services/ai-intelligence/src:packages/contracts/src:packages/rag-corpus-registry/src \
  uv run --project ci --locked python -m pytest -q -c services/ai-intelligence/pyproject.toml \
  services/ai-intelligence/tests/test_m1_history.py \
  services/ai-intelligence/tests/test_m1_predictive.py \
  services/ai-intelligence/tests/test_m2_predictive.py \
  services/ai-intelligence/tests/test_m3_predictive.py
```

Result: **37 passed**. This is unit/fixture verification of the M1/M2/M3 builders, leakage and partition guards, training, calibration, and evaluation interfaces. It does not execute M2 or M3 on producer history; both await eligible authenticated exports.
