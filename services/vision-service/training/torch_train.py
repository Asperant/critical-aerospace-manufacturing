"""Train, export, check and evaluate a non-Ultralytics network (WP-VDATA-005, CHG-105).

    torch_train.py <model> <prepared> <runs dir> --res N --seed S --name NAME
                   [--track --campaign vdata005 --row ROW] [--cpp ort_infer]

``<model>`` is a key of ``nets.MODELS``. Classifiers train on the prepared
``ksdd2-classify`` directory (``data/<role>/<defect|no_defect>``); ``unet-r18`` on
``ksdd2-segment`` (``data/images|masks/<role>``). Split @2 roles: train, val
(= CALIBRATION) and dev. FINAL_TEST is not in the prepared directory and is never read.

Protocol, the same for every network:
- input: resize to H = res, W = res / 2 (the strips are ~230 x 635 px), RGB, ImageNet
  normalisation; random horizontal and vertical flips for training;
- AdamW with cosine decay; positive-class weighting from the TRAIN ratio
  (classification: BCE; segmentation: BCE + soft Dice);
- best epoch by CALIBRATION AP (classification) or CALIBRATION Dice at 0.5
  (segmentation), early stop after ``PATIENCE`` epochs;
- deterministic seeds and cuDNN; the ONNX (opset 17) is what gets evaluated;
- parity: PyTorch vs ONNX Runtime Python vs ONNX Runtime C++ on stratified DEV images;
- evaluation on DEV with the CALIBRATION max-F1 threshold (``evaluate`` /
  ``segment`` metric code, identical to the YOLO reports).

Writes ``train-record.json``, ``results.csv``, ``weights/best.pt``, ``model.onnx``,
``parity.json`` and ``dev-eval.json`` in ``<runs dir>/<name>``; with ``--track`` all
of it goes to one MLflow run (a failed run ends FAILED with its cause).
"""

from __future__ import annotations

import os

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

import argparse  # noqa: E402
import csv  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import platform  # noqa: E402
import random  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from contextlib import nullcontext  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

import cv2  # noqa: E402
import nets  # noqa: E402
import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402
import torch  # noqa: E402
from evaluate import (  # noqa: E402
    BOOTSTRAP,
    BOOTSTRAP_SEED,
    binary_ap,
    classification_metrics,
)
from torch.nn import functional as F  # noqa: E402

PATIENCE = 15
EPOCHS = {"classify": 40, "segment": 60}
LR = {
    "smallcnn": 1e-3,
    "cdn": 1e-3,
    "cdn-noclassic": 1e-3,
    "resnet18": 3e-4,
    "unet-r18": 3e-4,
}
PARITY_IMAGES = 32
PARITY_ATOL = 1e-4
POS_WEIGHT_CAP = 10.0


def tensor(image: np.ndarray[Any, Any], res: int) -> np.ndarray[Any, Any]:
    """BGR uint8 image -> [1, 3, res, res/2] float32 (the exported model's input)."""
    rgb = cv2.cvtColor(
        cv2.resize(image, (res // 2, res), interpolation=cv2.INTER_AREA),
        cv2.COLOR_BGR2RGB,
    )
    x = (
        rgb.astype(np.float32) / 255.0 - np.asarray(nets.MEAN, np.float32)
    ) / np.asarray(nets.STD, np.float32)
    return np.ascontiguousarray(x.transpose(2, 0, 1)[None])


def items(prepared: Path, role: str, segment: bool) -> list[tuple[Path, Path | bool]]:
    data = prepared / "data"
    if segment:
        return [
            (p, data / "masks" / role / p.name)
            for p in sorted((data / "images" / role).glob("*.png"))
        ]
    return [
        (p, label == "defect")
        for label in ("defect", "no_defect")
        for p in sorted((data / role / label).glob("*.png"))
    ]


def load(
    rows: list[tuple[Path, Path | bool]], res: int, segment: bool
) -> tuple[torch.Tensor, torch.Tensor]:
    xs, ys = [], []
    for path, target in rows:
        xs.append(tensor(cv2.imread(str(path), cv2.IMREAD_COLOR), res)[0])
        if segment:
            assert isinstance(target, Path)
            m = cv2.imread(str(target), cv2.IMREAD_GRAYSCALE) > 0
            ys.append(
                cv2.resize(
                    m.astype(np.uint8), (res // 2, res), interpolation=cv2.INTER_NEAREST
                )[None]
            )
        else:
            ys.append(np.asarray([float(bool(target))], np.float32))
    return torch.from_numpy(np.stack(xs)), torch.from_numpy(
        np.stack(ys).astype(np.float32)
    )


def seed_all(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False
    torch.use_deterministic_algorithms(True, warn_only=True)


def batch_size(model: str, res: int) -> int:
    if model == "unet-r18":
        return 8 if res <= 512 else 4
    return 32 if res <= 512 else 16


def loss_fn(
    logits: torch.Tensor, y: torch.Tensor, pos_weight: float, segment: bool
) -> torch.Tensor:
    pw = torch.tensor(pos_weight, device=logits.device)
    bce = F.binary_cross_entropy_with_logits(logits, y, pos_weight=pw)
    if not segment:
        return bce
    p = torch.sigmoid(logits)
    inter = (p * y).sum((1, 2, 3))
    dice = 1 - (2 * inter + 1) / (p.sum((1, 2, 3)) + y.sum((1, 2, 3)) + 1)
    return bce + dice.mean()


@torch.no_grad()
def predict(
    model: torch.nn.Module, x: torch.Tensor, device: torch.device, bs: int
) -> torch.Tensor:
    model.eval()
    out = [model(x[i : i + bs].to(device)).float().cpu() for i in range(0, len(x), bs)]
    return torch.cat(out)


def selection_score(prob: torch.Tensor, y: torch.Tensor, segment: bool) -> float:
    if segment:
        p = prob >= 0.5
        t = y > 0.5
        tp, fp, fn = (p & t).sum().item(), (p & ~t).sum().item(), (~p & t).sum().item()
        return 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else 0.0
    return binary_ap(prob[:, 0].tolist(), (y[:, 0] > 0.5).tolist())


def train(args: argparse.Namespace, out: Path, log: Any) -> dict[str, Any]:
    segment = args.model in nets.SEGMENTATION
    seed_all(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    x_tr, y_tr = load(items(args.prepared, "train", segment), args.res, segment)
    x_cal, y_cal = load(items(args.prepared, "val", segment), args.res, segment)
    if segment:
        pos = float(y_tr.mean())
        pos_weight = min(POS_WEIGHT_CAP, (1 - pos) / max(pos, 1e-6))
    else:
        npos = float(y_tr.sum())
        pos_weight = min(POS_WEIGHT_CAP, (len(y_tr) - npos) / max(npos, 1.0))
    model = nets.MODELS[args.model]().to(device)
    epochs = EPOCHS["segment" if segment else "classify"]
    bs = batch_size(args.model, args.res)
    opt = torch.optim.AdamW(model.parameters(), lr=LR[args.model], weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs)
    gen = torch.Generator().manual_seed(args.seed)
    best, best_epoch, rows = -1.0, -1, []
    (out / "weights").mkdir(parents=True, exist_ok=True)
    start = time.time()
    torch.cuda.reset_peak_memory_stats() if device.type == "cuda" else None
    for epoch in range(1, epochs + 1):
        model.train()
        order = torch.randperm(len(x_tr), generator=gen)
        total = 0.0
        for i in range(0, len(order), bs):
            idx = order[i : i + bs]
            if len(idx) < 2:
                continue
            xb, yb = x_tr[idx].to(device), y_tr[idx].to(device)
            flips = torch.rand(2, generator=gen)
            if flips[0] < 0.5:
                xb, yb = xb.flip(3), (yb.flip(3) if segment else yb)
            if flips[1] < 0.5:
                xb, yb = xb.flip(2), (yb.flip(2) if segment else yb)
            loss = loss_fn(model.logits(xb), yb, pos_weight, segment)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            total += float(loss) * len(idx)
        sched.step()
        score = selection_score(predict(model, x_cal, device, bs), y_cal, segment)
        row = {
            "epoch": epoch,
            "train_loss": total / len(x_tr),
            "cal_selection": score,
            "time": round(time.time() - start, 1),
        }
        rows.append(row)
        log(row, epoch)
        if score > best:
            best, best_epoch = score, epoch
            torch.save(model.state_dict(), out / "weights" / "best.pt")
        if epoch - best_epoch >= PATIENCE:
            break
    with (out / "results.csv").open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return {
        "epochs_run": len(rows),
        "best_epoch": best_epoch,
        "best_cal_selection": best,
        "selection_metric": "CALIBRATION Dice@0.5" if segment else "CALIBRATION AP",
        "pos_weight": pos_weight,
        "batch": bs,
        "lr": LR[args.model],
        "epochs_max": epochs,
        "patience": PATIENCE,
        "train_seconds": round(time.time() - start, 1),
        "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 2**30, 3)
        if device.type == "cuda"
        else 0.0,
    }


def export(model: torch.nn.Module, res: int, path: Path) -> None:
    model.eval().cpu()
    dummy = torch.zeros(1, 3, res, res // 2)
    torch.onnx.export(
        model,
        (dummy,),
        str(path),
        input_names=["images"],
        output_names=["output"],
        opset_version=17,
        dynamo=False,
    )


def parity(
    model: torch.nn.Module, onnx: Path, args: argparse.Namespace, segment: bool
) -> dict[str, Any]:
    rows_all = items(args.prepared, "dev", segment)

    def positive(t: Path | bool) -> bool:
        return (
            bool((cv2.imread(str(t), cv2.IMREAD_GRAYSCALE) > 0).any())
            if isinstance(t, Path)
            else bool(t)
        )

    pos = [p for p, t in rows_all if positive(t)]
    neg = [p for p, t in rows_all if not positive(t)]

    def spread(xs: list[Path], n: int) -> list[Path]:
        return xs[:: max(1, len(xs) // n)][:n]

    paths = spread(pos, PARITY_IMAGES // 2) + spread(
        neg, PARITY_IMAGES - PARITY_IMAGES // 2
    )
    session = ort.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])
    model.eval().cpu()
    rows, failures = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for path in paths:
            x = tensor(cv2.imread(str(path), cv2.IMREAD_COLOR), args.res)
            with torch.no_grad():
                t = model(torch.from_numpy(x)).numpy()
            o = session.run(None, {"images": x})[0]
            tin, tout = Path(tmp) / "in.bin", Path(tmp) / "out.json"
            x.astype("<f4").tofile(tin)
            subprocess.run(
                [
                    str(args.cpp),
                    str(onnx),
                    str(tin),
                    *map(str, x.shape),
                    "raw",
                    str(tout),
                ],
                check=True,
            )
            c = np.asarray(
                json.loads(tout.read_text())["outputs"][0]["values"], np.float32
            ).reshape(o.shape)
            row = {
                "image": path.name,
                "torch_vs_ort": float(np.abs(t - o).max()),
                "ort_vs_cpp": float(np.abs(o - c).max()),
            }
            rows.append(row)
            if max(row["torch_vs_ort"], row["ort_vs_cpp"]) > PARITY_ATOL:
                failures.append(path.name)
    return {
        "schema": "vision.parity/v1",
        "model": args.model,
        "onnx_sha256": hashlib.sha256(onnx.read_bytes()).hexdigest(),
        "cpp_binary_sha256": hashlib.sha256(args.cpp.read_bytes()).hexdigest(),
        "onnxruntime": ort.__version__,
        "tolerance": {"probability_atol": PARITY_ATOL},
        "image_partition": "DEV",
        "images": len(rows),
        "max_torch_vs_ort": max(r["torch_vs_ort"] for r in rows),
        "max_ort_vs_cpp": max(r["ort_vs_cpp"] for r in rows),
        "verdict": "FAIL" if failures else "PASS",
        "failures": failures,
        "rows": rows,
    }


def evaluate(onnx: Path, args: argparse.Namespace, segment: bool) -> dict[str, Any]:
    session = ort.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])

    def prob(image: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
        return session.run(None, {"images": tensor(image, args.res)})[0]

    if segment:
        import segment as seg

        def runner(image: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
            h, w = image.shape[:2]
            return cv2.resize(
                prob(image)[0, 0], (w, h), interpolation=cv2.INTER_LINEAR
            ).astype(np.float32)

        metrics = seg.evaluate(args.prepared, runner, "DEV")
        task, classes = "ksdd2-segment", ["defect"]
    else:

        def scores(role: str) -> tuple[list[float], list[bool]]:
            s, y = [], []
            for path, label in items(args.prepared, role, False):
                s.append(float(prob(cv2.imread(str(path), cv2.IMREAD_COLOR))[0, 0]))
                y.append(bool(label))
            return s, y

        cal_s, cal_y = scores("val")
        dev_s, dev_y = scores("dev")
        metrics = classification_metrics(cal_s, cal_y, dev_s, dev_y, "DEV")
        task, classes = "ksdd2-classify", ["defect", "no_defect"]
    manifest = json.loads((args.prepared / "prepare.json").read_text())
    return {
        "schema": "vision.model-evaluation/v1",
        "task": task,
        "model": args.model,
        "model_onnx_sha256": hashlib.sha256(onnx.read_bytes()).hexdigest(),
        "split": manifest["split"],
        "partition": "DEV",
        "dataset_version": manifest["dataset_version"],
        "final_test_digest": manifest["final_test_digest"],
        "classes": classes,
        "input": {
            "height": args.res,
            "width": args.res // 2,
            "normalisation": "ImageNet mean/std, RGB",
        },
        "threshold_selection": "max F1 on CALIBRATION, applied unchanged to DEV",
        "bootstrap": {"resamples": BOOTSTRAP, "seed": BOOTSTRAP_SEED, "unit": "image"},
        "metrics": metrics,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model", choices=sorted(nets.MODELS))
    parser.add_argument("prepared", type=Path)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--res", type=int, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--track", action="store_true")
    parser.add_argument("--campaign", default="vdata005")
    parser.add_argument("--row")
    parser.add_argument(
        "--cpp", type=Path, default=Path(os.environ.get("ORT_INFER", "ort_infer"))
    )
    args = parser.parse_args()
    segment = args.model in nets.SEGMENTATION
    out = args.runs / args.name
    out.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((args.prepared / "prepare.json").read_text())
    params = {
        "model": args.model,
        "res": args.res,
        "input_width": args.res // 2,
        "seed": args.seed,
        "dataset_version": manifest["dataset_version"],
        "split_manifest": manifest["split"],
        "final_test_digest": manifest["final_test_digest"],
        "prepare_manifest_sha256": hashlib.sha256(
            (args.prepared / "prepare.json").read_bytes()
        ).hexdigest(),
    }
    tags = {
        "data_lane": "PUBLIC",
        "work_package": "WP-VDATA-005",
        "campaign": args.campaign,
        "trainer": "torch_train",
        "model_family": args.model,
    }
    if args.row:
        tags["matrix_row"] = args.row
    task = "ksdd2-segment" if segment else "ksdd2-classify"
    if args.track:
        import mlflow
        import tracking

        ctx: Any = tracking.training_run(
            f"{args.campaign}/{task}", args.name, params, tags
        )
    else:
        mlflow = None
        ctx = nullcontext(None)
    with ctx as run_id:

        def log(row: dict[str, Any], step: int) -> None:
            if mlflow is not None:
                mlflow.log_metrics(
                    {k: float(v) for k, v in row.items() if k != "epoch"}, step=step
                )

        summary = train(args, out, log)
        model = nets.MODELS[args.model]()
        model.load_state_dict(
            torch.load(out / "weights" / "best.pt", map_location="cpu")
        )
        onnx = out / "model.onnx"
        export(model, args.res, onnx)
        par = parity(model, onnx, args, segment)
        (out / "parity.json").write_text(json.dumps(par, indent=1) + "\n")
        report = evaluate(onnx, args, segment)
        (out / "dev-eval.json").write_text(json.dumps(report, indent=1) + "\n")
        record = {
            "schema": "vision.training-record/v1",
            "task": task,
            "trainer": "torch_train",
            "params": params,
            "training": summary,
            "best_weights_sha256": hashlib.sha256(
                (out / "weights" / "best.pt").read_bytes()
            ).hexdigest(),
            "onnx_sha256": par["onnx_sha256"],
            "onnx_bytes": onnx.stat().st_size,
            "environment": {
                "python": platform.python_version(),
                "torch": torch.__version__,
                "cuda": torch.version.cuda,
                "gpu": torch.cuda.get_device_name(0)
                if torch.cuda.is_available()
                else None,
                "pretrained": "torchvision ResNet18 IMAGENET1K_V1 (BSD-3-Clause code; ImageNet-trained weights)"
                if args.model in {"resnet18", "unet-r18"}
                else "none (from scratch)",
            },
            "run_dir": str(out),
            "tracking": None
            if run_id is None
            else {
                "system": "mlflow",
                "experiment": f"vision/{args.campaign}/{task}",
                "run_id": run_id,
            },
        }
        (out / "train-record.json").write_text(json.dumps(record, indent=1) + "\n")
        if mlflow is not None:
            for name in ("train-record.json", "results.csv", "weights/best.pt"):
                mlflow.log_artifact(str(out / name))
            mlflow.log_artifact(str(onnx), artifact_path="onnx")
            mlflow.set_tag("onnx_sha256", par["onnx_sha256"])
            for prefix, path, data in (
                ("dev", out / "dev-eval.json", report),
                ("parity", out / "parity.json", par),
            ):
                mlflow.log_artifact(str(path), artifact_path=prefix)
                mlflow.log_metrics(
                    {
                        f"{prefix}.{k}"[:250]: v
                        for k, v in tracking._numbers(data).items()
                    }
                )
            mlflow.log_metrics(
                {
                    f"train.{k}": float(v)
                    for k, v in summary.items()
                    if isinstance(v, int | float)
                }
            )
    print(json.dumps({"name": args.name, "parity": par["verdict"], "summary": summary}))


if __name__ == "__main__":
    main()
