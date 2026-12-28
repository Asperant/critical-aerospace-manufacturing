# M1 exact-main MLflow diagnostic run

This is the first post-#544 exact-main M1 run artifact, captured from successful CI run [50507433092](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/50507433092) on main revision `e856f708cb332c7b5ebc7e374c9bcb7f7f230ce3`. The associated exact-main projectctl and release runs also succeeded: [50507433260](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/50507433260) and [50507433080](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/50507433080).

- MLflow experiment/run: `2` / `dd67626386b344ccad1064f622e79ea1`
- Dataset: `m1-sim:023711a08860cadf3e834bdb5503172356c2a650b5771294e802b1c7467b9a0a`
- Split: `m1-simulator-seed-split-v1`, SHA-256 `f77e431137ceaf65828aa7acf1e3f2e9879e97a6535d317e43a67e88e400a129`
- Preserved run artifact SHA-256: `121ee72c01eae210a2b054e2283fddb0ad34e991bb136ea2654d5f9b132712e4`
- Source partitions: TRAIN/VALIDATION/TEST = 100/50/50; each horizon has 50 validation calibration examples.

The newly serialized `calibration_evaluations` are explicitly `VALIDATION_CALIBRATION_ONLY`. They are calibration diagnostics on the calibration partition, not independent acceptance metrics. Validation has 2, 6, and 10 positives for the short, medium, and long horizons respectively. The TEST metrics remain mixed: medium-horizon candidate Brier score is worse than the reference (0.2048 vs 0.1968), while short and long Brier scores are lower. No promotion decision was made.

All source histories are synthetic Simulator data. `oracle_data_included` is false, `final_partition_accessed` is false, and `performance_claim` is `SYNTHETIC_SIMULATOR_ONLY`. This artifact records reproducibility and diagnostic output; it does not claim factory performance, acceptance-threshold satisfaction, model promotion, or WP DONE.

The earlier M1 artifacts remain preserved in `M1-MLFLOW-2026-12-18/` and `M1-MLFLOW-2026-12-19/`.
