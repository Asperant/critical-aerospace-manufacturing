"""Batch-one ONNX characterization. One subprocess per artifact. No training writes."""

import argparse
import hashlib
import json
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
from evaluate import classify_tensor, letterbox


def verified(folder):
    d = json.loads((folder / "dev-eval.json").read_text())
    parity = json.loads((folder / "parity.json").read_text())
    if d["partition"] != "DEV" or parity["verdict"] != "PASS":
        raise ValueError("DEV and PASS required")
    path = folder / "model.onnx"
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if not sha == d["model_onnx_sha256"] == parity["onnx_sha256"]:
        raise ValueError("artifact mismatch")
    return d, path, sha


def measure(folder, provider, n):
    d, path, sha = verified(folder)
    if provider not in ort.get_available_providers():
        raise ValueError("provider unavailable")
    cv2.setNumThreads(1)
    data = folder.parents[2] / "v2" / d["task"] / "data"
    if d["task"] == "ksdd2-anomaly":
        data = folder.parents[2] / "v2/ksdd2-segment/data"
    dev = (
        data / "dev" / "defect"
        if d["task"] == "ksdd2-classify"
        else data / "images" / "dev"
    )
    images = [cv2.imread(str(p)) for p in sorted(dev.glob("*.png"))[:8]]
    if not images or any(im is None for im in images):
        raise ValueError("missing DEV inputs")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    start = time.perf_counter()
    session = ort.InferenceSession(str(path), opts, providers=[provider])
    if session.get_providers()[0] != provider:
        raise ValueError("unexpected fallback")
    load_ms = (time.perf_counter() - start) * 1000
    inp = session.get_inputs()[0]
    h, w = inp.shape[-2:]

    def prepare(im):
        if d["task"] == "ksdd2-anomaly":
            rgb = (
                cv2.resize(im, (w, h), interpolation=cv2.INTER_LINEAR)[
                    :, :, ::-1
                ].astype(np.float32)
                / 255.0
            )
            if d["model"] in ("patchcore", "ae"):
                rgb = (rgb - np.float32([0.485, 0.456, 0.406])) / np.float32(
                    [0.229, 0.224, 0.225]
                )
            elif d["model"] != "efficientad":
                raise ValueError("unknown anomaly preprocessing")
            return np.ascontiguousarray(rgb.transpose(2, 0, 1)[None])
        if "input" in d and "ImageNet" in d["input"].get("normalisation", ""):
            rgb = (
                cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA)[:, :, ::-1].astype(
                    np.float32
                )
                / 255
            )
            return np.ascontiguousarray(
                (
                    (rgb - np.float32([0.485, 0.456, 0.406]))
                    / np.float32([0.229, 0.224, 0.225])
                ).transpose(2, 0, 1)[None]
            )
        if d["task"] == "ksdd2-classify":
            return classify_tensor(im, h)
        return letterbox(im, h)[0]

    tensors = [prepare(im) for im in images]

    def run(i):
        t = time.perf_counter()
        session.run(None, {inp.name: tensors[i % len(tensors)]})
        return (time.perf_counter() - t) * 1000

    first = run(0)
    for i in range(3):
        run(i)
    times = [run(i) for i in range(n)]
    cpu = next(
        (
            line.split(":")[-1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name")
        ),
        platform.machine(),
    )
    return {
        "name": folder.name,
        "sha256": sha,
        "provider": provider,
        "cpu": cpu,
        "ort": ort.__version__,
        "threads": 1,
        "batch": 1,
        "n": n,
        "load_ms": load_ms,
        "first_ms": first,
        "cold_ms": load_ms + first,
        "mean_ms": float(np.mean(times)),
        "p95_ms": float(np.percentile(times, 95)),
        "fps": float(1000 / np.mean(times)),
        "peak_process_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
        "times_ms": times,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--one")
    p.add_argument(
        "--provider",
        default="CPUExecutionProvider",
        choices=["CPUExecutionProvider", "CUDAExecutionProvider"],
    )
    p.add_argument("--repeat", type=int, default=20)
    a = p.parse_args()
    if a.repeat < 1:
        p.error("positive repeat required")
    if a.one:
        print(json.dumps(measure(a.work / "runs" / a.one, a.provider, a.repeat)))
    else:
        a.output.mkdir(parents=True, exist_ok=True)
        rows = {
            r["key"]: r
            for r in map(json.loads, (a.work / "ledger.jsonl").read_text().splitlines())
        }
        for r in rows.values():
            if r["status"] != "COMPLETED" or r.get("parity") != "PASS":
                continue
            name = r["name"]
            if Path(name).name != name:
                raise ValueError(name)
            dest = a.output / (name + "." + a.provider + ".json")
            raw = subprocess.check_output(
                [sys.executable, __file__, *sys.argv[1:], "--one", name], text=True
            )
            print(name, round(json.loads(raw)["mean_ms"], 2), flush=True)
            temp = dest.with_suffix(".tmp")
            temp.write_text(raw)
            temp.replace(dest)
