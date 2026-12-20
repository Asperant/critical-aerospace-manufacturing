"""Per-task evaluation on a sealed FINAL_TEST partition (WP-VIS-002).

Runs in the training environment. The operating threshold is chosen on CALIBRATION
(``val``) by maximum F1 and then applied unchanged to FINAL_TEST (``final_eval``).
Results are reported per class with bootstrap 95 % intervals over images. There is
no single accuracy headline. Models run through ONNX Runtime from the exported
ModelPackage artifact, so the measured artifact is the deployable one.

Detection: AP@0.5 and AP@0.5:0.95 per class (plus a supplementary AP@0.1); precision, recall and F1 at the
calibrated threshold (IoU 0.5); image-level AUROC and AP from the highest box score.
Classification: per-class precision, recall and F1, AUROC and AP for ``defect``, and
the confusion matrix.

``baseline`` evaluates the F2 robust local-contrast detector (vision-baseline-local-
deviation 1.1.0) on the same partitions, for the baseline-before-deep-model rule.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnxruntime as ort

BOOTSTRAP = 1000
BOOTSTRAP_SEED = 20261207
IOU_GRID = np.linspace(0.5, 0.95, 10)
NMS_IOU = 0.7
MIN_SCORE = 0.001
Box = tuple[float, float, float, float]


@dataclass
class Prediction:
    boxes: list[tuple[int, float, Box]]  # class, score, x0 y0 x1 y1 (pixels)
    image_score: float


# --- shared pre/post-processing (mirrored by cpp/ort_infer) ----------------------


def letterbox(
    image: np.ndarray[Any, Any], size: int
) -> tuple[np.ndarray[Any, Any], float, float, float]:
    """Ultralytics LetterBox(auto=False): returns NCHW float32 RGB in [0, 1]."""
    height, width = image.shape[:2]
    r = min(size / height, size / width)
    new_w, new_h = round(width * r), round(height * r)
    dw, dh = (size - new_w) / 2, (size - new_h) / 2
    if (new_w, new_h) != (width, height):
        image = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    top, bottom = round(dh - 0.1), round(dh + 0.1)
    left, right = round(dw - 0.1), round(dw + 0.1)
    image = cv2.copyMakeBorder(
        image, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114)
    )
    tensor = image[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    return np.ascontiguousarray(tensor), r, left, top


def classify_tensor(image: np.ndarray[Any, Any], size: int) -> np.ndarray[Any, Any]:
    """Square (pre-padded) image resized to size; RGB, [0, 1], NCHW."""
    resized = cv2.resize(image, (size, size), interpolation=cv2.INTER_LINEAR)
    return np.ascontiguousarray(
        resized[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
    )


def iou(a: Box, b: Box) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def decode_detect(
    out: np.ndarray[Any, Any], conf: float, iou_threshold: float
) -> list[tuple[int, float, Box]]:
    """[1, 4 + classes, anchors] -> score-sorted, per-class NMS detections (input pixels)."""
    pred = out[0]
    scores = pred[4:]
    cls = scores.argmax(axis=0)
    best = scores[cls, np.arange(scores.shape[1])]
    keep = np.nonzero(best >= conf)[0]
    candidates = []
    for a in keep:
        cx, cy, w, h = (float(v) for v in pred[:4, a])
        candidates.append(
            (
                int(cls[a]),
                float(best[a]),
                (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2),
            )
        )
    candidates.sort(key=lambda d: -d[1])  # stable, like std::stable_sort
    kept: list[tuple[int, float, Box]] = []
    for d in candidates:
        if all(k[0] != d[0] or iou(k[2], d[2]) <= iou_threshold for k in kept):
            kept.append(d)
    return kept


# --- data ---------------------------------------------------------------------------


def read_yolo_labels(path: Path, width: int, height: int) -> list[tuple[int, Box]]:
    boxes = []
    for line in path.read_text().splitlines():
        c, cx, cy, w, h = line.split()
        cx_, cy_, w_, h_ = (
            float(cx) * width,
            float(cy) * height,
            float(w) * width,
            float(h) * height,
        )
        boxes.append((int(c), (cx_ - w_ / 2, cy_ - h_ / 2, cx_ + w_ / 2, cy_ + h_ / 2)))
    return boxes


def detection_items(
    base: Path, role: str
) -> list[tuple[str, np.ndarray[Any, Any], list[tuple[int, Box]]]]:
    items = []
    for image_path in sorted((base / "images" / role).glob("*.png")):
        image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        h, w = image.shape[:2]
        labels = read_yolo_labels(
            base / "labels" / role / f"{image_path.stem}.txt", w, h
        )
        items.append((image_path.stem, image, labels))
    return items


# --- metrics --------------------------------------------------------------------------


def average_precision(
    scores: Sequence[float], matched: Sequence[bool], positives: int
) -> float:
    if positives == 0:
        return float("nan")
    order = np.argsort(-np.asarray(scores), kind="stable")
    tp = np.asarray(matched, dtype=float)[order]
    if tp.size == 0:
        return 0.0
    ctp, cfp = np.cumsum(tp), np.cumsum(1 - tp)
    recall = ctp / positives
    precision = ctp / np.maximum(ctp + cfp, 1e-12)
    mrec = np.concatenate(([0.0], recall, [1.0]))
    mpre = np.concatenate(([1.0], precision, [0.0]))
    mpre = np.flip(np.maximum.accumulate(np.flip(mpre)))
    x = np.linspace(0, 1, 101)  # COCO 101-point interpolation
    return float(np.trapezoid(np.interp(x, mrec, mpre), x))


def match(
    preds: list[tuple[int, float, Box]],
    truth: list[tuple[int, Box]],
    cls: int,
    threshold: float,
) -> tuple[list[float], list[bool], int]:
    gts = [b for c, b in truth if c == cls]
    used = [False] * len(gts)
    scores, hits = [], []
    for c, s, b in sorted(preds, key=lambda d: -d[1]):
        if c != cls:
            continue
        best, best_iou = -1, threshold
        for i, g in enumerate(gts):
            v = iou(b, g)
            if not used[i] and v >= best_iou:
                best, best_iou = i, v
        if best >= 0:
            used[best] = True
        scores.append(s)
        hits.append(best >= 0)
    return scores, hits, len(gts)


def detection_ap(
    preds: list[Prediction],
    truths: list[list[tuple[int, Box]]],
    cls: int,
    threshold: float,
) -> float:
    scores: list[float] = []
    hits: list[bool] = []
    positives = 0
    for p, t in zip(preds, truths, strict=True):
        s, h, n = match(p.boxes, t, cls, threshold)
        scores += s
        hits += h
        positives += n
    return average_precision(scores, hits, positives)


def prf_at(
    preds: list[Prediction], truths: list[list[tuple[int, Box]]], cls: int, conf: float
) -> dict[str, float]:
    tp = fp = fn = 0
    for p, t in zip(preds, truths, strict=True):
        kept = [d for d in p.boxes if d[1] >= conf]
        _, hits, n = match(kept, t, cls, 0.5)
        tp += sum(hits)
        fp += len(hits) - sum(hits)
        fn += n - sum(hits)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


def auroc(scores: Sequence[float], labels: Sequence[bool]) -> float:
    s, y = np.asarray(scores, float), np.asarray(labels, bool)
    pos, neg = s[y], s[~y]
    if pos.size == 0 or neg.size == 0:
        return float("nan")
    ranks = np.argsort(
        np.argsort(np.concatenate([pos, neg]), kind="stable"), kind="stable"
    ).astype(float)
    # average ranks for ties
    allv = np.concatenate([pos, neg])
    for v in np.unique(allv):
        idx = allv == v
        ranks[idx] = ranks[idx].mean()
    return float(
        (ranks[: pos.size].sum() - pos.size * (pos.size - 1) / 2)
        / (pos.size * neg.size)
    )


def binary_ap(scores: Sequence[float], labels: Sequence[bool]) -> float:
    return average_precision(list(scores), list(labels), int(sum(labels)))


def best_f1_threshold(scores: Sequence[float], labels: Sequence[bool]) -> float:
    best, best_t = -1.0, 0.5
    for t in sorted(set(scores)):
        pred = np.asarray(scores) >= t
        y = np.asarray(labels, bool)
        tp, fp, fn = (
            int((pred & y).sum()),
            int((pred & ~y).sum()),
            int((~pred & y).sum()),
        )
        f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0.0
        if f1 > best:
            best, best_t = f1, float(t)
    return best_t


def binary_report(
    scores: Sequence[float], labels: Sequence[bool], threshold: float
) -> dict[str, Any]:
    s, y = np.asarray(scores, float), np.asarray(labels, bool)
    pred = s >= threshold
    out: dict[str, Any] = {}
    for name, pos_pred, pos_true in (("defect", pred, y), ("no_defect", ~pred, ~y)):
        tp, fp, fn = (
            int((pos_pred & pos_true).sum()),
            int((pos_pred & ~pos_true).sum()),
            int((~pos_pred & pos_true).sum()),
        )
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        out[name] = {
            "precision": p,
            "recall": r,
            "f1": 2 * p * r / (p + r) if p + r else 0.0,
            "support": int(pos_true.sum()),
        }
    out["confusion"] = {
        "true_defect": {
            "pred_defect": int((pred & y).sum()),
            "pred_no_defect": int((~pred & y).sum()),
        },
        "true_no_defect": {
            "pred_defect": int((pred & ~y).sum()),
            "pred_no_defect": int((~pred & ~y).sum()),
        },
    }
    out["auroc"] = auroc(s, y)
    out["ap_defect"] = binary_ap(s, y)
    return out


def bootstrap(n: int, fn: Callable[[np.ndarray[Any, Any]], float]) -> list[float]:
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    values = []
    for _ in range(BOOTSTRAP):
        v = fn(rng.integers(0, n, n))
        if not np.isnan(v):
            values.append(v)
    return (
        [float(np.percentile(values, 2.5)), float(np.percentile(values, 97.5))]
        if values
        else [float("nan")] * 2
    )


# --- model runners -----------------------------------------------------------------


def onnx_detector(
    model: Path, imgsz: int
) -> Callable[[np.ndarray[Any, Any]], Prediction]:
    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name

    def run(image: np.ndarray[Any, Any]) -> Prediction:
        tensor, r, left, top = letterbox(image, imgsz)
        out = session.run(None, {name: tensor})[0]
        boxes = [
            (
                c,
                s,
                (
                    (b[0] - left) / r,
                    (b[1] - top) / r,
                    (b[2] - left) / r,
                    (b[3] - top) / r,
                ),
            )
            for c, s, b in decode_detect(out, MIN_SCORE, NMS_IOU)
        ]
        return Prediction(boxes, max((s for _, s, _ in boxes), default=0.0))

    return run


def baseline_detector() -> Callable[[np.ndarray[Any, Any]], Prediction]:
    from vision_service.baseline import ThresholdPolicy, detect
    from vision_service.preprocessing import to_unit_gray

    policy = ThresholdPolicy()

    def run(image: np.ndarray[Any, Any]) -> Prediction:
        gray = to_unit_gray(image[:, :, ::-1].copy())
        h, w = gray.shape
        result = detect(gray, policy)
        boxes = [
            (
                0,
                float(c.score),
                (c.x * w, c.y * h, (c.x + c.width) * w, (c.y + c.height) * h),
            )
            for c in result.candidates
        ]
        return Prediction(boxes, float(result.image_score))

    return run


# --- tasks ------------------------------------------------------------------------------


def agnostic(
    runner: Callable[[np.ndarray[Any, Any]], Prediction],
) -> Callable[[np.ndarray[Any, Any]], Prediction]:
    def run(image: np.ndarray[Any, Any]) -> Prediction:
        p = runner(image)
        return Prediction([(0, s, b) for _, s, b in p.boxes], p.image_score)

    return run


def evaluate_detection(
    prepared: Path,
    runner: Callable[[np.ndarray[Any, Any]], Prediction],
    names: list[str],
    agnostic_truth: bool = False,
    partition: str = "FINAL_TEST",
) -> dict[str, Any]:
    cal = detection_items(prepared / "data", "val")
    fin = detection_items(*TARGETS[partition](prepared))
    if agnostic_truth:
        cal = [(n, i, [(0, b) for _, b in t]) for n, i, t in cal]
        fin = [(n, i, [(0, b) for _, b in t]) for n, i, t in fin]
    cal_pred = [runner(img) for _, img, _ in cal]
    fin_pred = [runner(img) for _, img, _ in fin]
    cal_truth = [t for *_, t in cal]
    fin_truth = [t for *_, t in fin]
    per_class: dict[str, Any] = {}
    for cls, cname in enumerate(names):
        # calibrated operating point: max F1 over candidate confidences on CALIBRATION
        grid = sorted(
            {round(s, 4) for p in cal_pred for c, s, _ in p.boxes if c == cls} | {0.25}
        )
        conf = max(grid, key=lambda t: prf_at(cal_pred, cal_truth, cls, t)["f1"])
        ap50 = detection_ap(fin_pred, fin_truth, cls, 0.5)
        # Supplementary: IoU 0.1 separates "found the defect, wrong extent" from "missed".
        ap10 = detection_ap(fin_pred, fin_truth, cls, 0.1)
        ap5095 = float(
            np.nanmean([detection_ap(fin_pred, fin_truth, cls, t) for t in IOU_GRID])
        )
        ci = bootstrap(
            len(fin),
            lambda idx, cls=cls: detection_ap(
                [fin_pred[i] for i in idx], [fin_truth[i] for i in idx], cls, 0.5
            ),
        )
        per_class[cname] = {
            "support_boxes": sum(1 for t in fin_truth for c, _ in t if c == cls),
            "ap50": ap50,
            "ap50_ci95": ci,
            "ap50_95": ap5095,
            "ap10_supplementary": ap10,
            "calibrated_conf": conf,
            "at_calibrated_conf": prf_at(fin_pred, fin_truth, cls, conf),
        }
    img_scores = [p.image_score for p in fin_pred]
    img_labels = [bool(t) for t in fin_truth]
    cal_scores = [p.image_score for p in cal_pred]
    cal_labels = [bool(t) for t in cal_truth]
    threshold = best_f1_threshold(cal_scores, cal_labels)
    image_level = binary_report(img_scores, img_labels, threshold)
    image_level["calibrated_threshold"] = threshold
    image_level["auroc_ci95"] = bootstrap(
        len(fin),
        lambda idx: auroc([img_scores[i] for i in idx], [img_labels[i] for i in idx]),
    )
    return {
        "per_class": per_class,
        "image_level": image_level,
        ("final_images" if partition == "FINAL_TEST" else "dev_images"): len(fin),
        "calibration_images": len(cal),
    }


def evaluate_classification(
    prepared: Path, model: Path, imgsz: int, partition: str = "FINAL_TEST"
) -> dict[str, Any]:
    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name

    def score(role_dir: Path) -> tuple[list[float], list[bool]]:
        scores, labels = [], []
        for label in ("defect", "no_defect"):
            for path in sorted((role_dir / label).glob("*.png")):
                image = cv2.imread(str(path), cv2.IMREAD_COLOR)
                probs = session.run(None, {name: classify_tensor(image, imgsz)})[0][0]
                scores.append(float(probs[0]))  # class 0 = defect (sorted folder names)
                labels.append(label == "defect")
        return scores, labels

    cal_s, cal_y = score(prepared / "data" / "val")
    base, role = TARGETS[partition](prepared)
    fin_s, fin_y = score(base / role)
    return classification_metrics(cal_s, cal_y, fin_s, fin_y, partition)


def classification_metrics(
    cal_s: list[float],
    cal_y: list[bool],
    fin_s: list[float],
    fin_y: list[bool],
    partition: str,
) -> dict[str, Any]:
    """Image-level metrics on the evaluated partition at the CALIBRATION max-F1 threshold."""
    threshold = best_f1_threshold(cal_s, cal_y)
    report = binary_report(fin_s, fin_y, threshold)
    report["macro_f1"] = (report["defect"]["f1"] + report["no_defect"]["f1"]) / 2
    report["calibrated_threshold"] = threshold
    report["auroc_ci95"] = bootstrap(
        len(fin_s), lambda idx: auroc([fin_s[i] for i in idx], [fin_y[i] for i in idx])
    )
    report["ap_defect_ci95"] = bootstrap(
        len(fin_s),
        lambda idx: binary_ap([fin_s[i] for i in idx], [fin_y[i] for i in idx]),
    )
    evaluated = "final_images" if partition == "FINAL_TEST" else "dev_images"
    report[evaluated], report["calibration_images"] = len(fin_s), len(cal_s)
    return report


# Evaluated partition -> (prepared base directory, role). CALIBRATION is never a
# target: it selects the operating threshold. DEV is the model-selection partition
# (CHG-105); FINAL_TEST is the sealed confirmatory partition (FBC-01).
TARGETS: dict[str, Callable[[Path], tuple[Path, str]]] = {
    "FINAL_TEST": lambda prepared: (prepared / "final_eval", "final"),
    "DEV": lambda prepared: (prepared / "data", "dev"),
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["ksdd2-detect", "sv-detect", "ksdd2-classify"])
    parser.add_argument("prepared", type=Path)
    parser.add_argument("model", help="ONNX path, or 'baseline'")
    parser.add_argument("out", type=Path)
    parser.add_argument("--imgsz", type=int, required=True)
    parser.add_argument(
        "--partition",
        choices=sorted(TARGETS),
        default="FINAL_TEST",
        help="evaluated partition; model selection uses DEV (CHG-105)",
    )
    args = parser.parse_args()
    prepared_manifest = json.loads((args.prepared / "prepare.json").read_text())
    if args.task == "ksdd2-classify":
        metrics = evaluate_classification(
            args.prepared, Path(args.model), args.imgsz, args.partition
        )
        names = ["defect", "no_defect"]
    else:
        names = (
            ["defect"] if args.task == "ksdd2-detect" else ["spot", "scratch", "ring"]
        )
        runner = (
            baseline_detector()
            if args.model == "baseline"
            else onnx_detector(Path(args.model), args.imgsz)
        )
        metrics = {}
        if args.model != "baseline" or len(names) == 1:
            metrics = evaluate_detection(
                args.prepared, runner, names, partition=args.partition
            )
        if len(names) > 1:
            # Class-agnostic localization: comparable with the single-class baseline.
            metrics["class_agnostic"] = evaluate_detection(
                args.prepared,
                agnostic(runner),
                ["defect"],
                agnostic_truth=True,
                partition=args.partition,
            )["per_class"]["defect"]
    model_id = (
        {"model": "vision-baseline-local-deviation@1.1.0"}
        if args.model == "baseline"
        else {
            "model_onnx_sha256": hashlib.sha256(
                Path(args.model).read_bytes()
            ).hexdigest()
        }
    )
    result = {
        "schema": "vision.model-evaluation/v1",
        "task": args.task,
        **model_id,
        "split": prepared_manifest["split"],
        "partition": args.partition,
        "dataset_version": prepared_manifest["dataset_version"],
        "final_test_digest": prepared_manifest["final_test_digest"],
        "classes": names,
        "threshold_selection": (
            f"max F1 on CALIBRATION, applied unchanged to {args.partition}"
        ),
        "bootstrap": {"resamples": BOOTSTRAP, "seed": BOOTSTRAP_SEED, "unit": "image"},
        "metrics": metrics,
    }
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1)[:3000])


if __name__ == "__main__":
    main()
