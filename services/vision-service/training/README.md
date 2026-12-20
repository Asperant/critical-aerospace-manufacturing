# Vision model training, export and parity (WP-VIS-002)

The models are trained in a separate environment (`requirements.txt`), never in CI.
Datasets, weights and ONNX files stay outside the repository. The repository holds
the code, the ModelPackage records (`../model-packages/`), and the evaluation,
parity and training evidence (`evidence/WP-VIS-002/`).

## Environment

    uv venv --python 3.11 $VENV && VIRTUAL_ENV=$VENV uv pip install -r services/vision-service/training/requirements.txt
    export PYTHONPATH=services/vision-service/training:services/vision-service/src:packages/artifacts/src:packages/contracts/src:packages/observability/src:packages/event-consumer/src

C++ runtime: download `onnxruntime-linux-x64-1.32.0.tgz` from the ONNX Runtime
GitHub release (sha256 `bb169b7e374731730d2ae406fb39de7be4b315f413a9132efe896261c31bb503`), extract it, then:

    cmake -S services/vision-service/cpp/ort_infer -B $BUILD -DORT_ROOT=<extracted dir> -DCMAKE_BUILD_TYPE=Release
    cmake --build $BUILD

## Steps (per task: `ksdd2-detect`, `ksdd2-classify`, `sv-detect`)

1. `python services/vision-service/training/prepare.py <task> $WORK/<task> [--source <extracted KolektorSDD2>]`
   reads the sealed SplitManifest through the access guard and verifies every sample hash.
   FINAL_TEST is written to `final_eval/`, which no training config references.
2. `python services/vision-service/training/train.py <task> $WORK/<task> $WORK/runs` trains with fixed seed
   and writes `train-record.json`.
3. `python services/vision-service/training/parity.py <task> $WORK/runs/<task>/weights/best.pt $WORK/<task> $WORK/packages/<task>/model.onnx $BUILD/ort_infer --imgsz <n>`
   exports ONNX and compares PyTorch, Python ONNX Runtime and the C++ binary on
   the same tensors. It exits non-zero on any tolerance violation.
4. `python services/vision-service/training/evaluate.py <task> $WORK/<task> $WORK/packages/<task>/model.onnx <out.json> --imgsz <n>`
   chooses the threshold on CALIBRATION and evaluates on FINAL_TEST. Use `baseline` as the model for the F2 baseline.
5. Write the ModelPackage record. CI checks its lineage with `python -m vision_service.model_packages .`.

A new training run, export or threshold is a new package version. A published
package is never edited.

Image sizes: `ksdd2-detect` 640, `ksdd2-classify` 320, `sv-detect` 256.

## Segmentation and anomaly detection (WP-VIS-003)

Both use the `ksdd2-segment` preparation, which also copies the upstream GT masks.

    python services/vision-service/training/prepare.py ksdd2-segment $WORK/ksdd2-segment --source <extracted KolektorSDD2>

Segmentation (YOLO11n-seg):

    python services/vision-service/training/train.py ksdd2-segment $WORK/ksdd2-segment $WORK/runs
    python services/vision-service/training/parity.py ksdd2-segment <run>/weights/best.pt $WORK/ksdd2-segment $WORK/packages/ksdd2-segment/model.onnx $BUILD/ort_infer --imgsz 640
    python services/vision-service/training/segment.py $WORK/ksdd2-segment $WORK/packages/ksdd2-segment/model.onnx <out.json>
    python services/vision-service/training/segment.py $WORK/ksdd2-segment baseline <out.json>

Anomaly detection, independent of the classifier: the memory bank is built only
from defect-free TRAIN images.

    python services/vision-service/training/anomaly.py fit $WORK/ksdd2-segment $WORK/packages/ksdd2-anomaly
    python services/vision-service/training/anomaly.py evaluate $WORK/ksdd2-segment $WORK/packages/ksdd2-anomaly/model.onnx <out.json>
    python services/vision-service/training/parity.py ksdd2-anomaly $WORK/packages/ksdd2-anomaly/bank.pt $WORK/ksdd2-segment $WORK/packages/ksdd2-anomaly/model.onnx $BUILD/ort_infer

The C++ binary has two more modes: `segment` (instance masks) and `raw` (every model
output). Mask artifacts at runtime follow `vision_service.masks` (`png-mask/1`).

## OOD / UNKNOWN and threshold policy (WP-VIS-004)

Run from the repository root. SV-10 `unknown_pattern` is never in TRAIN. Both
thresholds are chosen on CALIBRATION and recorded in a ThresholdPolicyVersion under
`services/vision-service/threshold-policies/` (checked by `python -m vision_service.open_set .`).

    python services/vision-service/training/ood.py fit $WORK/packages/sv-ood
    python services/vision-service/training/ood.py evaluate $WORK/packages/sv-ood $WORK/packages/sv-detect/model.onnx <out.json>
    python services/vision-service/training/ood.py parity $WORK/packages/sv-ood $BUILD/ort_infer

## Confidence calibration (WP-VIS-005)

Platt calibration of the SV detector's class confidence, fitted on CALIBRATION and
recorded under `services/vision-service/calibrations/` (checked by
`python -m vision_service.calibration .`).

    python services/vision-service/training/calibrate.py $WORK/packages/sv-detect/model.onnx <out.json>

## Spatial patterns and clusters (WP-VIS-006)

Selects SpatialPolicyVersion parameters on CALIBRATION and evaluates the pattern and
cluster analyzer end to end on FINAL_TEST. Policy records live under
`services/vision-service/spatial-policies/` (checked by `python -m vision_service.spatial .`).

    python services/vision-service/training/patterns.py $WORK/packages/sv-detect/model.onnx $WORK/packages/sv-ood/model.onnx <out.json>

## MLflow tracking and promotion (WP-VDATA-004)

Training runs are recorded in MLflow. MLflow is tracking support only; promotion
is decided by the repository gate (`python -m vision_service.promotion .`).

    export MLFLOW_TRACKING_URI=<tracking server>   # or CAP_MLFLOW_URL
    python services/vision-service/training/train.py <task> $WORK/<task> $WORK/runs --name <run name> --track
    python services/vision-service/training/tracking.py attach <run_id> <eval.json> eval --onnx <model.onnx>
    python services/vision-service/training/tracking.py attach <run_id> <parity.json> parity
    python services/vision-service/training/reproduce.py <task> <released run> <new run> <released eval> <new eval> <out.json>

`--weights` and `--seed` override the recipe for size/seed campaigns. A package
built from a tracked run uses schema `vision.model-package/v2` with
`training_run`, and must be added to `model-packages/LOCK.json`.

Promotion:
1. Append an entry to `model-packages/PROMOTIONS.json` with the package, the
   acceptance criteria (JSON pointers into its evaluation report), the promoter and
   the UTC time.
2. Run `python services/vision-service/training/tracking.py register <run_id> <package_id> <version>`.
   It mirrors the promotion as an MLflow model version with the `promoted` alias.
   Record the printed version in the entry.
3. CI checks the gate. Entries can only be appended.
