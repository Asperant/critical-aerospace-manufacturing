"""ONNX export and PyTorch / Python-ORT / C++-ORT parity (WP-VIS-002).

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
    parser.add_argument("task", choices=["ksdd2-detect", "sv-detect", "ksdd2-classify"])
    parser.add_argument("weights", type=Path)
    parser.add_argument("prepared", type=Path)
    parser.add_argument("onnx_out", type=Path)
    parser.add_argument("cpp_binary", type=Path)
    parser.add_argument("--imgsz", type=int, required=True)
    parser.add_argument("--images", type=int, default=50)
    args = parser.parse_args()

    onnx_path = export(args.weights, args.imgsz, args.onnx_out)
    session = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name
    torch_model = YOLO(str(args.weights)).model.float().eval()

    classify = args.task == "ksdd2-classify"
    if classify:
        paths = sorted((args.prepared / "final_eval" / "final").glob("*/*.png"))
    else:
        paths = sorted(
            (args.prepared / "final_eval" / "images" / "final").glob("*.png")
        )
    # Deterministic, stratified: half images with a ground-truth defect, half without.
    if classify:
        positive = [p for p in paths if p.parent.name == "defect"]
    else:
        labels = args.prepared / "final_eval" / "labels" / "final"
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
            t_raw = (t_out[0] if isinstance(t_out, list | tuple) else t_out).numpy()
            o_raw = session.run(None, {input_name: tensor})[0]
            diff = np.abs(t_raw - o_raw)
            if classify:
                raw_diff, box_raw_diff = float(diff.max()), 0.0
            else:
                raw_diff, box_raw_diff = (
                    float(diff[:, 4:].max()),
                    float(diff[:, :4].max()),
                )
            tensor_file = Path(tmp) / "in.bin"
            out_file = Path(tmp) / "out.json"
            tensor.astype("<f4").tofile(tensor_file)
            mode = "classify" if classify else "detect"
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
            if raw_diff > RAW_SCORE_ATOL or box_raw_diff > RAW_BOX_ATOL_PX:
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
        },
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
