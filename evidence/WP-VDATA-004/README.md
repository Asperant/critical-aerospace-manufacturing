# WP-VDATA-004 evidence: MLflow tracking, package v2 and promotion gate

Run on 2026-12-20 on the shared host (RTX 2060 SUPER 8 GB, torch 2.15.0+cu132,
Ultralytics 8.4.230, ONNX Runtime 1.32.0, MLflow 3.16.1).

**Tracking server.** The shared-host MLflow of the compose `vision` profile (WP-PLAT-003,
DN-RT-MLFLOW) was not running, and this account has no Docker access. The runs were
therefore recorded on a local MLflow 3.16.1 server of the same version: SQLite
metadata and a local artifact store on the training host, `127.0.0.1:25001`. The code
takes the server from `MLFLOW_TRACKING_URI` / `CAP_MLFLOW_URL` and is unchanged
for the shared server. Recording promotion on the shared-host MLflow (DEP-055) is
still pending.

## SV detector retrained under MLflow (vision-sv-defect-detector@1.1.0)

- **Run.** MLflow run `8259ac8d97064dea968bbc27d5b59809`, experiment `vision/sv-detect`.
  - Recipe and seed are identical to 1.0.0: YOLO11n, 256 px, 120 epochs, seed 20261207, deterministic.
  - Logged: params, tags (base commit, training code sha256), 120 epochs of metrics, plots, `best.pt`, and the evaluation and parity reports.
  - The ONNX file is logged as artifact `onnx/model.onnx`.
- **Reproducibility (`repro/sv-detect.json`): BITWISE.**
  - All 499 model tensors are bitwise equal to 1.0.0.
  - The per-epoch curves are identical except for wall time.
  - All 61 shared evaluation metrics differ by 0.0.
  - The `best.pt` and ONNX file hashes differ only because of checkpoint and exporter metadata (save date).
- **FINAL_TEST (synthetic, `eval/sv-detect-yolo.json`).** Class-agnostic AP50 is 0.929 [0.863, 0.983], equal to 1.0.0. These are synthetic numbers, not real/public held-out evaluation.
- **Parity (`parity/sv-detect.json`).** PyTorch, Python ONNX Runtime and the C++ ONNX Runtime agree: PASS.
- **Package.** `vision-sv-defect-detector@1.1.0` uses schema v2.
  - Its `training_run` names the MLflow run and the committed training record (`training/sv-detect.json`).
  - The gate checks that this record names the same run and the same best-weight sha256.
  - The package is added to `LOCK.json`.

## KSDD2 models retrained under MLflow (1.1.0)

The detector, classifier and segmenter were retrained on KolektorSDD2 under MLflow with the 1.0.0 recipe and seed. The training records are `training/ksdd2-*.json`.

| Package | MLflow run | Tensors | FINAL_TEST metrics | Parity |
|---|---|---|---|---|
| vision-ksdd2-defect-detector@1.1.0 | `dc141dc0…` | 499/499 bitwise equal | 28 compared, max diff 0.0 | PASS |
| vision-ksdd2-defect-classifier@1.1.0 | `6fa8fd9a…` | 236/236 bitwise equal | 17 compared, max diff 0.0 | PASS |
| vision-ksdd2-defect-segmenter@1.1.0 | `e4d186c7…` | 561/561 bitwise equal | 27 compared, max diff 0.0 | PASS |

- **Verdict (`repro/ksdd2-*.json`): BITWISE for all three.** The per-epoch curves are identical except for wall time, and the operating thresholds selected on CALIBRATION are unchanged.
- **Code hashes.** The `prepare.py`, `train.py` and `tracking.py` hashes are the ones the MLflow run recorded. The other scripts are the committed, unchanged files.
- **Training host load.** The shared host was heavily loaded (load ~20), so the detector took about 3.5 h instead of 24 min. The result was not affected.
- **Data and rights.** KolektorSDD2 is public real data (Lane A) under CC BY-NC-SA 4.0. Its use is non-commercial research only.
- **Scope of this check.** It confirms that the 1.0.0 results reproduce. It is not a new evaluation.

With the SV detector, all four YOLO models of WP-VIS-002/003 now reproduce bitwise under MLflow tracking.

## Promotion gate

- `vision_service.promotion` checks the append-only register `model-packages/PROMOTIONS.json`. A promotion entry passes only if:
  - the package is a committed, locked v2 package with a closed lineage and passing parity;
  - the evaluation sha256 is the same one the package pins;
  - it names a *selection* report measured on CALIBRATION or DEV, for the same ONNX and package split;
  - at least one explicit criterion is given, and every criterion holds on the selection report;
  - the FINAL_TEST evaluation report is pinned as a measurement only, and no criterion is checked against it (01: FINAL_TEST may measure a decision, not make it);
  - the package has not been promoted before, and `supersedes` names an earlier promotion of the same package;
  - the MLflow registration mirrors the same package and training run.
- CI compares the register with the merge base, so entries can only be appended.
- `tracking.py register` mirrors a promotion into the MLflow Model Registry, under the `promoted` alias.
- Tests: `services/vision-service/tests/test_promotion.py` (TEST-VDATA-004-001).
- **Interim exception.** `vision-sv-defect-detector@1.1.0` (the first promotion) has no selection report: its criteria were decided on FINAL_TEST numbers.
  - The gate names it in `PRE_PROTOCOL_INTERIM`, and the set is never extended.
  - The entry reports `interim: true`. It is valid for serving only, until a selection-based promotion supersedes it.

## First promotion: vision-sv-defect-detector@1.1.0

- **Decision.** The WP owner approved the promotion on 2026-12-20 with two criteria, both on the committed FINAL_TEST report `eval/sv-detect-yolo.json`:
  - class-agnostic AP50 ≥ 0.85 (measured 0.929);
  - image-level AUROC ≥ 0.95 (measured 1.0).
- **Register.** `model-packages/PROMOTIONS.json` holds the first entry, with `supersedes: null`. `python -m vision_service.promotion .` returns OK.
- **MLflow registry.** Registered model `vision-sv-defect-detector`, version 1, alias `promoted`.
  - Source: run `8259ac8d…` artifact `onnx/model.onnx`.
  - Tags: `package_version 1.1.0` and the package's ONNX sha256.
  - This is on the local tracking server. Mirroring it on the shared-host MLflow (DEP-055) is still pending.
- **Scope of the claim.** The criteria are met on synthetic SV data only. This is not real/public held-out evaluation.
- **Serving.** Promotion is a catalog decision. Loading promoted packages in the worker is outside this WP.
