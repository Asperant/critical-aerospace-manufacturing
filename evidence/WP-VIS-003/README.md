# WP-VIS-003 evidence: segmentation and anomaly detection

Run on 2026-12-09/10 on the shared host (RTX 2060 SUPER 8 GB, torch 2.15.0+cu132,
torchvision 0.29.2, Ultralytics 8.4.230, ONNX Runtime 1.32.0). Every metric is on the
sealed FINAL_TEST of `kolektorsdd2-official@1` (upstream test split: 1004 images, 110
defective). Thresholds were chosen on CALIBRATION only. Intervals are 95 % percentile
bootstrap over images (1000 resamples, seed 20261207). KolektorSDD2 is public
industrial surface-defect data. It is not aerospace or NDT data.

## Segmentation (FR-VIS-004): `vision-ksdd2-defect-segmenter@1.0.0`

YOLO11n-seg trained on TRAIN with polygons from the upstream GT masks. Metrics are
pixel-level against the original GT masks at original resolution. The baseline is the
F2 local-contrast detector with each box filled as its mask.

| Model | IoU (micro) [95 % CI] | Dice (micro) [95 % CI] | mean Dice, defective images | FP pixel rate, clean images | pixel AUROC | pixel AP |
|---|---|---|---|---|---|---|
| F2 baseline | 0.035 [0.020, 0.056] | 0.068 [0.039, 0.106] | 0.072 | 1.4e-5 | 0.518 | 0.036 |
| YOLO11n-seg (ONNX) | 0.491 [0.384, 0.600] | 0.659 [0.555, 0.750] | 0.628 | 6.1e-5 | 0.928 | 0.665 |

Image level, from the highest instance score: YOLO11n-seg AUROC 0.965 [0.939, 0.985],
AP 0.900, defect P / R / F1 0.918 / 0.809 / 0.860. The baseline gets AUROC 0.700
[0.650, 0.753] and AP 0.375.

The operating confidence is 0.24, chosen by maximum pixel Dice on CALIBRATION. Pixel
AUROC/AP are computed on a stride-2 grid (36.7 M pixels, 121,772 defect pixels).

## Anomaly detection (FR-VIS-005): `vision-ksdd2-anomaly-patchcore@1.0.0`

A PatchCore-style patch memory on frozen ImageNet `wide_resnet50_2` features. It is
independent of the classifier. The memory bank comes only from the 1802 defect-free
TRAIN images: 720,800 patches reduced to a 16,384-patch coreset. No defect image, class
label or classifier output is an input. The anomaly score is the largest
nearest-neighbour patch distance.

| Level | AUROC [95 % CI] | AP [95 % CI] | defect P / R / F1 at calibrated threshold |
|---|---|---|---|
| Image | 0.972 [0.955, 0.988] | 0.912 [0.865, 0.950] | 0.926 / 0.800 / 0.859 |
| Pixel (map bilinear + Gaussian σ 4, stride-2 grid) | 0.991 | 0.648 | — |

The image threshold of 0.674 was chosen by maximum F1 on CALIBRATION. The confusion
matrix on FINAL_TEST is 88 TP, 22 FN, 7 FP and 887 TN. For comparison, on the same
FINAL_TEST the WP-VIS-002 supervised classifier reaches AUROC 0.975 and the F2 baseline
0.707. The anomaly model reaches AUROC 0.972 without any defect label.

## ONNX and C++ parity

`parity/ksdd2-segment.json`: 50 stratified FINAL_TEST images.
- PyTorch vs Python ORT: max score difference 1.5e-6 and max raw box difference 2.7e-3 px.
- Mask coefficients and prototypes: max difference 1.4e-4 (tolerance 1e-3).
- Python vs C++ (`cpp/ort_infer segment`): 192 instances, identical detections, and 0 differing pixels across 188,876 mask pixels. Verdict PASS.

`parity/ksdd2-anomaly.json`: 50 images.
- PyTorch vs Python ORT: max anomaly-map difference 7.6e-6.
- Python vs C++ (`raw` mode): identical outputs (difference 0).
- Tolerance is atol 1e-3 + rtol 1e-3. Verdict PASS.

All tolerances were fixed in `training/parity.py` before the first run.

## Mask artifacts

`vision_service.masks` stores a defect mask as its own `inspection_mask` artifact
(`png-mask/1`: 8-bit grayscale PNG with values 0/255, at the source image resolution,
deterministic bytes). It inherits context, classification and retention from the source
image and names that image as its only provenance source. The mask is referenced from
`defects[].mask_artifact` of InspectionObservation v1 and is read back only through the
AVAILABLE + checksum path. Tests: `tests/test_masks.py` (TEST-VIS-003-001).

## Training runs

`training/ksdd2-segment.json` and `-results.csv`, and `training/ksdd2-anomaly.json`.

A first segmentation run stopped at epoch 34 when its session ended. It was kept on the
host as `ksdd2-segment-aborted-session-end` and was not used. The reported model comes
from a complete 120-epoch run.

## Not claimed

- Runtime binding of these models into the vision-service worker (serving WP).
- UNKNOWN/OOD emission and ThresholdPolicyVersion (WP-VIS-004).
- MLflow promotion (WP-VDATA-004).
- BENCH-VIS-001 final evaluation lane.
- Real/aerospace held-out data.
