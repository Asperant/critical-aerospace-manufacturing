# WP-VIS-004 evidence: OOD / UNKNOWN handling and threshold policy

Run on 2026-12-12 on the shared host (RTX 2060 SUPER 8 GB, torch 2.15.0+cu132,
torchvision 0.29.2, ONNX Runtime 1.32.0).

**Data scope.** Every number below is on `vision-synthetic-sv@1`, the project-owned
SYNTHETIC dataset (sealed FINAL_TEST of `vision-synthetic-sv-split@1`). It is not
real/public held-out evaluation and says nothing about real inspection data. The
real/public OOD lane belongs to BENCH-VIS-001 and is still pending.

## Setup

- Known classes: `spot`, `scratch`, `ring`. The open-set novel class is SV-10
  `unknown_pattern`. The split policy keeps it out of TRAIN. It appears in
  CALIBRATION (26 elements) and FINAL_TEST (14 elements).
- Elements are the generator's ground-truth boxes, so the decision rule is measured
  apart from detector localization.
- Known-class confidence: the best `vision-sv-defect-detector@1.0.0` detection with
  IoU ≥ 0.1. When no detection matches, there is no known-class candidate.
- OOD score: `vision-sv-ood-knn@1.0.0`.
  - Frozen ImageNet `wide_resnet50_2` (layer2 + layer3, global mean, 512-d) embedding
    of a 64×64 crop.
  - The score is the L2 distance to the nearest of 479 TRAIN known-class elements.
- Thresholds: Youden J on CALIBRATION, one per score. They are applied unchanged to
  FINAL_TEST through the 02 open-set rule (`vision_service.open_set.decide`).
- Thresholds are recorded as ThresholdPolicyVersion
  `services/vision-service/threshold-policies/vision-sv-open-set/1.0.0.json`:
  - known-class confidence ≥ 0.420;
  - OOD score ≥ 0.943.

## FINAL_TEST results (71 known and 14 unknown elements)

| Score | AUROC unknown vs known [95 % CI] |
|---|---|
| Detector confidence (MSP-style baseline) | 0.966 [0.910, 1.000] |
| OOD kNN distance | 1.000 [1.000, 1.000] |

| True \ decision | KNOWN_CLASS | KNOWN_CLASS_REVIEW_REQUIRED | UNKNOWN_REVIEW_REQUIRED | LOW_CONFIDENCE_REVIEW |
|---|---|---|---|---|
| known | 68 | 0 | 0 | 3 (SV-04 spots, confidence < 0.42) |
| unknown (SV-10) | 0 | 2 (detector says `scratch`, OOD high) | 12 | 0 |

- UNKNOWN_AS_KNOWN rate (unknown accepted without review): 0.0. All 14 unknown
  elements go to human review.
- KNOWN_AS_UNKNOWN rate: 0.0. Accepted known-class accuracy: 1.0 (68/68).

Separation is perfect on this synthetic set. SV-10 patterns are visually distinct
from the known families by construction, so this is an easy OOD case. Treat it as a
mechanism check, not a performance claim.

## Files

| File | Content |
|---|---|
| `training/sv-ood.json` | fit record: recipe, bank and ONNX hashes |
| `eval/sv-ood.json` | FINAL_TEST report with per-element rows |
| `parity/sv-ood.json` | PyTorch, Python ORT and C++ ORT (`cpp/ort_infer` raw mode) on 50 crops |

- Parity tolerances are atol/rtol 1e-3.
- Max differences: torch vs ORT 1.5e-7; ORT vs C++ 0.
- Verdict: PASS.

Reproduce with `services/vision-service/training/ood.py` (`fit`, `evaluate`, `parity`).
See the docstring of that file.
