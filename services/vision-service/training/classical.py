"""Classical and sanity baselines of the WP-VDATA-005 campaign (CHG-105).

    classical.py <method> <prepared> <runs dir> --seed S --name NAME
                 [--track --campaign vdata005 --row ROW]

Methods (01 Vision baseline ladder):
- ``prior``    VIS-CLS-B0: the TRAIN defect prior as a constant score (``ksdd2-classify``).
- ``features`` VIS-CLS-B1: OpenCV engineered features + gradient-boosted trees
  (scikit-learn ``HistGradientBoostingClassifier``, the XGBoost-class learner already
  in the training environment; no new dependency).
- ``threshold`` VIS-SEG-B0: local-deviation map, threshold and connected components
  (``ksdd2-segment``); the operating threshold is chosen on CALIBRATION by ``segment``.
- ``local-deviation`` T2-CC: the existing training-free baseline detector
  (``vision-baseline-local-deviation@1.1.0``) measured on DEV (``ksdd2-detect``).

Same partitions and metric code as the deep models: fit on TRAIN, threshold on
CALIBRATION (val), report on DEV. FINAL_TEST is not in the prepared directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from evaluate import (
    BOOTSTRAP,
    BOOTSTRAP_SEED,
    baseline_detector,
    classification_metrics,
    evaluate_detection,
)
from sklearn.ensemble import HistGradientBoostingClassifier

BOX = 15  # local-mean window (px), as in the baseline detector family
MIN_AREA = 20  # connected components smaller than this are dropped (px)


def _grey(path: Path) -> np.ndarray[Any, Any]:
    return cv2.imread(str(path), cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255.0


def deviation(grey: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    return np.abs(grey - cv2.blur(grey, (BOX, BOX), borderType=cv2.BORDER_REFLECT))


def _stats(v: np.ndarray[Any, Any]) -> list[float]:
    flat = v.ravel()
    top = np.sort(flat)[-max(1, flat.size // 100) :]
    return [
        float(flat.mean()),
        float(flat.std()),
        float(flat.max()),
        float(np.percentile(flat, 99)),
        float(top.mean()),
    ]


def features(grey: np.ndarray[Any, Any]) -> list[float]:
    """29 engineered features of one image."""
    dev = deviation(grey)
    gx = cv2.Sobel(grey, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(grey, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.sqrt(gx * gx + gy * gy)
    lap = cv2.Laplacian(grey, cv2.CV_32F)
    rows = dev.mean(1)
    out = (
        _stats(grey)
        + _stats(dev)
        + _stats(grad)
        + [float(lap.var()), float(rows.max()), float(rows.std())]
    )
    sigma = float(dev.std()) + 1e-6
    for k in (3, 5, 8):
        mask = (dev > k * sigma).astype(np.uint8)
        n, _, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        areas = st[1:, cv2.CC_STAT_AREA] if n > 1 else np.zeros(1)
        out += [float(n - 1), float(areas.max()), float((areas >= MIN_AREA).sum())]
    out += [float(np.percentile(dev, 99.9)) / sigma, float(dev.max()) / sigma]
    return out


def _cls_items(prepared: Path, role: str) -> list[tuple[Path, bool]]:
    return [
        (p, label == "defect")
        for label in ("defect", "no_defect")
        for p in sorted((prepared / "data" / role / label).glob("*.png"))
    ]


def classify(
    method: str, prepared: Path, seed: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    tr, cal, dev = (_cls_items(prepared, r) for r in ("train", "val", "dev"))
    y_tr = np.asarray([y for _, y in tr])
    if method == "prior":
        prior = float(y_tr.mean())
        cal_s, dev_s = [prior] * len(cal), [prior] * len(dev)
        info: dict[str, Any] = {"train_prior": prior}
    else:
        x_tr, x_cal, x_dev = (
            np.asarray([features(_grey(p)) for p, _ in rows]) for rows in (tr, cal, dev)
        )
        clf = HistGradientBoostingClassifier(
            max_iter=300,
            learning_rate=0.05,
            class_weight="balanced",
            early_stopping=False,
            random_state=seed,
        ).fit(x_tr, y_tr)
        cal_s = clf.predict_proba(x_cal)[:, 1].tolist()
        dev_s = clf.predict_proba(x_dev)[:, 1].tolist()
        info = {
            "features": int(x_tr.shape[1]),
            "learner": "sklearn HistGradientBoostingClassifier",
            "max_iter": 300,
            "learning_rate": 0.05,
            "class_weight": "balanced",
        }
    metrics = classification_metrics(
        cal_s, [y for _, y in cal], dev_s, [y for _, y in dev], "DEV"
    )
    return metrics, info


def threshold_runner(prepared: Path) -> tuple[Any, dict[str, Any]]:
    """Score map = local deviation scaled by the 99.9th percentile of clean TRAIN pixels."""
    data = prepared / "data"
    clean = []
    for image in sorted((data / "images" / "train").glob("*.png")):
        if not (
            cv2.imread(str(data / "masks" / "train" / image.name), cv2.IMREAD_GRAYSCALE)
            > 0
        ).any():
            clean.append(np.percentile(deviation(_grey(image)), 99.9))
    scale = float(np.median(clean)) * 4.0

    def run(image: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
        grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
        smap = np.clip(deviation(grey) / scale, 0.0, 1.0)
        n, labels, st, _ = cv2.connectedComponentsWithStats(
            (smap >= 0.25).astype(np.uint8), connectivity=8
        )
        small = np.isin(
            labels, [i for i in range(1, n) if st[i, cv2.CC_STAT_AREA] < MIN_AREA]
        )
        smap[small] = 0.0
        return smap.astype(np.float32)

    return run, {
        "scale": scale,
        "clean_train_images": len(clean),
        "min_area": MIN_AREA,
        "box": BOX,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "method", choices=["prior", "features", "threshold", "local-deviation"]
    )
    parser.add_argument("prepared", type=Path)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--track", action="store_true")
    parser.add_argument("--campaign", default="vdata005")
    parser.add_argument("--row")
    args = parser.parse_args()
    out = args.runs / args.name
    out.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((args.prepared / "prepare.json").read_text())
    task = {
        "prior": "ksdd2-classify",
        "features": "ksdd2-classify",
        "threshold": "ksdd2-segment",
        "local-deviation": "ksdd2-detect",
    }[args.method]
    params = {
        "method": args.method,
        "seed": args.seed,
        "dataset_version": manifest["dataset_version"],
        "split_manifest": manifest["split"],
        "final_test_digest": manifest["final_test_digest"],
    }
    tags = {
        "data_lane": "PUBLIC",
        "work_package": "WP-VDATA-005",
        "campaign": args.campaign,
        "trainer": "classical",
        "model_family": args.method,
    }
    if args.row:
        tags["matrix_row"] = args.row
    if args.track:
        import mlflow
        import tracking

        ctx: Any = tracking.training_run(
            f"{args.campaign}/{task}", args.name, params, tags
        )
    else:
        mlflow = None
        ctx = nullcontext(None)
    start = time.time()
    with ctx as run_id:
        if task == "ksdd2-classify":
            metrics, info = classify(args.method, args.prepared, args.seed)
            classes = ["defect", "no_defect"]
        elif task == "ksdd2-segment":
            import segment as seg

            runner, info = threshold_runner(args.prepared)
            metrics, classes = seg.evaluate(args.prepared, runner, "DEV"), ["defect"]
        else:
            metrics = evaluate_detection(
                args.prepared, baseline_detector(), ["defect"], partition="DEV"
            )
            info, classes = (
                {"model": "vision-baseline-local-deviation@1.1.0"},
                ["defect"],
            )
        report = {
            "schema": "vision.model-evaluation/v1",
            "task": task,
            "model": args.method,
            "split": manifest["split"],
            "partition": "DEV",
            "dataset_version": manifest["dataset_version"],
            "final_test_digest": manifest["final_test_digest"],
            "classes": classes,
            "threshold_selection": "max F1 on CALIBRATION, applied unchanged to DEV",
            "bootstrap": {
                "resamples": BOOTSTRAP,
                "seed": BOOTSTRAP_SEED,
                "unit": "image",
            },
            "fit": info,
            "seconds": round(time.time() - start, 1),
            "metrics": metrics,
        }
        path = out / "dev-eval.json"
        path.write_text(json.dumps(report, indent=1) + "\n")
        record = {
            "schema": "vision.training-record/v1",
            "task": task,
            "trainer": "classical",
            "params": params,
            "fit": info,
            "report_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "tracking": None
            if run_id is None
            else {
                "system": "mlflow",
                "run_id": run_id,
                "experiment": f"vision/{args.campaign}/{task}",
            },
        }
        (out / "train-record.json").write_text(json.dumps(record, indent=1) + "\n")
        if mlflow is not None:
            mlflow.log_artifact(str(out / "train-record.json"))
            mlflow.log_artifact(str(path), artifact_path="dev")
            mlflow.log_metrics(
                {f"dev.{k}"[:250]: v for k, v in tracking._numbers(report).items()}
            )
    print(json.dumps({"name": args.name, "seconds": report["seconds"]}))


if __name__ == "__main__":
    main()
