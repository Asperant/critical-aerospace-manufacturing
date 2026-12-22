# WP-VIS-005 evidence: provenance, confidence and calibration

Run on 2026-12-18 on the shared host (ONNX Runtime 1.32.0, CPU).

**Data scope.** The calibration numbers are on `vision-synthetic-sv@1`, the
project-owned SYNTHETIC dataset (sealed FINAL_TEST of `vision-synthetic-sv-split@1`).
They are not real/public held-out evaluation. That lane is BENCH-VIS-001.

## Confidence calibration (FR-VIS-008)

- **Model:** `vision-sv-defect-detector@1.0.0` class confidence.
- **Detections:** score ≥ 0.05 at 256 px. A detection is *correct* when it is the
  greedy same-class match (IoU ≥ 0.5) to a still-unmatched ground-truth element.
  Duplicates, background, wrong-class detections and SV-10 matches are incorrect.
- **Method:** Platt scaling on the logit of the score, `p = sigmoid(a·logit(s) + b)`.
  - Fitted on CALIBRATION only: 515 detections, 88 correct, 73 images.
  - Result: a = 3.688, b = −2.301.
  - Applied unchanged to FINAL_TEST: 275 detections, 69 correct, 57 images.
- **Intervals:** 95 % percentile bootstrap over images (1000 resamples).
- **Record:** `services/vision-service/calibrations/vision-sv-detector-platt/1.0.0.json`.

| FINAL_TEST | ECE (15 bins) [95 % CI] | Brier [95 % CI] | NLL [95 % CI] | mean confidence | accuracy |
|---|---|---|---|---|---|
| raw score | 0.198 [0.148, 0.250] | 0.087 [0.063, 0.108] | 0.317 [0.252, 0.369] | 0.388 | 0.251 |
| Platt-calibrated | 0.037 [0.024, 0.093] | 0.041 [0.020, 0.076] | 0.181 [0.086, 0.339] | 0.225 | 0.251 |

- Raw scores are over-confident: mean 0.39 against 25 % correct.
- The map is monotone, so discrimination is unchanged: AUROC for correct vs
  incorrect is 0.970.
- Reliability bins are in `eval/sv-calibration.json`.

Runtime rule: an observation reports `confidence_calibration: CALIBRATED` only for
confidences passed through a committed record (`vision_service.calibration`). The
serving baseline has no calibrated score, so it stays `UNCALIBRATED`.

## Provenance and immutability (FR-VIS-007)

- Every observation carries `pipeline_identity`: ModelVersions,
  PreprocessingVersion, ThresholdPolicyVersion and the output schema.
- `vision_service.provenance` builds that identity only from committed package
  records. It refuses:
  - unknown packages;
  - a preprocessing version that differs from the one the package was built with;
  - tasks the v1 contract cannot express. The OOD package is one: OOD scores reach
    observations through the open-set decision, not as a listed model.
- `model-packages/LOCK.json` pins the sha256 of every released `package.json`. CI
  (`python -m vision_service.provenance .`) fails on a modified, removed or unlocked
  package. A changed model must be a new version.
- Tests: `services/vision-service/tests/test_provenance.py` (TEST-VIS-005-001).

Reproduce: `python services/vision-service/training/calibrate.py <sv-detect model.onnx> <out.json>`.
