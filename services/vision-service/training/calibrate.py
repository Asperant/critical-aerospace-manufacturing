"""Confidence calibration of a detector's class confidence (WP-VIS-005; FR-VIS-008).

Model: ``vision-sv-defect-detector@1.0.0`` on ``vision-synthetic-sv-split@1``.

A detection (score >= ``FLOOR``) is *correct* when it is the highest-scoring
detection matched to a still-unmatched ground-truth element of the same class with
IoU >= ``MATCH_IOU`` (greedy by score). Everything else is incorrect: duplicates,
background and wrong-class detections, and any detection on an SV-10
``unknown_pattern`` element, which has no known class.

Calibration: Platt scaling on the logit of the raw score,
``p = sigmoid(a * logit(s) + b)``, fitted by Newton/IRLS on CALIBRATION detections
only. Applied unchanged to FINAL_TEST. Reported before and after, with 95 %
percentile bootstrap intervals over images: expected calibration error (15
equal-width bins), Brier score and negative log-likelihood, plus reliability bins.
Discrimination (AUROC) is unchanged by a monotone map and is reported once.

Usage (training environment, repository root):
  calibrate.py <sv detector onnx> <out report.json>
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from evaluate import auroc, iou, onnx_detector  # type: ignore[import-not-found]
from ood import _bgr, _images  # type: ignore[import-not-found]
from vision_service.calibration import METHOD, apply_platt, fit_platt
from vision_service.splits import samples_for
from vision_service.synthetic import TRAINING_CLASSES

IMGSZ = 256
FLOOR = 0.05
MATCH_IOU = 0.5
BINS = 15
BOOTSTRAP = 1000
BOOTSTRAP_SEED = 20261207
EPS = 1e-6


def _detections(
    names: list[str], images: dict[str, Any], detector: Any
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, name in enumerate(names):
        elements = [(e.cls, e.box) for e in images[name].elements]
        used: set[int] = set()
        dets = sorted(detector(_bgr(images[name])).boxes, key=lambda d: -d[1])
        for cls, score, box in dets:
            if score < FLOOR:
                continue
            label = TRAINING_CLASSES[cls]
            best, best_iou = None, MATCH_IOU
            for k, (true_cls, true_box) in enumerate(elements):
                overlap = iou(box, true_box)
                if k not in used and true_cls == label and overlap >= best_iou:
                    best, best_iou = k, overlap
            if best is not None:
                used.add(best)
            rows.append(
                {
                    "image": index,
                    "class": label,
                    "score": float(score),
                    "correct": best is not None,
                }
            )
    return rows


def ece(p: np.ndarray[Any, Any], y: np.ndarray[Any, Any]) -> float:
    edges = np.linspace(0, 1, BINS + 1)
    total = 0.0
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        inside = (p > lo) & (p <= hi) if lo > 0 else (p >= lo) & (p <= hi)
        if inside.any():
            total += inside.mean() * abs(p[inside].mean() - y[inside].mean())
    return float(total)


def brier(p: np.ndarray[Any, Any], y: np.ndarray[Any, Any]) -> float:
    return float(np.mean((p - y) ** 2))


def nll(p: np.ndarray[Any, Any], y: np.ndarray[Any, Any]) -> float:
    q = np.clip(p, EPS, 1 - EPS)
    return float(-np.mean(y * np.log(q) + (1 - y) * np.log(1 - q)))


def reliability(
    p: np.ndarray[Any, Any], y: np.ndarray[Any, Any]
) -> list[dict[str, Any]]:
    edges = np.linspace(0, 1, BINS + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        inside = (p > lo) & (p <= hi) if lo > 0 else (p >= lo) & (p <= hi)
        if inside.any():
            out.append(
                {
                    "bin": [round(float(lo), 4), round(float(hi), 4)],
                    "n": int(inside.sum()),
                    "mean_confidence": float(p[inside].mean()),
                    "accuracy": float(y[inside].mean()),
                }
            )
    return out


def _metrics(
    rows: list[dict[str, Any]], p: np.ndarray[Any, Any], n_images: int
) -> dict[str, Any]:
    y = np.array([r["correct"] for r in rows], float)
    image = np.array([r["image"] for r in rows])
    by_image = [np.flatnonzero(image == i) for i in range(n_images)]
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    samples: dict[str, list[float]] = {"ece": [], "brier": [], "nll": []}
    for _ in range(BOOTSTRAP):
        pick = np.concatenate(
            [by_image[i] for i in rng.integers(0, n_images, n_images)]
        )
        if pick.size == 0:
            continue
        samples["ece"].append(ece(p[pick], y[pick]))
        samples["brier"].append(brier(p[pick], y[pick]))
        samples["nll"].append(nll(p[pick], y[pick]))

    def ci(name: str) -> list[float]:
        return [
            float(np.percentile(samples[name], 2.5)),
            float(np.percentile(samples[name], 97.5)),
        ]

    return {
        "ece": ece(p, y),
        "ece_ci95": ci("ece"),
        "brier": brier(p, y),
        "brier_ci95": ci("brier"),
        "nll": nll(p, y),
        "nll_ci95": ci("nll"),
        "mean_confidence": float(p.mean()),
        "accuracy": float(y.mean()),
        "reliability": reliability(p, y),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("detector", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    images, split = _images()
    detector = onnx_detector(args.detector, IMGSZ)
    cal_names = samples_for(split, "CALIBRATION", "CALIBRATION")
    fin_names = samples_for(split, "FINAL_EVALUATION", "FINAL_TEST")
    cal = _detections(cal_names, images, detector)
    fin = _detections(fin_names, images, detector)

    s_cal = np.array([r["score"] for r in cal])
    y_cal = np.array([r["correct"] for r in cal], float)
    a, b = fit_platt(s_cal.tolist(), y_cal.tolist())
    s_fin = np.array([r["score"] for r in fin])
    y_fin = np.array([r["correct"] for r in fin], bool)
    p_fin = np.array([apply_platt(float(s), a, b) for s in s_fin])

    report = {
        "schema": "vision.model-evaluation/v1",
        "task": "sv-confidence-calibration",
        "model_onnx_sha256": hashlib.sha256(args.detector.read_bytes()).hexdigest(),
        "split": split.key,
        "dataset_version": split.dataset_version,
        "final_test_digest": split.final_test_digest,
        "method": METHOD,
        "parameters": {"a": a, "b": b},
        "fit_partition": "CALIBRATION",
        "detection_rule": {
            "imgsz": IMGSZ,
            "score_floor": FLOOR,
            "match_iou": MATCH_IOU,
            "correct": "greedy same-class match to an unmatched GT element; SV-10 matches are incorrect",
        },
        "detections": {
            "calibration": {
                "n": len(cal),
                "correct": int(y_cal.sum()),
                "images": len(cal_names),
            },
            "final": {
                "n": len(fin),
                "correct": int(y_fin.sum()),
                "images": len(fin_names),
            },
        },
        "final_auroc_correct_vs_incorrect": auroc(s_fin.tolist(), y_fin.tolist()),
        "final_uncalibrated": _metrics(fin, s_fin, len(fin_names)),
        "final_calibrated": _metrics(fin, p_fin, len(fin_names)),
        "calibration_fit": _metrics(
            cal,
            np.array([apply_platt(float(s), a, b) for s in s_cal]),
            len(cal_names),
        ),
        "bootstrap": {"resamples": BOOTSTRAP, "seed": BOOTSTRAP_SEED, "unit": "image"},
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({k: report[k] for k in ("parameters", "detections")}, indent=1))
    for key in ("final_uncalibrated", "final_calibrated"):
        m = report[key]
        print(key, {k: m[k] for k in ("ece", "ece_ci95", "brier", "nll")})


if __name__ == "__main__":
    main()
