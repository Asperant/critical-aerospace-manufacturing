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
- **Training host load.** The shared host was heavily loaded (load ~20), so the detector took 67 min instead of 24 min and the classifier 45 min instead of 8 min; the table below gives the measured times. The result was not affected. An earlier version of this note said "about 3.5 h", which was wrong.
- **Data and rights.** KolektorSDD2 is public real data (Lane A) under CC BY-NC-SA 4.0. Its use is non-commercial research only.
- **Scope of this check.** It confirms that the 1.0.0 results reproduce. It is not a new evaluation.

With the SV detector, all four YOLO models of WP-VIS-002/003 now reproduce bitwise under MLflow tracking.

## Version comparison 1.0.0 vs 1.1.0 (`compare/*.json`)

`training/compare.py` produces these reports from the committed packages, their pinned evaluation and parity reports, and both runs' `results.csv` and training logs. Every shared numeric metric is diffed. All metrics are on the FINAL_TEST partition (see the FINAL_TEST note below).

**Recipe.** The recipe and seed are the same for both versions: seed 20261207, deterministic, patience 30, opset 17. GPU: RTX 2060 SUPER 8 GB.

| Model | Weights | imgsz | Epochs | Batch | Operating threshold |
|---|---|---|---|---|---|
| SV detector | yolo11n.pt | 256 | 120 | 32 | spot 0.4201, scratch 0.0687, ring 0.25 |
| KSDD2 detector | yolo11n.pt | 640 | 120 | 16 | defect 0.4514 |
| KSDD2 classifier | yolo11n-cls.pt | 320 | 60 | 32 | p(defect) 0.3718 |
| KSDD2 segmenter | yolo11n-seg.pt | 640 | 120 | 16 | defect 0.24 |

**Metrics.** The values are identical in both versions (old = new):

| Model | Key metrics (old = new) | Δ | Metrics compared |
|---|---|---|---|
| SV detector | class-agnostic AP50 0.9292; AP50:95 0.6878; image AUROC 1.0000 | 0.0000 | 63, max \|Δ\| 0.0 |
| KSDD2 detector | defect AP50 0.6291; AP50:95 0.2916; F1 at threshold 0.6442; image AUROC 0.9650 | 0.0000 | 30, max \|Δ\| 0.0 |
| KSDD2 classifier | AUROC 0.9753; AP 0.9290; defect F1 0.8900 | 0.0000 | 19, max \|Δ\| 0.0 |
| KSDD2 segmenter | pixel Dice 0.6585; IoU 0.4909; pixel AP 0.6646; image AUROC 0.9652 | 0.0000 | 27, max \|Δ\| 0.0 |

**Training, VRAM, ONNX size and parity.**

| Model | Train time 1.0.0 → 1.1.0 | Best epoch | Peak GPU mem (reserved) | ONNX bytes 1.0.0 → 1.1.0 | Parity max score diff / box diff (50 images) |
|---|---|---|---|---|---|
| SV detector | 315 s → 283 s | 120/120 | 0.775 GB | 10 524 174 → 10 524 174 | 2.35e-6 / 0.0032 px |
| KSDD2 detector | 1 425 s → 4 024 s | 117/120 | 2.28 GB | 10 663 442 → 10 663 442 | 1.85e-6 / 0.0018 px |
| KSDD2 classifier | 477 s → 2 695 s | 56/60 | 0.836 GB | 6 161 076 → 6 161 076 | 1.19e-6 / — |
| KSDD2 segmenter | 1 685 s → 1 688 s | 113/120 | 2.63 GB | 11 685 790 → 11 685 829 (+39) | 1.55e-6 / 0.0027 px |

Notes on the table:
- **Training time.** The longer 1.1.0 times come from load on the shared host; the tensors are identical.
- **ONNX size.** The 39-byte difference in the segmenter ONNX is exporter metadata.
- **Parity runtimes.** Parity compares PyTorch fp32, Python ONNX Runtime and the C++ ONNX Runtime. It passes when the differences stay within the tolerances fixed in `training/parity.py`.

## FINAL_TEST exposure before the freeze

01 and 07 §9.1 require the following:
- FINAL_TEST is sealed confirmatory evidence. It may *measure* a decision, but it may not *make* one.
- Final-test execution starts only after F3 and F4.
- WP-VDATA-005 produces DEV/CAL results before the freeze. FINAL belongs to FBC-01.

The Vision WPs did not follow that order:
- **Measurements on FINAL_TEST.** WP-VIS-002/003/004/005/006 and this WP measured their models on the FINAL_TEST partitions of `kolektorsdd2-official@1` and `vision-synthetic-sv-split@1` before F3. The 50 parity images were also taken from FINAL_TEST.
- **Demo predictions.** The SV detector was run once on the 57 SV FINAL_TEST images to produce demo predictions.
- **Selection.** No threshold, hyperparameter, open-set or spatial policy, or early-stopping decision was taken on FINAL_TEST; those used CALIBRATION.
- **Exception: the first promotion.** The promotion criteria (AP50 ≥ 0.85, AUROC ≥ 0.95) were fixed after the FINAL_TEST numbers were known, and then checked on that report. That is a decision taken on FINAL_TEST.

**Risk.** No labels from FINAL_TEST entered training or selection. However, the partitions are no longer untouched, so FBC-01 claims on them must disclose this exposure. The remedy is in WP-VDATA-005: model selection must use a DEV partition carved from TRAIN, and FINAL_TEST must not be evaluated again before F3 and F4.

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
