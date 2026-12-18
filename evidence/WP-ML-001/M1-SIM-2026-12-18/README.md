# M1 simulated-history training run

This is a repeatable development run over the actual Simulator v2 exporter output
produced on 2026-12-18, not a checked-in fixture. The source export is
`/tmp/cap-sim007-v2-m1-20261218`; the generated dataset and model artifacts remain
outside Git at `/tmp/cap-m1-20261218-6c3e4a6-run2`.

- Source: `synthetic-rework@1.0.0`, SeedSet `operational-development@1.0.0`, seeds
  7, 19, 43 and 101; 565 events, SHA-256
  `4d3193c173c43c6896e0cda82b03a5c7ba3347109afccfeee4ca4edb34737471`.
- Source export contract: `simulator.operational-history-export.v2`; explicit
  per-run IDs, world, scenario revision, seed and simulation tick/unit verified;
  Core references remain `UNBOUND`.
- Dataset: 200 Simulator-scoped equipment prediction opportunities; seed-group
  split 100 TRAIN / 50 VALIDATION / 50 TEST. FINAL was not assigned or opened.
- Pipeline: observed-event 50 us feature window; failure labels at 10, 30 and 60
  us horizons; calibrated historical-prior baseline and deterministic logistic
  candidate. All three target pipelines completed and the ModelPackage includes
  exact source-run, DatasetVersion and SplitManifest lineage.
- Package SHA-256: `44d31d9c92d5be1e90f22991469a50ba0a199bb1f62455d5d351441eb9d66c87`.
  Model artifact SHA-256: `804904cef8f160cdcaa66a188f64ed5697503090765e6079d1ae0e2057874363`.

`run-report.json` contains per-horizon test counts and descriptive metrics. These
are synthetic simulator observations only, are not a real-factory performance
claim, and do not promote the candidate. M2/M3 remain gated on bound canonical
Core product/route/component references. MLflow tracking was not executed because
no MLflow service is running in the available host stack; the content-addressed
ModelPackage is retained outside Git for a later governed tracking integration.
