"""ONNX export and PyTorch / Python-ORT / C++-ORT parity (WP-VIS-002, WP-VIS-003).

WP-VIS-003 adds ``ksdd2-segment`` (YOLO-seg: detection rows, mask coefficients and
prototypes; Python vs C++ instance masks) and ``ksdd2-anomaly`` (PatchCore-style
model exported by anomaly.py; ``weights`` is its ``bank.pt``; raw score and anomaly
map compared with a combined absolute/relative tolerance because nearest-neighbour
distances are a square root of a difference of large dot products).

1. Export the trained ``best.pt`` to ONNX (fixed input size, opset pinned).
2. For N final-evaluation images, build one preprocessed tensor each (evaluate.py
   letterbox / classify_tensor) and run it through
   - the PyTorch model (``ultralytics`` model in eval mode),
   - ONNX Runtime from Python,
   - the C++ ONNX Runtime binary (cpp/ort_infer), on the same tensor file.
3. Compare raw outputs (PyTorch vs Python ORT: max absolute difference) and the
   postprocessed results (Python ORT vs C++: same detections/classes, box and score
   differences), against fixed tolerances. The run fails on any violation.

Writes ``parity.json`` with the ONNX sha256, tolerances, per-image differences and
the pass/fail verdict.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnx
import onnxruntime as ort
import torch
from evaluate import (  # type: ignore[import-not-found]
    NMS_IOU,
    classify_tensor,
    decode_detect,
    letterbox,
)
from segment import decode_segment  # type: ignore[import-not-found]
from ultralytics import YOLO

OPSET = 17
# PyTorch fp32 vs ORT fp32 on the same tensor. Detection rows 0-3 are box
# coordinates in input pixels (0..imgsz), rows 4+ are class scores in [0, 1], so
# they get separate absolute tolerances. Run 1 used one 1e-3 tolerance for both and
# failed only on pixel-scale box values (max 2.9e-3 px); that record is kept.
RAW_SCORE_ATOL = 1e-4
RAW_BOX_ATOL_PX = 1e-2
BOX_ATOL = 1e-2  # pixels, Python vs C++ postprocessing of the same ORT output
SCORE_ATOL = 1e-5
# Low confidence so that parity exercises many candidates and NMS, not only the
# few boxes that survive the operating threshold.
CONF = 0.01
# WP-VIS-003, fixed before the first segmentation/anomaly parity run.
RAW_COEF_ATOL = 1e-3  # mask coefficients and prototypes (unbounded, O(1-10))
MASK_MISMATCH_MAX_FRACTION = 1e-4  # union-mask pixels that differ, Python vs C++
ANOMALY_ATOL = 1e-3
ANOMALY_RTOL = 1e-3


def _unrle(runs: list[int], size: int) -> np.ndarray[Any, Any]:
    out = np.zeros(size, bool)
    pos, value = 0, False
    for run in runs:
        out[pos : pos + run] = value
        pos += run
        value = not value
    return out


def _anomaly_parity(args: argparse.Namespace) -> None:
    from anomaly import (  # type: ignore[import-not-found]
        PatchCore,
        PatchFeatures,
        tensor_for,
    )

    onnx_path: Path = args.onnx_out
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    bank = torch.load(args.weights)["bank"]
    torch_model = PatchCore(PatchFeatures(), bank).eval()
    _, base, role = parity_source(args.prepared)
    paths = sorted((base / "images" / role).glob("*.png"))
    labels = base / "labels" / role
    positive = [p for p in paths if (labels / f"{p.stem}.txt").read_text().strip()]
    negative = [p for p in paths if p not in set(positive)]
    half = args.images // 2

    def spread(items: list[Path], n: int) -> list[Path]:
        return items[:: max(1, len(items) // n)][:n]

    rows: list[dict[str, Any]] = []
    failures: list[str] = []

    def excess(a: np.ndarray[Any, Any], b: np.ndarray[Any, Any]) -> float:
        return float((np.abs(a - b) - (ANOMALY_ATOL + ANOMALY_RTOL * np.abs(b))).max())

    with tempfile.TemporaryDirectory() as tmp:
        for path in spread(positive, half) + spread(negative, args.images - half):
            tensor = tensor_for(cv2.imread(str(path), cv2.IMREAD_COLOR))
            with torch.no_grad():
                t_score, t_map = (
                    v.numpy() for v in torch_model(torch.from_numpy(tensor))
                )
            o_score, o_map = session.run(None, {"images": tensor})
            tensor_file, out_file = Path(tmp) / "in.bin", Path(tmp) / "out.json"
            tensor.astype("<f4").tofile(tensor_file)
            subprocess.run(
                [
                    str(args.cpp_binary),
                    str(onnx_path),
                    str(tensor_file),
                    *map(str, tensor.shape),
                    "raw",
                    str(out_file),
                ],
                check=True,
            )
            cpp = json.loads(out_file.read_text())["outputs"]
            c_score = np.asarray(cpp[0]["values"], np.float32).reshape(o_score.shape)
            c_map = np.asarray(cpp[1]["values"], np.float32).reshape(o_map.shape)
            row = {
                "image": path.name,
                "torch_vs_ort_score_abs_diff": float(np.abs(t_score - o_score).max()),
                "torch_vs_ort_map_max_abs_diff": float(np.abs(t_map - o_map).max()),
                "ort_vs_cpp_score_abs_diff": float(np.abs(o_score - c_score).max()),
                "ort_vs_cpp_map_max_abs_diff": float(np.abs(o_map - c_map).max()),
                "score": float(o_score[0]),
            }
            worst = max(
                excess(t_score, o_score),
                excess(t_map, o_map),
                excess(c_score, o_score),
                excess(c_map, o_map),
            )
            row["max_tolerance_excess"] = worst
            if worst > 0:
                failures.append(f"{path.name}: anomaly outputs differ beyond tolerance")
            rows.append(row)
    result = {
        "schema": "vision.onnx-parity/v1",
        "task": args.task,
        "onnx_sha256": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
        "weights_sha256": hashlib.sha256(args.weights.read_bytes()).hexdigest(),
        "opset": OPSET,
        "input_shape": list(tensor.shape),
        "onnxruntime": ort.__version__,
        "cpp_binary_sha256": hashlib.sha256(args.cpp_binary.read_bytes()).hexdigest(),
        "tolerances": {"anomaly_atol": ANOMALY_ATOL, "anomaly_rtol": ANOMALY_RTOL},
        "images": len(rows),
        "max_torch_vs_ort_map_diff": max(
            r["torch_vs_ort_map_max_abs_diff"] for r in rows
        ),
        "max_ort_vs_cpp_map_diff": max(r["ort_vs_cpp_map_max_abs_diff"] for r in rows),
        "verdict": "PASS" if not failures else "FAIL",
        "failures": failures,
        "rows": rows,
    }
    (onnx_path.parent / "parity.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=1))
    if failures:
        raise SystemExit(1)


def parity_source(prepared: Path) -> tuple[str, Path, str]:
    """(partition, base directory, role) of the parity images.

    A prepared directory with a DEV partition (CHG-105) uses DEV and never reads
    FINAL_TEST; the released version-1 directories keep their FINAL_TEST images.
    """
    if (prepared / "data" / "images" / "dev").is_dir() or (
        prepared / "data" / "dev"
    ).is_dir():
        return "DEV", prepared / "data", "dev"
    return "FINAL_TEST", prepared / "final_eval", "final"


def export(weights: Path, imgsz: int, out: Path) -> Path:
    model = YOLO(str(weights))
    produced = Path(
        model.export(
            format="onnx", imgsz=imgsz, opset=OPSET, simplify=True, dynamic=False
        )
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(produced, out)
    onnx.checker.check_model(str(out))
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "task",
        choices=[
            "ksdd2-detect",
            "ksdd2-segment",
            "sv-detect",
            "ksdd2-classify",
            "ksdd2-anomaly",
        ],
    )
    parser.add_argument("weights", type=Path)
    parser.add_argument("prepared", type=Path)
    parser.add_argument("onnx_out", type=Path)
    parser.add_argument("cpp_binary", type=Path)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--images", type=int, default=50)
    args = parser.parse_args()
    if args.task == "ksdd2-anomaly":
        _anomaly_parity(args)
        return
    segment = args.task == "ksdd2-segment"

    onnx_path = export(args.weights, args.imgsz, args.onnx_out)
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name
    torch_model = YOLO(str(args.weights)).model.float().eval()

    classify = args.task == "ksdd2-classify"
    partition, base, role = parity_source(args.prepared)
    if classify:
        paths = sorted((base / role).glob("*/*.png"))
    else:
        paths = sorted((base / "images" / role).glob("*.png"))
    # Deterministic, stratified: half images with a ground-truth defect, half without.
    if classify:
        positive = [p for p in paths if p.parent.name == "defect"]
    else:
        labels = base / "labels" / role
        positive = [p for p in paths if (labels / f"{p.stem}.txt").read_text().strip()]
    negative = [p for p in paths if p not in set(positive)]
    half = args.images // 2

    def spread(items: list[Path], n: int) -> list[Path]:
        return items[:: max(1, len(items) // n)][:n]

    paths = spread(positive, half) + spread(negative, args.images - half)

    rows: list[dict[str, Any]] = []
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        for path in paths:
            image = cv2.imread(str(path), cv2.IMREAD_COLOR)
            tensor = (
                classify_tensor(image, args.imgsz)
                if classify
                else letterbox(image, args.imgsz)[0]
            )
            with torch.no_grad():
                t_out = torch_model(torch.from_numpy(tensor))
            if segment:
                (t_det, t_proto), _ = t_out
                t_raw, t_proto = t_det.numpy(), t_proto.numpy()
                o_raw, o_proto = session.run(None, {input_name: tensor})
            else:
                t_raw = (t_out[0] if isinstance(t_out, list | tuple) else t_out).numpy()
                o_raw = session.run(None, {input_name: tensor})[0]
            diff = np.abs(t_raw - o_raw)
            coef_diff = 0.0
            if classify:
                raw_diff, box_raw_diff = float(diff.max()), 0.0
            elif segment:
                nm = o_proto.shape[1]
                raw_diff = float(diff[:, 4:-nm].max())
                box_raw_diff = float(diff[:, :4].max())
                coef_diff = max(
                    float(diff[:, -nm:].max()), float(np.abs(t_proto - o_proto).max())
                )
            else:
                raw_diff, box_raw_diff = (
                    float(diff[:, 4:].max()),
                    float(diff[:, :4].max()),
                )
            tensor_file = Path(tmp) / "in.bin"
            out_file = Path(tmp) / "out.json"
            tensor.astype("<f4").tofile(tensor_file)
            mode = "classify" if classify else "segment" if segment else "detect"
            cmd = [
                str(args.cpp_binary),
                str(onnx_path),
                str(tensor_file),
                *map(str, tensor.shape),
                mode,
                str(out_file),
                str(CONF),
                str(NMS_IOU),
            ]
            subprocess.run(cmd, check=True)
            cpp = json.loads(out_file.read_text())
            row: dict[str, Any] = {
                "image": path.name,
                "raw_max_abs_diff_torch_vs_ort": raw_diff,
                "raw_box_max_abs_diff_px": box_raw_diff,
            }
            if segment:
                row["raw_coef_proto_max_abs_diff"] = coef_diff
            if (
                raw_diff > RAW_SCORE_ATOL
                or box_raw_diff > RAW_BOX_ATOL_PX
                or coef_diff > RAW_COEF_ATOL
            ):
                failures.append(
                    f"{path.name}: raw diff score {raw_diff:.2e} box {box_raw_diff:.2e}"
                )
            if classify:
                py = o_raw[0].tolist()
                diff = float(
                    np.abs(np.asarray(py) - np.asarray(cpp["probabilities"])).max()
                )
                row.update(
                    py_vs_cpp_prob_max_abs_diff=diff,
                    same_argmax=int(np.argmax(py))
                    == int(np.argmax(cpp["probabilities"])),
                )
                if diff > SCORE_ATOL or not row["same_argmax"]:
                    failures.append(f"{path.name}: classify python/cpp differ")
            else:
                if segment:
                    instances = decode_segment(o_raw, o_proto, CONF, NMS_IOU)
                    py = [(c, sc, b) for c, sc, b, _ in instances]
                    union = np.zeros(tensor.shape[2:], bool)
                    for *_, m in instances:
                        union |= m
                    cpp_union = _unrle(cpp["union_rle"], union.size).reshape(
                        union.shape
                    )
                    mismatch = float((union != cpp_union).mean())
                    row["mask_mismatch_fraction"] = mismatch
                    row["mask_pixels_python"] = int(union.sum())
                    if mismatch > MASK_MISMATCH_MAX_FRACTION:
                        failures.append(f"{path.name}: segment masks differ")
                else:
                    py = decode_detect(o_raw, CONF, NMS_IOU)
                cd = cpp["detections"]
                same = len(py) == len(cd) and all(
                    p[0] == c["class"] for p, c in zip(py, cd, strict=True)
                )
                box_diff = max(
                    (
                        float(np.abs(np.asarray(p[2]) - np.asarray(c["box"])).max())
                        for p, c in zip(py, cd, strict=False)
                    ),
                    default=0.0,
                )
                score_diff = max(
                    (abs(p[1] - c["score"]) for p, c in zip(py, cd, strict=False)),
                    default=0.0,
                )
                row.update(
                    detections_python=len(py),
                    detections_cpp=len(cd),
                    same_detections=same,
                    box_max_abs_diff_px=box_diff,
                    score_max_abs_diff=score_diff,
                )
                if not same or box_diff > BOX_ATOL or score_diff > SCORE_ATOL:
                    failures.append(f"{path.name}: detect python/cpp differ")
            rows.append(row)

    result = {
        "schema": "vision.onnx-parity/v1",
        "task": args.task,
        "onnx_sha256": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
        "weights_sha256": hashlib.sha256(args.weights.read_bytes()).hexdigest(),
        "opset": OPSET,
        "imgsz": args.imgsz,
        "onnxruntime": ort.__version__,
        "cpp_binary_sha256": hashlib.sha256(args.cpp_binary.read_bytes()).hexdigest(),
        "tolerances": {
            "raw_score_atol": RAW_SCORE_ATOL,
            "raw_box_atol_px": RAW_BOX_ATOL_PX,
            "box_atol_px": BOX_ATOL,
            "score_atol": SCORE_ATOL,
            "conf": CONF,
            "nms_iou": NMS_IOU,
            **(
                {
                    "raw_coef_proto_atol": RAW_COEF_ATOL,
                    "mask_mismatch_max_fraction": MASK_MISMATCH_MAX_FRACTION,
                }
                if segment
                else {}
            ),
        },
        "image_partition": partition,
        "images": len(rows),
        "max_raw_score_diff": max(r["raw_max_abs_diff_torch_vs_ort"] for r in rows),
        "max_raw_box_diff_px": max(r["raw_box_max_abs_diff_px"] for r in rows),
        "verdict": "PASS" if not failures else "FAIL",
        "failures": failures,
        "rows": rows,
    }
    (args.onnx_out.parent / "parity.json").write_text(
        json.dumps(result, indent=1) + "\n"
    )
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=1))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
