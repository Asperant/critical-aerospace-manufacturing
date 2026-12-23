"""OOD scoring and open-set threshold calibration (WP-VIS-004; FR-VIS-006).

Task: on ``vision-synthetic-sv@1`` the known defect classes are ``spot``, ``scratch``
and ``ring``. SV-10 ``unknown_pattern`` elements are never in TRAIN (split policy), so
they are the open-set novel class.

Per defect element (ground-truth box, so that the decision rule is measured apart
from detector localization):
- known-class confidence: score and class of the best ``vision-sv-defect-detector``
  detection overlapping the element (IoU >= ``MATCH_IOU``), 0 when none matches
  (maximum-softmax-style baseline);
- OOD score: L2 distance from the element crop's frozen ImageNet ``wide_resnet50_2``
  embedding to its nearest neighbour among TRAIN known-class element embeddings
  (``OodScorer``, exported to ONNX with the bank as a constant).

Thresholds are chosen on CALIBRATION only (Youden J between known and unknown
elements, separately for each score) and applied unchanged to FINAL_TEST through the
02 open-set rule (``vision_service.open_set.decide``). Reported: AUROC unknown-vs-known
per score with bootstrap 95 % CIs over images, the decision table, KNOWN_AS_UNKNOWN
and UNKNOWN_AS_KNOWN rates, and class accuracy of accepted known decisions.

Usage (training environment):
  ood.py fit <out dir>
  ood.py evaluate <out dir> <sv detector onnx> <out.json>
  ood.py parity <out dir> <cpp ort_infer>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnx
import onnxruntime as ort
import torch
import torchvision
from evaluate import (  # type: ignore[import-not-found]
    auroc,
    bootstrap,
    iou,
    onnx_detector,
)
from torch import nn
from torchvision.models import Wide_ResNet50_2_Weights, wide_resnet50_2
from vision_service.datasets import load_catalog
from vision_service.open_set import decide
from vision_service.splits import load_splits, require_no_final, samples_for
from vision_service.synthetic import TRAINING_CLASSES, generate

DATASETS = Path("services/vision-service/datasets")
SPLIT = "vision-synthetic-sv-split@1"
SEED = 20261207
CROP = 64
MARGIN = 0.25
MIN_SIDE = 16
FEATURE_DIM = 512
MATCH_IOU = 0.1
OPSET = 17
ATOL = 1e-3
RTOL = 1e-3
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
Element = tuple[str, str, tuple[int, int, int, int]]  # image name, class, box


def crop_tensor(
    image: np.ndarray[Any, Any], box: tuple[float, float, float, float]
) -> np.ndarray[Any, Any]:
    """Square crop around the box (MARGIN, >= MIN_SIDE), edge-replicated, CROPxCROP."""
    x0, y0, x1, y1 = box
    side = max(x1 - x0, y1 - y0, MIN_SIDE) * (1 + 2 * MARGIN)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left, top = int(round(cx - side / 2)), int(round(cy - side / 2))
    size = int(round(side))
    pad = size
    padded = cv2.copyMakeBorder(image, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    patch = padded[top + pad : top + pad + size, left + pad : left + pad + size]
    patch = cv2.resize(patch, (CROP, CROP), interpolation=cv2.INTER_LINEAR)
    rgb = patch[:, :, ::-1].astype(np.float32) / 255.0
    return np.ascontiguousarray(((rgb - MEAN) / STD).transpose(2, 0, 1)[None])


class CropFeatures(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        net = wide_resnet50_2(weights=Wide_ResNet50_2_Weights.IMAGENET1K_V1)
        self.stem = nn.Sequential(net.conv1, net.bn1, net.relu, net.maxpool, net.layer1)
        self.layer2, self.layer3 = net.layer2, net.layer3

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        f2 = self.layer2(self.stem(x))
        f3 = self.layer3(f2)
        f = torch.cat([f2.mean((2, 3)), f3.mean((2, 3))], 1)  # [N, 1536]
        return f.reshape(f.shape[0], FEATURE_DIM, -1).mean(2)


class OodScorer(nn.Module):
    def __init__(self, features: CropFeatures, bank: torch.Tensor) -> None:
        super().__init__()
        self.features = features
        self.register_buffer("bank", bank)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        f = self.features(x)  # [1, D]
        d2 = ((self.bank - f) ** 2).sum(1)  # [B]
        return d2.min().clamp_min(0).sqrt().reshape(1)


def _images() -> tuple[dict[str, Any], Any]:
    splits = load_splits(DATASETS)
    split = splits[SPLIT]
    _, versions = load_catalog(DATASETS)
    version = versions[split.dataset_version]
    assert version.generator is not None
    images = {i.name: i for i in generate(**version.generator["config"])}
    expected = {s["name"]: s["sha256"] for s in version.samples}
    for name, image in images.items():
        if image.digest != expected[name]:
            raise SystemExit(f"sample hash mismatch: {name}")
    return images, split


def _elements(images: dict[str, Any], names: list[str]) -> list[Element]:
    return [(n, e.cls, e.box) for n in names for e in images[n].elements]


def _bgr(image: Any) -> np.ndarray[Any, Any]:
    return cv2.imdecode(np.frombuffer(image.png, np.uint8), cv2.IMREAD_COLOR)


def fit(out: Path) -> None:
    torch.manual_seed(SEED)
    images, split = _images()
    train = samples_for(split, "TRAINING", "TRAIN")
    require_no_final(split, train)
    known = [e for e in _elements(images, train) if e[1] in TRAINING_CLASSES]
    features = CropFeatures().eval()
    with torch.no_grad():
        bank = torch.cat(
            [
                features(torch.from_numpy(crop_tensor(_bgr(images[n]), box)))
                for n, _, box in known
            ]
        )
    model = OodScorer(features, bank).eval()
    out.mkdir(parents=True, exist_ok=True)
    onnx_path = out / "model.onnx"
    torch.onnx.export(
        model,
        (torch.zeros(1, 3, CROP, CROP),),
        str(onnx_path),
        input_names=["crop"],
        output_names=["ood_score"],
        opset_version=OPSET,
        dynamo=False,
    )
    onnx.checker.check_model(str(onnx_path))
    torch.save({"bank": bank}, out / "bank.pt")
    record = {
        "schema": "vision.training-record/v1",
        "task": "sv-ood",
        "recipe": {
            "method": "nearest-neighbour distance of frozen crop embeddings to TRAIN known-class elements",
            "backbone": "torchvision wide_resnet50_2 IMAGENET1K_V1 (frozen)",
            "backbone_weights_url": Wide_ResNet50_2_Weights.IMAGENET1K_V1.url,
            "crop": CROP,
            "margin": MARGIN,
            "min_side": MIN_SIDE,
            "feature_dim": FEATURE_DIM,
            "seed": SEED,
            "fit_partition": "TRAIN (SV-10 excluded by the split policy)",
            "fit_elements": {
                c: sum(1 for e in known if e[1] == c) for c in TRAINING_CLASSES
            },
        },
        "split": SPLIT,
        "dataset_version": split.dataset_version,
        "final_test_digest": split.final_test_digest,
        "bank_sha256": hashlib.sha256(bank.numpy().tobytes()).hexdigest(),
        "onnx_sha256": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
        "environment": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "torchvision": torchvision.__version__,
        },
    }
    (out / "train-record.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps(record, indent=1))


def _youden(scores: list[float], positive: list[bool]) -> float:
    """Threshold t maximizing TPR - FPR for 'score >= t means positive'."""
    s, y = np.asarray(scores), np.asarray(positive, bool)
    best, best_t = -2.0, float(s.max())
    for t in np.unique(s):
        j = (s[y] >= t).mean() - (s[~y] >= t).mean()
        if j > best:
            best, best_t = j, float(t)
    return best_t


def _score_elements(
    images: dict[str, Any],
    names: list[str],
    detector: Any,
    session: ort.InferenceSession,
) -> list[dict[str, Any]]:
    rows = []
    for name in names:
        bgr = _bgr(images[name])
        dets = detector(bgr).boxes
        for cls, box in ((e.cls, e.box) for e in images[name].elements):
            matches = [(s, c) for c, s, b in dets if iou(b, box) >= MATCH_IOU]
            conf, pred = max(matches, default=(0.0, None))
            ood = float(session.run(None, {"crop": crop_tensor(bgr, box)})[0][0])
            rows.append(
                {
                    "image": name,
                    "family": images[name].family,
                    "true_class": cls,
                    "unknown": cls not in TRAINING_CLASSES,
                    "pred_class": None if pred is None else TRAINING_CLASSES[pred],
                    "class_confidence": float(conf),
                    "ood_score": ood,
                }
            )
    return rows


def evaluate(out: Path, detector_onnx: Path, result_path: Path) -> None:
    images, split = _images()
    cal_names = samples_for(split, "CALIBRATION", "CALIBRATION")
    require_no_final(split, cal_names)
    fin_names = samples_for(split, "FINAL_EVALUATION", "FINAL_TEST")
    detector = onnx_detector(detector_onnx, 256)
    session = ort.InferenceSession(
        str(out / "model.onnx"), providers=["CPUExecutionProvider"]
    )
    cal = _score_elements(images, cal_names, detector, session)
    fin = _score_elements(images, fin_names, detector, session)

    unk = [r["unknown"] for r in cal]
    anomaly_high = _youden([r["ood_score"] for r in cal], unk)
    confidence_high = _youden(
        [r["class_confidence"] for r in cal], [not u for u in unk]
    )
    for r in fin:
        r["decision"] = decide(
            r["class_confidence"] if r["pred_class"] else None,
            r["ood_score"],
            confidence_high=confidence_high,
            anomaly_high=anomaly_high,
        )

    def by_image(score: str, flip: bool) -> list[float]:
        groups: dict[str, list[int]] = {}
        for i, r in enumerate(fin):
            groups.setdefault(r["image"], []).append(i)
        keys = sorted(groups)
        sign = -1.0 if flip else 1.0

        def stat(idx: np.ndarray[Any, Any]) -> float:
            rows = [fin[i] for k in idx for i in groups[keys[k]]]
            return auroc([sign * r[score] for r in rows], [r["unknown"] for r in rows])

        return bootstrap(len(keys), stat)

    y = [r["unknown"] for r in fin]
    combined_cal = [
        (r["ood_score"] / anomaly_high)
        - (r["class_confidence"] / max(confidence_high, 1e-9))
        for r in fin
    ]
    decisions = [
        "KNOWN_CLASS",
        "KNOWN_CLASS_REVIEW_REQUIRED",
        "UNKNOWN_REVIEW_REQUIRED",
        "LOW_CONFIDENCE_REVIEW",
    ]
    table = {
        group: {
            d: sum(1 for r in fin if r["unknown"] == is_unknown and r["decision"] == d)
            for d in decisions
        }
        for group, is_unknown in (("known", False), ("unknown", True))
    }
    n_known, n_unknown = sum(not v for v in y), sum(y)
    accepted = [r for r in fin if r["decision"] == "KNOWN_CLASS" and not r["unknown"]]
    result = {
        "schema": "vision.model-evaluation/v1",
        "task": "sv-ood",
        "model_onnx_sha256": hashlib.sha256(
            (out / "model.onnx").read_bytes()
        ).hexdigest(),
        "detector_onnx_sha256": hashlib.sha256(detector_onnx.read_bytes()).hexdigest(),
        "split": SPLIT,
        "dataset_version": split.dataset_version,
        "final_test_digest": split.final_test_digest,
        "classes": ["unknown"],
        "threshold_selection": "Youden J on CALIBRATION elements (known vs SV-10 unknown), per score; applied unchanged to FINAL_TEST",
        "thresholds": {
            "anomaly_high": anomaly_high,
            "confidence_high": confidence_high,
        },
        "elements": {
            "calibration": {"known": sum(not u for u in unk), "unknown": sum(unk)},
            "final": {"known": n_known, "unknown": n_unknown},
        },
        "auroc_unknown_vs_known": {
            "ood_score": auroc([r["ood_score"] for r in fin], y),
            "ood_score_ci95": by_image("ood_score", False),
            "msp_baseline": auroc([-r["class_confidence"] for r in fin], y),
            "msp_baseline_ci95": by_image("class_confidence", True),
            "combined_normalized": auroc(combined_cal, y),
        },
        "decision_table": table,
        "known_as_unknown_rate": table["known"]["UNKNOWN_REVIEW_REQUIRED"]
        / max(n_known, 1),
        "unknown_as_known_rate": table["unknown"]["KNOWN_CLASS"] / max(n_unknown, 1),
        "unknown_routed_to_review_rate": 1
        - table["unknown"]["KNOWN_CLASS"] / max(n_unknown, 1),
        "accepted_known_class_accuracy": (
            sum(r["pred_class"] == r["true_class"] for r in accepted) / len(accepted)
            if accepted
            else None
        ),
        "accepted_known": len(accepted),
        "match_iou": MATCH_IOU,
        "element_source": "ground-truth element boxes of the generator (decision rule measured apart from localization)",
        "rows": fin,
    }
    result_path.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=1))


def parity(out: Path, cpp_binary: Path, n: int = 50) -> None:
    images, split = _images()
    names = samples_for(split, "FINAL_EVALUATION", "FINAL_TEST")
    elements = _elements(images, names)
    picked = elements[:: max(1, len(elements) // n)][:n]
    onnx_path = out / "model.onnx"
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    torch_model = OodScorer(CropFeatures(), torch.load(out / "bank.pt")["bank"]).eval()
    rows, failures = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for name, cls, box in picked:
            tensor = crop_tensor(_bgr(images[name]), box)
            with torch.no_grad():
                t = torch_model(torch.from_numpy(tensor)).numpy()
            o = session.run(None, {"crop": tensor})[0]
            tensor_file, out_file = Path(tmp) / "in.bin", Path(tmp) / "out.json"
            tensor.astype("<f4").tofile(tensor_file)
            subprocess.run(
                [
                    str(cpp_binary),
                    str(onnx_path),
                    str(tensor_file),
                    *map(str, tensor.shape),
                    "raw",
                    str(out_file),
                ],
                check=True,
            )
            c = np.asarray(
                json.loads(out_file.read_text())["outputs"][0]["values"], np.float32
            )
            excess = max(
                float((np.abs(t - o) - (ATOL + RTOL * np.abs(o))).max()),
                float((np.abs(c - o) - (ATOL + RTOL * np.abs(o))).max()),
            )
            rows.append(
                {
                    "image": name,
                    "class": cls,
                    "torch_vs_ort": float(np.abs(t - o).max()),
                    "ort_vs_cpp": float(np.abs(c - o).max()),
                    "score": float(o[0]),
                }
            )
            if excess > 0:
                failures.append(f"{name}/{cls}: OOD score differs beyond tolerance")
    result = {
        "schema": "vision.onnx-parity/v1",
        "task": "sv-ood",
        "onnx_sha256": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
        "weights_sha256": hashlib.sha256((out / "bank.pt").read_bytes()).hexdigest(),
        "opset": OPSET,
        "input_shape": [1, 3, CROP, CROP],
        "onnxruntime": ort.__version__,
        "cpp_binary_sha256": hashlib.sha256(cpp_binary.read_bytes()).hexdigest(),
        "tolerances": {"atol": ATOL, "rtol": RTOL},
        "images": len(rows),
        "max_torch_vs_ort": max(r["torch_vs_ort"] for r in rows),
        "max_ort_vs_cpp": max(r["ort_vs_cpp"] for r in rows),
        "verdict": "PASS" if not failures else "FAIL",
        "failures": failures,
        "rows": rows,
    }
    (out / "parity.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=1))
    if failures:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("fit")
    p.add_argument("out", type=Path)
    p = sub.add_parser("evaluate")
    p.add_argument("out", type=Path)
    p.add_argument("detector", type=Path)
    p.add_argument("result", type=Path)
    p = sub.add_parser("parity")
    p.add_argument("out", type=Path)
    p.add_argument("cpp", type=Path)
    args = parser.parse_args()
    if args.command == "fit":
        fit(args.out)
    elif args.command == "evaluate":
        evaluate(args.out, args.detector, args.result)
    else:
        parity(args.out, args.cpp)


if __name__ == "__main__":
    main()
