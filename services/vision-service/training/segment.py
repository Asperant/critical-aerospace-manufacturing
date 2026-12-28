"""Segmentation postprocessing and evaluation (WP-VIS-003; FR-VIS-004).

Postprocessing (mirrored by cpp/ort_infer ``segment`` mode and checked by parity.py):
YOLO-seg ONNX outputs ``[1, 4 + classes + 32, anchors]`` and prototypes
``[1, 32, ph, pw]``. Candidates above ``conf`` get per-class NMS (same as detection);
for each kept instance, mask logits = coefficients x prototypes, bilinearly upsampled
(half-pixel centres) to the input size, zeroed outside the instance box, and
thresholded at logit > 0. Masks are mapped back to the original image through the
letterbox inverse (crop padding, nearest resize).

Evaluation on the sealed FINAL_TEST (ksdd2-segment prepared directory, upstream GT
masks at original resolution):
- pixel score map = highest instance score covering the pixel (0 elsewhere);
- operating confidence = max pixel F1 (Dice) on CALIBRATION, applied unchanged;
- micro IoU / Dice over FINAL_TEST pixels at that confidence, bootstrap 95 % CI over
  images; mean per-image Dice on defective images; false-positive pixel rate on
  defect-free images;
- pixel AUROC and pixel AP on a stride-``PIXEL_STRIDE`` grid;
- image-level AUROC/AP from the highest instance score.
``baseline`` evaluates the F2 local-contrast detector with each box filled as its
mask, as the segmentation comparison baseline.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnxruntime as ort
from anomaly import fast_ap, fast_auroc  # type: ignore[import-not-found]
from evaluate import (  # type: ignore[import-not-found]
    NMS_IOU,
    auroc,
    baseline_detector,
    best_f1_threshold,
    binary_report,
    bootstrap,
    iou,
    letterbox,
)

MIN_SCORE = 0.001
PIXEL_STRIDE = 2
Box = tuple[float, float, float, float]
Instance = tuple[
    int, float, Box, np.ndarray[Any, Any]
]  # class, score, box, mask (input px)


def decode_segment(
    out: np.ndarray[Any, Any],
    protos: np.ndarray[Any, Any],
    conf: float,
    iou_threshold: float,
) -> list[Instance]:
    pred = out[0]
    nm, ph, pw = protos.shape[1:]
    classes = pred.shape[0] - 4 - nm
    scores = pred[4 : 4 + classes]
    cls = scores.argmax(axis=0)
    best = scores[cls, np.arange(scores.shape[1])]
    candidates = []
    for a in np.nonzero(best >= conf)[0]:
        cx, cy, w, h = (float(v) for v in pred[:4, a])
        candidates.append(
            (
                int(cls[a]),
                float(best[a]),
                (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2),
                int(a),
            )
        )
    candidates.sort(key=lambda d: -d[1])
    kept: list[tuple[int, float, Box, int]] = []
    for d in candidates:
        if all(k[0] != d[0] or iou(k[2], d[2]) <= iou_threshold for k in kept):
            kept.append(d)
    proto = protos[0].reshape(nm, ph * pw)
    in_h, in_w = ph * 4, pw * 4
    instances: list[Instance] = []
    for c, s, box, a in kept:
        logits = (pred[4 + classes :, a] @ proto).reshape(ph, pw).astype(np.float32)
        up = cv2.resize(logits, (in_w, in_h), interpolation=cv2.INTER_LINEAR)
        mask = up > 0
        x0, y0, x1, y1 = box
        ys, xs = np.arange(in_h)[:, None] + 0.5, np.arange(in_w)[None, :] + 0.5
        mask &= (xs >= x0) & (xs < x1) & (ys >= y0) & (ys < y1)
        instances.append((c, s, box, mask))
    return instances


def to_original(
    mask: np.ndarray[Any, Any],
    r: float,
    left: float,
    top: float,
    height: int,
    width: int,
) -> np.ndarray[Any, Any]:
    new_w, new_h = round(width * r), round(height * r)
    crop = mask[int(top) : int(top) + new_h, int(left) : int(left) + new_w]
    return (
        cv2.resize(
            crop.astype(np.uint8), (width, height), interpolation=cv2.INTER_NEAREST
        )
        > 0
    )


def onnx_segmenter(
    model: Path, imgsz: int
) -> Callable[[np.ndarray[Any, Any]], np.ndarray[Any, Any]]:
    """image -> pixel score map at original resolution."""
    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name

    def run(image: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
        tensor, r, left, top = letterbox(image, imgsz)
        out, protos = session.run(None, {name: tensor})
        height, width = image.shape[:2]
        smap = np.zeros((height, width), np.float32)
        for _, score, _, mask in decode_segment(out, protos, MIN_SCORE, NMS_IOU):
            m = to_original(mask, r, left, top, height, width)
            smap[m] = np.maximum(smap[m], score)
        return smap

    return run


def baseline_segmenter() -> Callable[[np.ndarray[Any, Any]], np.ndarray[Any, Any]]:
    detector = baseline_detector()

    def run(image: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
        height, width = image.shape[:2]
        smap = np.zeros((height, width), np.float32)
        for _, score, (x0, y0, x1, y1) in detector(image).boxes:
            ys = slice(max(0, int(y0)), min(height, int(np.ceil(y1))))
            xs = slice(max(0, int(x0)), min(width, int(np.ceil(x1))))
            smap[ys, xs] = np.maximum(smap[ys, xs], score)
        return smap

    return run


def _items(prepared: Path, role: str) -> list[tuple[Path, Path]]:
    base = prepared / ("final_eval" if role == "final" else "data")
    return [
        (image, base / "masks" / role / image.name)
        for image in sorted((base / "images" / role).glob("*.png"))
    ]


def _counts(
    smaps: list[np.ndarray[Any, Any]], masks: list[np.ndarray[Any, Any]], t: float
) -> np.ndarray[Any, Any]:
    """Per image (tp, fp, fn) pixel counts at confidence t."""
    rows = []
    for s, m in zip(smaps, masks, strict=True):
        p = s >= t
        rows.append(((p & m).sum(), (p & ~m).sum(), (~p & m).sum()))
    return np.asarray(rows, np.int64)


def _dice(c: np.ndarray[Any, Any]) -> float:
    tp, fp, fn = c.sum(0)
    return float(2 * tp / (2 * tp + fp + fn)) if tp + fp + fn else float("nan")


def _iou(c: np.ndarray[Any, Any]) -> float:
    tp, fp, fn = c.sum(0)
    return float(tp / (tp + fp + fn)) if tp + fp + fn else float("nan")


def evaluate(
    prepared: Path,
    runner: Callable[[np.ndarray[Any, Any]], np.ndarray[Any, Any]],
    partition: str = "FINAL_TEST",
) -> dict[str, Any]:
    def load(
        role: str,
    ) -> tuple[list[np.ndarray[Any, Any]], list[np.ndarray[Any, Any]]]:
        smaps, masks = [], []
        for image_path, mask_path in _items(prepared, role):
            smaps.append(runner(cv2.imread(str(image_path), cv2.IMREAD_COLOR)))
            masks.append(cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE) > 0)
        return smaps, masks

    cal_s, cal_m = load("val")
    # DEV is the model-selection partition (CHG-105); FINAL_TEST is sealed (FBC-01).
    fin_s, fin_m = load("final" if partition == "FINAL_TEST" else "dev")
    grid = sorted(
        {round(float(v), 2) for s in cal_s for v in np.unique(s) if v > 0} | {0.25}
    )
    conf = max(grid, key=lambda t: _dice(_counts(cal_s, cal_m, t)))
    counts = _counts(fin_s, fin_m, conf)
    defect = np.asarray([m.any() for m in fin_m])
    per_image_dice = [
        2 * tp / (2 * tp + fp + fn)
        for (tp, fp, fn), d in zip(counts, defect, strict=True)
        if d
    ]
    clean_fp = counts[~defect, 1].sum()
    clean_px = sum(m.size for m, d in zip(fin_m, defect, strict=True) if not d)
    px_s = np.concatenate([s[::PIXEL_STRIDE, ::PIXEL_STRIDE].ravel() for s in fin_s])
    px_y = np.concatenate([m[::PIXEL_STRIDE, ::PIXEL_STRIDE].ravel() for m in fin_m])
    img_s = [float(s.max()) for s in fin_s]
    img_y = [bool(d) for d in defect]
    cal_img_s = [float(s.max()) for s in cal_s]
    cal_img_y = [bool(m.any()) for m in cal_m]
    image_level = binary_report(img_s, img_y, best_f1_threshold(cal_img_s, cal_img_y))
    image_level["auroc_ci95"] = bootstrap(
        len(fin_s), lambda idx: auroc([img_s[i] for i in idx], [img_y[i] for i in idx])
    )
    return {
        "calibrated_conf": conf,
        "pixel_at_calibrated_conf": {
            "iou_micro": _iou(counts),
            "iou_micro_ci95": bootstrap(len(fin_s), lambda idx: _iou(counts[idx])),
            "dice_micro": _dice(counts),
            "dice_micro_ci95": bootstrap(len(fin_s), lambda idx: _dice(counts[idx])),
            "dice_mean_defective_images": float(np.mean(per_image_dice)),
            "defective_images": int(defect.sum()),
            "false_positive_pixel_rate_clean_images": float(clean_fp / clean_px),
            "tp_fp_fn": [int(v) for v in counts.sum(0)],
        },
        "pixel_threshold_free": {
            "auroc": fast_auroc(px_s, px_y),
            "ap": fast_ap(px_s, px_y),
            "grid_stride": PIXEL_STRIDE,
            "pixels": int(px_y.size),
            "defect_pixels": int(px_y.sum()),
        },
        "image_level": image_level,
        ("final_images" if partition == "FINAL_TEST" else "dev_images"): len(fin_s),
        "calibration_images": len(cal_s),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("prepared", type=Path)
    parser.add_argument("model", help="ONNX path, or 'baseline'")
    parser.add_argument("out", type=Path)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument(
        "--partition", choices=["DEV", "FINAL_TEST"], default="FINAL_TEST"
    )
    args = parser.parse_args()
    manifest = json.loads((args.prepared / "prepare.json").read_text())
    if args.model == "baseline":
        runner = baseline_segmenter()
        model_id: dict[str, Any] = {
            "model": "vision-baseline-local-deviation@1.1.0 (boxes filled as masks)"
        }
    else:
        runner = onnx_segmenter(Path(args.model), args.imgsz)
        model_id = {
            "model_onnx_sha256": hashlib.sha256(
                Path(args.model).read_bytes()
            ).hexdigest()
        }
    result = {
        "schema": "vision.model-evaluation/v1",
        "task": "ksdd2-segment",
        **model_id,
        "split": manifest["split"],
        "partition": args.partition,
        "dataset_version": manifest["dataset_version"],
        "final_test_digest": manifest["final_test_digest"],
        "classes": ["defect"],
        "threshold_selection": (
            f"max pixel Dice on CALIBRATION, applied unchanged to {args.partition}"
        ),
        **evaluate(args.prepared, runner, args.partition),
    }
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
