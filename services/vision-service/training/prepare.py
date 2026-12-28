"""Build YOLO training inputs from a sealed SplitManifest (WP-VIS-002).

Runs in the separate training environment (torch/ultralytics/opencv), not in CI.
Partitions are read only through ``vision_service.splits.samples_for``:

- ``train`` <- TRAIN (purpose TRAINING)
- ``val``   <- CALIBRATION (purpose CALIBRATION; early stopping/threshold choice)
- ``dev``   <- DEV (purpose MODEL_SELECTION), only for split versions that have a
  DEV partition (CHG-105); model, size and resolution selection reads it.
- ``final`` <- FINAL_TEST (purpose FINAL_EVALUATION), written to a separate
  directory that no training config references. For a split with DEV it is not
  written at all unless ``--with-final`` is given (FBC-01, after F3/F4).

``require_no_final`` is called on the train+val list. Every source file is checked
against its DatasetVersion sample hash before use, so a changed or substituted
image cannot enter training silently.

Tasks:
- ``ksdd2-detect``: one class ``defect``; one box per connected component of the
  upstream GT mask.
- ``ksdd2-classify``: image classes ``defect`` / ``no_defect``; images padded to a square.
- ``ksdd2-segment`` (WP-VIS-003): one class ``defect``; one polygon per external
  contour of the upstream GT mask (YOLO segmentation labels). The GT mask itself is
  copied next to the image so pixel metrics are computed against the original mask,
  not the polygon approximation.
- ``sv-detect``: synthetic classes ``spot``, ``scratch``, ``ring`` from the generator
  boxes. SV-10 (OOD) images are left out of train/val; their ``unknown_pattern``
  class is outside the training taxonomy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from vision_service.datasets import load_catalog
from vision_service.public_import import pair_digest
from vision_service.splits import (
    SplitManifest,
    load_splits,
    require_no_final,
    samples_for,
)
from vision_service.synthetic import OOD_FAMILIES, TRAINING_CLASSES, generate

ROLES = (("train", "TRAINING", "TRAIN"), ("val", "CALIBRATION", "CALIBRATION"))
MIN_COMPONENT_PX = 4


PAD_VALUE = 114


def pad_square(image: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Centre the image on a PAD_VALUE square canvas (no resampling)."""
    height, width = image.shape[:2]
    side = max(height, width)
    canvas = np.full((side, side, image.shape[2]), PAD_VALUE, dtype=image.dtype)
    top, left = (side - height) // 2, (side - width) // 2
    canvas[top : top + height, left : left + width] = image
    return canvas


def _boxes_from_mask(mask: np.ndarray[Any, Any]) -> list[tuple[int, int, int, int]]:
    count, _, stats, _ = cv2.connectedComponentsWithStats(
        (mask > 0).astype(np.uint8), 8
    )
    boxes = []
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if area >= MIN_COMPONENT_PX:
            boxes.append((x, y, x + w, y + h))
    return boxes


def _yolo_line(
    cls: int, box: tuple[int, int, int, int], width: int, height: int
) -> str:
    x0, y0, x1, y1 = box
    return (
        f"{cls} {(x0 + x1) / 2 / width:.6f} {(y0 + y1) / 2 / height:.6f} "
        f"{(x1 - x0) / width:.6f} {(y1 - y0) / height:.6f}"
    )


def _polygons_from_mask(mask: np.ndarray[Any, Any]) -> list[np.ndarray[Any, Any]]:
    contours, _ = cv2.findContours(
        (mask > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    return [
        c.reshape(-1, 2)
        for c in contours
        if cv2.contourArea(c) >= MIN_COMPONENT_PX and len(c) >= 3
    ]


def _yolo_polygon(polygon: np.ndarray[Any, Any], width: int, height: int) -> str:
    points = " ".join(f"{x / width:.6f} {y / height:.6f}" for x, y in polygon)
    return f"0 {points}"


def _roles(split: SplitManifest, with_final: bool) -> dict[str, tuple[str, ...]]:
    """Partition members per output role; FINAL_TEST only when it may be written."""
    roles = {role: samples_for(split, purpose, part) for role, purpose, part in ROLES}
    if split.members("DEV"):
        roles["dev"] = samples_for(split, "MODEL_SELECTION", "DEV")
    require_no_final(split, [m for names in roles.values() for m in names])
    if with_final or not split.members("DEV"):
        roles["final"] = samples_for(split, "FINAL_EVALUATION", "FINAL_TEST")
    return roles


def _data_yaml(out: Path, roles: dict[str, tuple[str, ...]], names: str) -> None:
    dev = "test: images/dev\n" if "dev" in roles else ""
    (out / "data.yaml").write_text(
        f"path: {out / 'data'}\ntrain: images/train\nval: images/val\n{dev}names:\n{names}"
    )


def prepare_ksdd2(
    root: Path,
    split_key: str,
    source: Path,
    out: Path,
    task: str,
    with_final: bool = False,
) -> dict[str, Any]:
    splits = load_splits(root)
    split = splits[split_key]
    _, versions = load_catalog(root)
    hashes = {s["name"]: s["sha256"] for s in versions[split.dataset_version].samples}
    labels = {s["name"]: s["label"] for s in versions[split.dataset_version].samples}
    roles = _roles(split, with_final)
    counts: dict[str, dict[str, int]] = {}
    for role, names in roles.items():
        base = out / ("final_eval" if role == "final" else "data")
        counts[role] = {"images": 0, "boxes": 0}
        for name in names:
            split_dir, stem = name.split("/", 1)
            image_path = source / split_dir / f"{stem}.png"
            mask_path = source / split_dir / f"{stem}_GT.png"
            image_bytes, mask_bytes = image_path.read_bytes(), mask_path.read_bytes()
            if pair_digest(image_bytes, mask_bytes) != hashes[name]:
                raise SystemExit(f"sample hash mismatch: {name}")
            flat = name.replace("/", "_")
            if task == "ksdd2-classify":
                dest = base / role / labels[name] / f"{flat}.png"
                dest.parent.mkdir(parents=True, exist_ok=True)
                # Ultralytics classification resizes the short side and centre-crops;
                # on ~230x630 images that would cut off defects at both ends, so the
                # image is padded to a square first (see pad_square).
                image = cv2.imdecode(
                    np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR
                )
                ok, encoded = cv2.imencode(".png", pad_square(image))
                assert ok
                dest.write_bytes(encoded.tobytes())
            else:
                mask = cv2.imdecode(
                    np.frombuffer(mask_bytes, np.uint8), cv2.IMREAD_GRAYSCALE
                )
                height, width = mask.shape
                (base / "images" / role).mkdir(parents=True, exist_ok=True)
                (base / "labels" / role).mkdir(parents=True, exist_ok=True)
                (base / "images" / role / f"{flat}.png").write_bytes(image_bytes)
                if task == "ksdd2-segment":
                    polygons = _polygons_from_mask(mask)
                    lines = [_yolo_polygon(p, width, height) for p in polygons]
                    (base / "masks" / role).mkdir(parents=True, exist_ok=True)
                    (base / "masks" / role / f"{flat}.png").write_bytes(mask_bytes)
                else:
                    lines = [
                        _yolo_line(0, b, width, height) for b in _boxes_from_mask(mask)
                    ]
                (base / "labels" / role / f"{flat}.txt").write_text(
                    "".join(line + "\n" for line in lines)
                )
                counts[role]["boxes"] += len(lines)
            counts[role]["images"] += 1
    if task in ("ksdd2-detect", "ksdd2-segment"):
        _data_yaml(out, roles, "  0: defect\n")
    return {
        "task": task,
        "split": split_key,
        "dataset_version": split.dataset_version,
        "final_test_digest": split.final_test_digest,
        "counts": counts,
    }


def prepare_sv(
    root: Path, split_key: str, out: Path, with_final: bool = False
) -> dict[str, Any]:
    splits = load_splits(root)
    split = splits[split_key]
    _, versions = load_catalog(root)
    version = versions[split.dataset_version]
    assert version.generator is not None
    images = {i.name: i for i in generate(**version.generator["config"])}
    expected = {s["name"]: s["sha256"] for s in version.samples}
    roles = _roles(split, with_final)
    counts: dict[str, dict[str, int]] = {}
    for role, names in roles.items():
        base = out / ("final_eval" if role == "final" else "data")
        counts[role] = {"images": 0, "boxes": 0, "ood_skipped": 0}
        for name in names:
            image = images[name]
            if image.digest != expected[name]:
                raise SystemExit(f"sample hash mismatch: {name}")
            if role != "final" and image.family in OOD_FAMILIES:
                counts[role]["ood_skipped"] += 1
                continue
            size = image.mask.shape[0]
            (base / "images" / role).mkdir(parents=True, exist_ok=True)
            (base / "labels" / role).mkdir(parents=True, exist_ok=True)
            (base / "images" / role / f"{name}.png").write_bytes(image.png)
            lines = [
                _yolo_line(TRAINING_CLASSES.index(e.cls), e.box, size, size)
                for e in image.elements
                if e.cls in TRAINING_CLASSES
            ]
            (base / "labels" / role / f"{name}.txt").write_text(
                "".join(line + "\n" for line in lines)
            )
            counts[role]["images"] += 1
            counts[role]["boxes"] += len(lines)
        if role == "final":
            (base / "families.json").write_text(
                json.dumps({n: images[n].family for n in names}, indent=0)
            )
    names = "".join(f"  {i}: {c}\n" for i, c in enumerate(TRAINING_CLASSES))
    _data_yaml(out, roles, names)
    return {
        "task": "sv-detect",
        "split": split_key,
        "dataset_version": split.dataset_version,
        "final_test_digest": split.final_test_digest,
        "counts": counts,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "task", choices=["ksdd2-detect", "ksdd2-segment", "ksdd2-classify", "sv-detect"]
    )
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--datasets-root", type=Path, default=Path("services/vision-service/datasets")
    )
    parser.add_argument("--source", type=Path, help="extracted KolektorSDD2 directory")
    parser.add_argument(
        "--split",
        help="SplitManifest key (default: version 1 of the task's split, as released)",
    )
    parser.add_argument(
        "--with-final",
        action="store_true",
        help="also write FINAL_TEST for a split with DEV (FBC-01 only, after F3/F4)",
    )
    args = parser.parse_args()
    if args.out.exists():
        shutil.rmtree(args.out)
    args.out.mkdir(parents=True)
    if args.task == "sv-detect":
        result = prepare_sv(
            args.datasets_root,
            args.split or "vision-synthetic-sv-split@1",
            args.out,
            args.with_final,
        )
    else:
        result = prepare_ksdd2(
            args.datasets_root,
            args.split or "kolektorsdd2-official@1",
            args.source,
            args.out,
            args.task,
            args.with_final,
        )
    manifest = json.dumps(result, indent=1, sort_keys=True)
    (args.out / "prepare.json").write_text(manifest + "\n")
    print(manifest)
    print("prepare sha256", hashlib.sha256(manifest.encode()).hexdigest())


if __name__ == "__main__":
    main()
