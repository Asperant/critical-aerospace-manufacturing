"""Classifier-independent anomaly path: PatchCore-style patch memory (WP-VIS-003).

FR-VIS-005 asks for anomaly detection independent of closed-set classification.
This model never sees a defect label or a defect image during fitting:

- features: ImageNet-pretrained torchvision ``wide_resnet50_2`` (frozen), layer2 and
  layer3, 3x3 local average, layer3 upsampled to the layer2 grid, concatenated
  (1536 channels) and reduced to ``FEATURE_DIM`` by averaging fixed channel groups;
- memory bank: patch features of TRAIN images whose GT mask is empty (``no_defect``),
  ``PATCHES_PER_IMAGE`` random patches per image, then a greedy k-center coreset of
  ``BANK_SIZE`` patches (random projection to ``PROJECTION_DIM`` only for selection);
- score: per patch, L2 distance to the nearest bank patch (anomaly map); image score =
  max of the map.

The exported ONNX graph contains backbone, reduction and nearest-neighbour search
(bank as a constant), so Python ORT and the C++ runtime compute the same outputs:
``score`` [1] and ``anomaly_map`` [1, 1, h, w]. Map upsampling and smoothing for the
pixel metrics are evaluation postprocessing (``pixel_map``).

Evaluation: image threshold by max F1 on CALIBRATION, applied unchanged to
FINAL_TEST; image AUROC/AP with bootstrap 95 % intervals; pixel AUROC and pixel AP
over FINAL_TEST on a stride-``PIXEL_STRIDE`` grid of the original resolution.

Usage (training environment):
  anomaly.py fit <prepared ksdd2-segment dir> <out dir>
  anomaly.py evaluate <prepared dir> <model.onnx> <out.json>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnx
import onnxruntime as ort
import torch
import torch.nn.functional as F
import torchvision
from evaluate import (  # type: ignore[import-not-found]
    auroc,
    best_f1_threshold,
    binary_ap,
    binary_report,
    bootstrap,
)
from torch import nn
from torchvision.models import Wide_ResNet50_2_Weights, wide_resnet50_2

SEED = 20261207
INPUT_HW = (640, 224)  # KolektorSDD2 images are ~640x230 (H x W)
FEATURE_DIM = 512
PATCHES_PER_IMAGE = 400
BANK_SIZE = 16384
PROJECTION_DIM = 128
OPSET = 17
PIXEL_STRIDE = 2
SMOOTH_SIGMA = 4.0
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)


def tensor_for(image_bgr: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """BGR uint8 image -> [1, 3, H, W] float32, resized to INPUT_HW, ImageNet-normalized."""
    height, width = INPUT_HW
    resized = cv2.resize(image_bgr, (width, height), interpolation=cv2.INTER_LINEAR)
    rgb = resized[:, :, ::-1].astype(np.float32) / 255.0
    return np.ascontiguousarray(((rgb - MEAN) / STD).transpose(2, 0, 1)[None])


class PatchFeatures(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        net = wide_resnet50_2(weights=Wide_ResNet50_2_Weights.IMAGENET1K_V1)
        self.stem = nn.Sequential(net.conv1, net.bn1, net.relu, net.maxpool, net.layer1)
        self.layer2, self.layer3 = net.layer2, net.layer3

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """[N, 3, H, W] -> [N, FEATURE_DIM, H/8, W/8]."""
        f2 = self.layer2(self.stem(x))
        f3 = self.layer3(f2)
        f2 = F.avg_pool2d(f2, 3, 1, 1)
        f3 = F.avg_pool2d(f3, 3, 1, 1)
        f3 = F.interpolate(f3, size=f2.shape[-2:], mode="bilinear", align_corners=False)
        f = torch.cat([f2, f3], 1)  # 1536 channels
        n, c, h, w = f.shape
        return f.reshape(n, FEATURE_DIM, c // FEATURE_DIM, h, w).mean(2)


class PatchCore(nn.Module):
    def __init__(self, features: PatchFeatures, bank: torch.Tensor) -> None:
        super().__init__()
        self.features = features
        self.register_buffer("bank", bank)  # [B, D]
        self.register_buffer("bank_sq", (bank * bank).sum(1)[None])  # [1, B]

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        f = self.features(x)  # [1, D, h, w]
        _, d, h, w = f.shape
        p = f.reshape(d, h * w).transpose(0, 1)  # [P, D]
        d2 = (p * p).sum(1, keepdim=True) - 2 * p @ self.bank.T + self.bank_sq
        dist = d2.min(1).values.clamp_min(0).sqrt()  # [P]
        amap = dist.reshape(1, 1, h, w)
        return amap.amax(dim=(1, 2, 3)), amap


def _items(prepared: Path, role: str) -> list[tuple[str, Path, Path, bool]]:
    base = prepared / ("final_eval" if role == "final" else "data")
    items = []
    for image in sorted((base / "images" / role).glob("*.png")):
        label = (base / "labels" / role / f"{image.stem}.txt").read_text().strip()
        items.append(
            (image.stem, image, base / "masks" / role / image.name, bool(label))
        )
    return items


def greedy_coreset(features: torch.Tensor, size: int) -> torch.Tensor:
    """k-center greedy selection on a fixed random projection; returns indices."""
    gen = torch.Generator(device="cpu").manual_seed(SEED)
    proj = torch.randn(features.shape[1], PROJECTION_DIM, generator=gen).to(features)
    z = features @ proj
    selected = [0]
    dist = torch.cdist(z, z[:1]).squeeze(1)
    for _ in range(size - 1):
        nxt = int(torch.argmax(dist))
        selected.append(nxt)
        dist = torch.minimum(dist, torch.cdist(z, z[nxt : nxt + 1]).squeeze(1))
    return torch.tensor(selected)


def fit(prepared: Path, out: Path) -> None:
    torch.manual_seed(SEED)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    features = PatchFeatures().eval().to(device)
    normal = [item for item in _items(prepared, "train") if not item[3]]
    rng = np.random.default_rng(SEED)
    chunks = []
    with torch.no_grad():
        for _, image_path, _, _ in normal:
            t = torch.from_numpy(tensor_for(cv2.imread(str(image_path))))
            f = features(t.to(device))[0]
            d, h, w = f.shape
            p = f.reshape(d, h * w).T
            pick = rng.choice(h * w, size=min(PATCHES_PER_IMAGE, h * w), replace=False)
            chunks.append(p[torch.from_numpy(pick).to(device)])
        pool = torch.cat(chunks)
        index = greedy_coreset(pool, BANK_SIZE)
        bank = pool[index.to(device)].float().cpu()
    model = PatchCore(features.cpu(), bank).eval()
    out.mkdir(parents=True, exist_ok=True)
    onnx_path = out / "model.onnx"
    dummy = torch.zeros(1, 3, *INPUT_HW)
    torch.onnx.export(
        model,
        (dummy,),
        str(onnx_path),
        input_names=["images"],
        output_names=["score", "anomaly_map"],
        opset_version=OPSET,
        dynamo=False,
    )
    onnx.checker.check_model(str(onnx_path))
    torch.save({"bank": bank}, out / "bank.pt")
    weights_url = Wide_ResNet50_2_Weights.IMAGENET1K_V1.url
    record = {
        "schema": "vision.training-record/v1",
        "task": "ksdd2-anomaly",
        "recipe": {
            "method": "PatchCore-style nearest-neighbour patch memory",
            "backbone": "torchvision wide_resnet50_2 IMAGENET1K_V1 (frozen)",
            "backbone_weights_url": weights_url,
            "layers": ["layer2", "layer3"],
            "input_hw": list(INPUT_HW),
            "feature_dim": FEATURE_DIM,
            "patches_per_image": PATCHES_PER_IMAGE,
            "bank_size": BANK_SIZE,
            "projection_dim": PROJECTION_DIM,
            "seed": SEED,
            "fit_images": len(normal),
            "fit_selection": "TRAIN images with an empty GT mask; no defect image or label used",
            "pool_patches": int(pool.shape[0]),
        },
        "prepare_manifest_sha256": hashlib.sha256(
            (prepared / "prepare.json").read_bytes()
        ).hexdigest(),
        "prepare": json.loads((prepared / "prepare.json").read_text()),
        "bank_sha256": hashlib.sha256(bank.numpy().tobytes()).hexdigest(),
        "onnx_sha256": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
        "environment": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "torchvision": torchvision.__version__,
            "cuda": torch.version.cuda,
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        },
    }
    (out / "train-record.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps(record, indent=1))


def pixel_map(
    amap: np.ndarray[Any, Any], height: int, width: int
) -> np.ndarray[Any, Any]:
    """Patch-grid map -> original resolution, bilinear, Gaussian-smoothed."""
    up = cv2.resize(
        amap.astype(np.float32), (width, height), interpolation=cv2.INTER_LINEAR
    )
    return cv2.GaussianBlur(up, (0, 0), SMOOTH_SIGMA)


def fast_auroc(scores: np.ndarray[Any, Any], labels: np.ndarray[Any, Any]) -> float:
    """Rank AUROC (ties averaged) for large pixel sets."""
    order = np.argsort(scores, kind="stable")
    s = scores[order]
    ranks = np.empty(len(s), float)
    _, first, counts = np.unique(s, return_index=True, return_counts=True)
    for start, count in zip(first, counts, strict=True):
        ranks[start : start + count] = start + (count - 1) / 2
    y = labels[order]
    pos, neg = int(y.sum()), int((~y).sum())
    return float((ranks[y].sum() - pos * (pos - 1) / 2) / (pos * neg))


def fast_ap(scores: np.ndarray[Any, Any], labels: np.ndarray[Any, Any]) -> float:
    order = np.argsort(-scores, kind="stable")
    y = labels[order]
    tp = np.cumsum(y)
    precision = tp / np.arange(1, len(y) + 1)
    return float((precision * y).sum() / max(1, int(y.sum())))


def evaluate_maps(
    prepared: Path,
    runner: Any,
    partition: str = "FINAL_TEST",
) -> dict[str, Any]:
    """Image and pixel metrics of an anomaly runner on the evaluated partition.

    ``runner(image_bgr) -> (image score, anomaly map at original resolution)``. The
    image threshold is the max-F1 threshold on CALIBRATION, applied unchanged.
    """
    cal = _items(prepared, "val")
    fin = _items(prepared, "final" if partition == "FINAL_TEST" else "dev")

    def scores(
        items: list[tuple[str, Path, Path, bool]],
    ) -> tuple[list[float], np.ndarray[Any, Any], np.ndarray[Any, Any]]:
        out, px_s, px_y = [], [], []
        for _, image_path, mask_path, _ in items:
            score, full = runner(cv2.imread(str(image_path)))
            out.append(float(score))
            mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE) > 0
            px_s.append(full[::PIXEL_STRIDE, ::PIXEL_STRIDE].ravel())
            px_y.append(mask[::PIXEL_STRIDE, ::PIXEL_STRIDE].ravel())
        return out, np.concatenate(px_s), np.concatenate(px_y)

    cal_scores, _, _ = scores(cal)
    fin_scores, px_s, px_y = scores(fin)
    cal_y = [item[3] for item in cal]
    fin_y = [item[3] for item in fin]
    threshold = best_f1_threshold(cal_scores, cal_y)
    image_level = binary_report(fin_scores, fin_y, threshold)
    image_level["calibrated_threshold"] = threshold
    image_level["auroc_ci95"] = bootstrap(
        len(fin),
        lambda idx: auroc([fin_scores[i] for i in idx], [fin_y[i] for i in idx]),
    )
    image_level["ap_defect_ci95"] = bootstrap(
        len(fin),
        lambda idx: binary_ap([fin_scores[i] for i in idx], [fin_y[i] for i in idx]),
    )
    return {
        "image_level": image_level,
        "pixel_level": {
            "auroc": fast_auroc(px_s, px_y),
            "ap": fast_ap(px_s, px_y),
            "grid_stride": PIXEL_STRIDE,
            "pixels": int(px_y.size),
            "defect_pixels": int(px_y.sum()),
        },
        ("final_images" if partition == "FINAL_TEST" else "dev_images"): len(fin),
        "calibration_images": len(cal),
    }


def evaluate(prepared: Path, model: Path, out: Path) -> None:
    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])

    def runner(image: np.ndarray[Any, Any]) -> tuple[float, np.ndarray[Any, Any]]:
        score, amap = session.run(None, {"images": tensor_for(image)})
        return float(score[0]), pixel_map(amap[0, 0], *image.shape[:2])

    metrics = evaluate_maps(prepared, runner)
    image_level = metrics["image_level"]
    pixel_level = metrics["pixel_level"]
    pixel_level["map_postprocessing"] = (
        f"bilinear to original size, Gaussian sigma {SMOOTH_SIGMA}"
    )
    prepared_manifest = json.loads((prepared / "prepare.json").read_text())
    result = {
        "schema": "vision.model-evaluation/v1",
        "task": "ksdd2-anomaly",
        "model_onnx_sha256": hashlib.sha256(model.read_bytes()).hexdigest(),
        "split": prepared_manifest["split"],
        "dataset_version": prepared_manifest["dataset_version"],
        "final_test_digest": prepared_manifest["final_test_digest"],
        "classes": ["anomaly"],
        "threshold_selection": "max F1 on CALIBRATION image scores, applied unchanged to FINAL_TEST",
        "image_level": image_level,
        "pixel_level": pixel_level,
        "final_images": metrics["final_images"],
        "calibration_images": metrics["calibration_images"],
        "independence": "anomaly model fitted on defect-free TRAIN images only; no classifier output or class label is an input",
    }
    out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p_fit = sub.add_parser("fit")
    p_fit.add_argument("prepared", type=Path)
    p_fit.add_argument("out", type=Path)
    p_eval = sub.add_parser("evaluate")
    p_eval.add_argument("prepared", type=Path)
    p_eval.add_argument("model", type=Path)
    p_eval.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.command == "fit":
        fit(args.prepared, args.out)
    else:
        evaluate(args.prepared, args.model, args.out)


if __name__ == "__main__":
    main()
