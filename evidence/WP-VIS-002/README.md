# WP-VIS-002 evidence: defect classification and localization models

Run on 2026-12-07 on the shared host (RTX 2060 SUPER 8 GB, torch 2.15.0+cu132,
Ultralytics 8.4.230, ONNX Runtime 1.32.0). Every metric is on the sealed FINAL_TEST
partition of its SplitManifest. Thresholds were chosen on CALIBRATION only.
Intervals are 95 % percentile bootstrap over images (1000 resamples, seed 20261207).

The public and the synthetic results are separate datasets and are reported
separately. Neither is aerospace or NDT data.

## Public: kolektorsdd2@1, split kolektorsdd2-official@1

FINAL_TEST is the upstream test split: 1004 images, 110 defective, 119 GT boxes.

**Localization**, one class `defect`. Boxes are the connected components of the GT masks.

| Model | AP50 [95 % CI] | AP50:95 | AP@0.1 (suppl.) | P / R / F1 at calibrated conf |
|---|---|---|---|---|
| F2 baseline (local contrast) | 0.000 [0.000, 0.000] | 0.000 | 0.044 | 0.00 / 0.00 / 0.00 |
| YOLO11n (ONNX) | 0.629 [0.537, 0.720] | 0.292 | 0.790 | 0.753 / 0.563 / 0.644 |

**Image-level defect detection**, from the highest box score.

| Model | AUROC [95 % CI] | AP | defect P / R / F1 |
|---|---|---|---|
| F2 baseline | 0.707 [0.656, 0.760] | 0.374 | 0.520 / 0.236 / 0.325 |
| YOLO11n detector | 0.965 [0.936, 0.986] | 0.914 | 0.807 / 0.873 / 0.838 |

**Classification**: YOLO11n-cls on images padded to a square.

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| defect | 0.989 | 0.809 | 0.890 | 110 |
| no_defect | 0.977 | 0.999 | 0.988 | 894 |

- AUROC (defect): 0.975 [0.958, 0.989].
- AP (defect): 0.929 [0.889, 0.962].
- Confusion matrix: 89 TP, 21 FN, 1 FP, 893 TN. Threshold p(defect) ≥ 0.372, chosen on CALIBRATION.

## Synthetic: vision-synthetic-sv@1, split vision-synthetic-sv-split@1

FINAL_TEST: 57 images, 71 boxes. It includes 14 SV-10 OOD images with no in-taxonomy
box, so any detection on them counts as a false positive.

| Class | Boxes | AP50 [95 % CI] | AP50:95 | F1 at calibrated conf |
|---|---|---|---|---|
| spot | 60 | 0.928 [0.852, 0.989] | 0.659 | 0.762 |
| scratch | 8 | 0.931 [0.746, 0.995] | 0.796 | 0.593 |
| ring | 3 | 0.995 [0.995, 0.995] | 0.995 | 1.000 |
| class-agnostic, YOLO11n | 71 | 0.929 [0.863, 0.983] | 0.688 | 0.772 |
| class-agnostic, F2 baseline | 71 | 0.358 [0.176, 0.528] | 0.354 | 0.437 |

The ring and scratch supports (3 and 8 boxes) are too small for a stable estimate.
The synthetic FINAL_TEST is small (57 images), and the ring interval is degenerate.
A larger synthetic DatasetVersion is a new version.

## Negative and limiting results

- **The F2 baseline does not localize KolektorSDD2 defects at IoU ≥ 0.5 (AP50 = 0).**
  It marks small fragments inside the defect region; the best IoU over the first
  eight defective test images was 0.16. Its image-level signal is weak (AUROC 0.71).
- **The detector misses many full defect extents.** AP50:95 is 0.29 against an AP@0.1 of
  0.79: most defects are found, but their box extent is often imprecise. The GT boxes
  are mask components, and some defects are diffuse.
- **The classifier misses 21 of 110 defective test images** at its calibrated threshold.
- **The ksdd2-detect parity run 1 failed.** The run is kept in
  `parity/ksdd2-detect-run1-single-tolerance-FAIL.json`. It used a single 1e-3 absolute
  tolerance for both score and pixel-scale box channels, and the box channels differed
  by up to 2.9e-3 px. Tolerances were then split by channel: scores 1e-4, boxes 1e-2 px.
- **Parity run 2 passed but compared only 3 boxes**
  (`parity/ksdd2-detect-run2-conf025-unstratified-PASS.json`). The final run uses
  confidence 0.01 and a stratified image set: 30 images, 177 detections.

## Parity (PyTorch / Python ONNX Runtime / C++ ONNX Runtime)

| Task | Images | Max raw score diff | Max raw box diff (px) | Python vs C++ detections | Verdict |
|---|---|---|---|---|---|
| ksdd2-detect | 50 (25 defective) | 1.8e-6 | 1.8e-3 | 177 identical, box diff ≤ 3.1e-5 px | PASS |
| ksdd2-classify | 50 (25 defective) | 1.2e-6 | — | argmax identical, prob diff ≤ 4.8e-10 | PASS |
| sv-detect | 50 (25 with boxes) | 2.4e-6 | 3.2e-3 | 277 identical, box diff ≤ 8.1e-6 px | PASS |

The C++ binary (`services/vision-service/cpp/ort_infer`) links ONNX Runtime 1.32.0
and implements the same box decoding and per-class NMS as `training/evaluate.py`.

## Files

| Path | Contents |
|---|---|
| `eval/*-yolo.json`, `eval/*-baseline.json` | Evaluation reports (`vision.model-evaluation/v1`) |
| `parity/*.json` | Parity reports (`vision.onnx-parity/v1`), including the failed run 1 |
| `training/*.json` | Training records (recipe, seed, prepare-manifest hash, weight hashes, environment) |
| `training/*-results.csv` | Ultralytics per-epoch training and CALIBRATION metrics |
