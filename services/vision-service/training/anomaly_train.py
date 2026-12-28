"""Unsupervised anomaly trainers of the WP-VDATA-005 campaign (T4, CHG-105).

    anomaly_train.py <method> <prepared ksdd2-segment dir> <runs dir> --res N --seed S
                     --name NAME [--track --campaign vdata005 --row ROW] [--cpp ort_infer]

Methods (01 Vision baseline ladder):
- ``patchcore``   VIS-ANOM-B1: the project PatchCore of ``anomaly.py`` (frozen
  WideResNet50-2 layer2+3 patch memory, greedy coreset), fitted at the run resolution.
- ``efficientad`` VIS-ANOM-B2: EfficientAD-S from anomalib 2.9.1 (Apache-2.0): the
  published pretrained teacher, student + autoencoder trained here with the ImageNette
  penalty, ``STEPS`` Adam steps (lr 1e-4, x0.1 at 95 %), batch 1 as in the paper.
  Its autoencoder needs at least 256 px on both sides, so it runs on res x res.
- ``ae``          VIS-ANOM-B0: a convolutional reconstruction autoencoder (project);
  anomaly map = channel-mean squared reconstruction error, 5x5 smoothed.

Every method fits on defect-free TRAIN images only (empty GT mask); no defect image
or label is used for fitting. EfficientAD's map-normalisation quantiles use the
defect-free CALIBRATION images (anomalib computes them on its validation set).
The exported ONNX has outputs ``score`` [1] and ``anomaly_map`` [1, 1, h, w];
evaluation upsamples the map (bilinear + Gaussian, ``anomaly.pixel_map``) and
reports image and pixel metrics on DEV with the CALIBRATION max-F1 threshold
(``anomaly.evaluate_maps``). FINAL_TEST is not in the prepared directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import anomaly
import cv2
import numpy as np
import onnxruntime as ort
import torch
from evaluate import BOOTSTRAP, BOOTSTRAP_SEED
from torch import nn
from torch.nn import functional as F

STEPS = 20000  # EfficientAD screen budget (the paper trains 70k steps)
AE_EPOCHS = 60
PARITY_IMAGES = 32
ANOMALIB_CACHE = Path(
    os.environ.get(
        "VDATA_ANOMALIB_DIR", "/srv/ailab/workspaces/selman/data/anomalib-cache"
    )
)


def input_hw(method: str, res: int) -> tuple[int, int]:
    return (res, res) if method == "efficientad" else (res, res // 2)


def tensor(image: np.ndarray[Any, Any], method: str, res: int) -> np.ndarray[Any, Any]:
    """BGR uint8 -> [1, 3, H, W]; EfficientAD takes [0, 1] RGB, the others ImageNet-normalised."""
    h, w = input_hw(method, res)
    rgb = cv2.cvtColor(
        cv2.resize(image, (w, h), interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB
    )
    x = rgb.astype(np.float32) / 255.0
    if method != "efficientad":
        x = (x - anomaly.MEAN) / anomaly.STD
    return np.ascontiguousarray(x.transpose(2, 0, 1)[None])


def normal_tensors(prepared: Path, role: str, method: str, res: int) -> torch.Tensor:
    items = [it for it in anomaly._items(prepared, role) if not it[3]]
    return torch.from_numpy(
        np.concatenate([tensor(cv2.imread(str(it[1])), method, res) for it in items])
    )


class ConvAE(nn.Module):
    def __init__(self, width: int = 32, bottleneck: int = 128) -> None:
        super().__init__()
        chans = [3, width, 2 * width, 4 * width, 8 * width]
        enc: list[nn.Module] = []
        for a, b in zip(chans[:-1], chans[1:], strict=True):
            enc += [
                nn.Conv2d(a, b, 4, 2, 1),
                nn.BatchNorm2d(b),
                nn.LeakyReLU(0.2, inplace=True),
            ]
        enc += [nn.Conv2d(chans[-1], bottleneck, 1)]
        dec: list[nn.Module] = [
            nn.Conv2d(bottleneck, chans[-1], 1),
            nn.ReLU(inplace=True),
        ]
        rev = chans[::-1]
        for a, b in zip(rev[:-2], rev[1:-1], strict=True):
            dec += [
                nn.ConvTranspose2d(a, b, 4, 2, 1),
                nn.BatchNorm2d(b),
                nn.ReLU(inplace=True),
            ]
        dec += [nn.ConvTranspose2d(rev[-2], 3, 4, 2, 1)]
        self.encoder, self.decoder = nn.Sequential(*enc), nn.Sequential(*dec)

    def reconstruct(self, x: torch.Tensor) -> torch.Tensor:
        return self.decoder(self.encoder(x))

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        err = (x - self.reconstruct(x)).pow(2).mean(1, keepdim=True)
        amap = F.avg_pool2d(err, 5, 1, 2)
        return amap.amax(dim=(1, 2, 3)), amap


class EfficientAdExport(nn.Module):
    def __init__(self, model: nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        out = self.model(x)
        return out.pred_score.reshape(-1), out.anomaly_map


def fit_patchcore(
    prepared: Path, res: int, device: torch.device, log: Any
) -> tuple[nn.Module, dict[str, Any]]:
    features = anomaly.PatchFeatures().eval().to(device)
    x = normal_tensors(prepared, "train", "patchcore", res)
    rng = np.random.default_rng(anomaly.SEED)
    chunks = []
    with torch.no_grad():
        for i in range(len(x)):
            f = features(x[i : i + 1].to(device))[0]
            d, h, w = f.shape
            p = f.reshape(d, h * w).T
            pick = rng.choice(
                h * w, size=min(anomaly.PATCHES_PER_IMAGE, h * w), replace=False
            )
            chunks.append(p[torch.from_numpy(pick).to(device)])
        pool = torch.cat(chunks)
        bank = (
            pool[anomaly.greedy_coreset(pool, anomaly.BANK_SIZE).to(device)]
            .float()
            .cpu()
        )
    log({"pool_patches": float(pool.shape[0])}, 1)
    model = anomaly.PatchCore(features.cpu(), bank).eval()
    return model, {
        "backbone": "torchvision wide_resnet50_2 IMAGENET1K_V1 (frozen)",
        "fit_images": len(x),
        "pool_patches": int(pool.shape[0]),
        "bank_size": anomaly.BANK_SIZE,
        "patches_per_image": anomaly.PATCHES_PER_IMAGE,
        "bank_sha256": hashlib.sha256(bank.numpy().tobytes()).hexdigest(),
    }


def fit_ae(
    prepared: Path, res: int, seed: int, device: torch.device, log: Any
) -> tuple[nn.Module, dict[str, Any]]:
    x = normal_tensors(prepared, "train", "ae", res)
    model = ConvAE().to(device)
    opt = torch.optim.Adam(model.parameters(), lr=1e-3)
    gen = torch.Generator().manual_seed(seed)
    bs = 32
    for epoch in range(1, AE_EPOCHS + 1):
        model.train()
        order, total = torch.randperm(len(x), generator=gen), 0.0
        for i in range(0, len(order), bs):
            xb = x[order[i : i + bs]].to(device)
            if torch.rand(1, generator=gen) < 0.5:
                xb = xb.flip(3)
            loss = (model.reconstruct(xb) - xb).pow(2).mean()
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            total += float(loss) * len(xb)
        log({"train_loss": total / len(x)}, epoch)
    return model.cpu().eval(), {
        "fit_images": len(x),
        "epochs": AE_EPOCHS,
        "batch": bs,
        "lr": 1e-3,
        "selection": "last epoch (no label-based selection)",
    }


def fit_efficientad(
    prepared: Path, res: int, seed: int, device: torch.device, log: Any
) -> tuple[nn.Module, dict[str, Any]]:
    from anomalib.models import EfficientAd
    from anomalib.models.image.efficient_ad.torch_model import EfficientAdModelSize

    hw = input_hw("efficientad", res)
    module = EfficientAd(
        model_size=EfficientAdModelSize.S, imagenet_dir=ANOMALIB_CACHE / "imagenette"
    )
    module.prepare_pretrained_model()
    module.prepare_imagenette_data(hw)
    net = module.model.to(device)
    net.teacher.eval().requires_grad_(False)
    x = normal_tensors(prepared, "train", "efficientad", res)
    with (
        torch.no_grad()
    ):  # running channel sums, as anomalib's teacher_channel_mean_std
        n, s1, s2 = 0, torch.zeros(1, device=device), torch.zeros(1, device=device)
        for i in range(len(x)):
            y = net.teacher(x[i : i + 1].to(device))
            n += y[:, 0].numel()
            s1 = s1 + y.sum(dim=(0, 2, 3))
            s2 = s2 + (y**2).sum(dim=(0, 2, 3))
        mean = (s1 / n).float()[None, :, None, None]
        std = torch.sqrt(s2 / n - (s1 / n) ** 2).float()[None, :, None, None]
    net.mean_std.update({"mean": mean, "std": std})
    params = list(net.student.parameters()) + list(net.ae.parameters())
    opt = torch.optim.Adam(params, lr=1e-4, weight_decay=1e-5)
    sched = torch.optim.lr_scheduler.StepLR(opt, step_size=int(0.95 * STEPS), gamma=0.1)
    gen = torch.Generator().manual_seed(seed)
    imagenet = iter(module.imagenet_loader)
    net.train()
    net.teacher.eval()
    running = 0.0
    for step in range(1, STEPS + 1):
        i = int(torch.randint(len(x), (1,), generator=gen))
        try:
            bi = next(imagenet)[0].to(device)
        except StopIteration:
            imagenet = iter(module.imagenet_loader)
            bi = next(imagenet)[0].to(device)
        loss_st, loss_ae, loss_stae = net(
            batch=x[i : i + 1].to(device), batch_imagenet=bi
        )
        loss = loss_st + loss_ae + loss_stae
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        sched.step()
        running += float(loss)
        if step % 500 == 0:
            log({"train_loss": running / 500}, step)
            running = 0.0
    net.eval()
    cal = normal_tensors(prepared, "val", "efficientad", res)
    maps_st, maps_ae = [], []
    with torch.no_grad():
        for i in range(len(cal)):
            st, ae = net.get_maps(cal[i : i + 1].to(device), normalize=False)
            maps_st.append(st.cpu())
            maps_ae.append(ae.cpu())
    qa_st, qb_st = module._get_quantiles_of_maps(maps_st)
    qa_ae, qb_ae = module._get_quantiles_of_maps(maps_ae)
    net.quantiles.update(
        {"qa_st": qa_st, "qa_ae": qa_ae, "qb_st": qb_st, "qb_ae": qb_ae}
    )
    import anomalib

    return EfficientAdExport(net.cpu()).eval(), {
        "implementation": f"anomalib {anomalib.__version__} EfficientAdModel (size S), training loop in this script",
        "teacher": "anomalib efficientad_pretrained_weights pretrained_teacher_small",
        "penalty_data": "ImageNette (fast.ai subset of ImageNet), anomalib download",
        "steps": STEPS,
        "lr": 1e-4,
        "weight_decay": 1e-5,
        "batch": 1,
        "fit_images": len(x),
        "quantile_images": len(cal),
        "quantile_source": "defect-free CALIBRATION images",
    }


def export(model: nn.Module, method: str, res: int, path: Path) -> None:
    torch.onnx.export(
        model.eval(),
        (torch.zeros(1, 3, *input_hw(method, res)),),
        str(path),
        input_names=["images"],
        output_names=["score", "anomaly_map"],
        opset_version=17,
        dynamo=False,
    )


def parity(model: nn.Module, onnx: Path, args: argparse.Namespace) -> dict[str, Any]:
    items = anomaly._items(args.prepared, "dev")
    pos = [it[1] for it in items if it[3]]
    neg = [it[1] for it in items if not it[3]]

    def spread(xs: list[Path], n: int) -> list[Path]:
        return xs[:: max(1, len(xs) // n)][:n]

    paths = spread(pos, PARITY_IMAGES // 2) + spread(
        neg, PARITY_IMAGES - PARITY_IMAGES // 2
    )
    session = ort.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])

    def excess(a: np.ndarray[Any, Any], b: np.ndarray[Any, Any]) -> float:
        return float((np.abs(a - b) - (anomaly_atol + anomaly_rtol * np.abs(b))).max())

    anomaly_atol, anomaly_rtol = 1e-3, 1e-3  # as parity.py ANOMALY_ATOL / ANOMALY_RTOL
    rows, failures = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for path in paths:
            x = tensor(cv2.imread(str(path)), args.method, args.res)
            with torch.no_grad():
                t_score, t_map = (v.numpy() for v in model(torch.from_numpy(x)))
            o_score, o_map = session.run(None, {"images": x})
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
            cpp = json.loads(tout.read_text())["outputs"]
            c_score = np.asarray(cpp[0]["values"], np.float32).reshape(o_score.shape)
            c_map = np.asarray(cpp[1]["values"], np.float32).reshape(o_map.shape)
            row = {
                "image": path.name,
                "torch_vs_ort_map": float(np.abs(t_map - o_map).max()),
                "ort_vs_cpp_map": float(np.abs(o_map - c_map).max()),
                "torch_vs_ort_score": float(np.abs(t_score - o_score).max()),
                "ort_vs_cpp_score": float(np.abs(o_score - c_score).max()),
            }
            rows.append(row)
            if (
                max(
                    excess(t_map, o_map),
                    excess(c_map, o_map),
                    excess(t_score, o_score),
                    excess(c_score, o_score),
                )
                > 0
            ):
                failures.append(path.name)
    return {
        "schema": "vision.parity/v1",
        "model": args.method,
        "onnx_sha256": hashlib.sha256(onnx.read_bytes()).hexdigest(),
        "cpp_binary_sha256": hashlib.sha256(args.cpp.read_bytes()).hexdigest(),
        "onnxruntime": ort.__version__,
        "tolerance": {"atol": anomaly_atol, "rtol": anomaly_rtol},
        "image_partition": "DEV",
        "images": len(rows),
        "max_map_diff": max(
            max(r["torch_vs_ort_map"], r["ort_vs_cpp_map"]) for r in rows
        ),
        "verdict": "FAIL" if failures else "PASS",
        "failures": failures,
        "rows": rows,
    }


def evaluate(onnx: Path, args: argparse.Namespace) -> dict[str, Any]:
    session = ort.InferenceSession(str(onnx), providers=["CPUExecutionProvider"])

    def runner(image: np.ndarray[Any, Any]) -> tuple[float, np.ndarray[Any, Any]]:
        score, amap = session.run(
            None, {"images": tensor(image, args.method, args.res)}
        )
        return float(score[0]), anomaly.pixel_map(amap[0, 0], *image.shape[:2])

    manifest = json.loads((args.prepared / "prepare.json").read_text())
    metrics = anomaly.evaluate_maps(args.prepared, runner, "DEV")
    metrics["pixel_level"]["map_postprocessing"] = (
        f"bilinear to original size, Gaussian sigma {anomaly.SMOOTH_SIGMA}"
    )
    h, w = input_hw(args.method, args.res)
    return {
        "schema": "vision.model-evaluation/v1",
        "task": "ksdd2-anomaly",
        "model": args.method,
        "model_onnx_sha256": hashlib.sha256(onnx.read_bytes()).hexdigest(),
        "split": manifest["split"],
        "partition": "DEV",
        "dataset_version": manifest["dataset_version"],
        "final_test_digest": manifest["final_test_digest"],
        "classes": ["anomaly"],
        "input": {"height": h, "width": w},
        "threshold_selection": "max F1 on CALIBRATION image scores, applied unchanged to DEV",
        "bootstrap": {"resamples": BOOTSTRAP, "seed": BOOTSTRAP_SEED, "unit": "image"},
        "independence": "fitted on defect-free TRAIN images only; no class label is a model input",
        "metrics": metrics,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("method", choices=["patchcore", "efficientad", "ae"])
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
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    out = args.runs / args.name
    out.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((args.prepared / "prepare.json").read_text())
    h, w = input_hw(args.method, args.res)
    params = {
        "method": args.method,
        "res": args.res,
        "input_height": h,
        "input_width": w,
        "seed": args.seed,
        "dataset_version": manifest["dataset_version"],
        "split_manifest": manifest["split"],
        "final_test_digest": manifest["final_test_digest"],
    }
    tags = {
        "data_lane": "PUBLIC",
        "work_package": "WP-VDATA-005",
        "campaign": args.campaign,
        "trainer": "anomaly_train",
        "model_family": args.method,
    }
    if args.row:
        tags["matrix_row"] = args.row
    if args.track:
        import mlflow
        import tracking

        ctx: Any = tracking.training_run(
            f"{args.campaign}/ksdd2-anomaly", args.name, params, tags
        )
    else:
        mlflow = None
        ctx = nullcontext(None)
    start = time.time()
    with ctx as run_id:

        def log(row: dict[str, float], step: int) -> None:
            if mlflow is not None:
                mlflow.log_metrics(row, step=step)

        if device.type == "cuda":
            torch.cuda.reset_peak_memory_stats()
        if args.method == "patchcore":
            model, fit_info = fit_patchcore(args.prepared, args.res, device, log)
        elif args.method == "ae":
            model, fit_info = fit_ae(args.prepared, args.res, args.seed, device, log)
        else:
            model, fit_info = fit_efficientad(
                args.prepared, args.res, args.seed, device, log
            )
        fit_info["fit_seconds"] = round(time.time() - start, 1)
        fit_info["peak_vram_gb"] = (
            round(torch.cuda.max_memory_allocated() / 2**30, 3)
            if device.type == "cuda"
            else 0.0
        )
        if args.method == "patchcore":  # the backbone is the public torchvision weights
            torch.save({"bank": model.bank}, out / "bank.pt")
        else:
            torch.save(model.state_dict(), out / "model.pt")
        onnx = out / "model.onnx"
        export(model, args.method, args.res, onnx)
        par = parity(model, onnx, args)
        (out / "parity.json").write_text(json.dumps(par, indent=1) + "\n")
        report = evaluate(onnx, args)
        (out / "dev-eval.json").write_text(json.dumps(report, indent=1) + "\n")
        record = {
            "schema": "vision.training-record/v1",
            "task": "ksdd2-anomaly",
            "trainer": "anomaly_train",
            "params": params,
            "fit": fit_info,
            "onnx_sha256": par["onnx_sha256"],
            "onnx_bytes": onnx.stat().st_size,
            "environment": {
                "python": platform.python_version(),
                "torch": torch.__version__,
                "cuda": torch.version.cuda,
                "gpu": torch.cuda.get_device_name(0)
                if torch.cuda.is_available()
                else None,
            },
            "run_dir": str(out),
            "tracking": None
            if run_id is None
            else {
                "system": "mlflow",
                "experiment": f"vision/{args.campaign}/ksdd2-anomaly",
                "run_id": run_id,
            },
        }
        (out / "train-record.json").write_text(json.dumps(record, indent=1) + "\n")
        if mlflow is not None:
            mlflow.log_artifact(str(out / "train-record.json"))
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
                    f"fit.{k}": float(v)
                    for k, v in fit_info.items()
                    if isinstance(v, int | float)
                }
            )
    print(
        json.dumps(
            {
                "name": args.name,
                "parity": par["verdict"],
                "seconds": round(time.time() - start),
            }
        )
    )


if __name__ == "__main__":
    main()
