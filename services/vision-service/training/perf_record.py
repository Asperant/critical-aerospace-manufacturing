"""Vision inference performance characterization record (WP-VIS-010, NFR-PERF-010).

Assembles the per-model latency measurements (latency.py) and the paired review
timings (hybrid_speed.py) into one record bound to a HardwareProfile, a
WorkloadProfile and the release commit. It measures nothing and states no threshold:
NFR-PERF-010 is class C3 (characterize).

Protocol (what the numbers mean)
- load_ms: InferenceSession construction. first_ms: first run after load.
  cold_ms = load_ms + first_ms.
- warm: after the first run and 3 untimed runs, n timed runs, batch 1, one intra-op
  thread, one process. mean_ms / p95_ms / fps over those runs, inputs cycled over
  8 DEV frames, preprocessing excluded for single models.
- review (hybrid) timings include preprocessing and both models for one frame.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
from pathlib import Path
from typing import Any

SCHEMA = "vision.perf-characterization/v1"
PROTOCOL = {
    "cold_ms": "load_ms + first_ms",
    "warm_runs_untimed": 3,
    "batch": 1,
    "intra_op_threads": 1,
    "inputs": "8 DEV frames cycled",
    "preprocessing": "excluded for single models; included for review timings",
}


def host_profile() -> dict[str, Any]:
    cpu = next(
        (
            line.split(":", 1)[1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name")
        ),
        platform.machine(),
    )
    mem = next(
        int(line.split()[1]) / 1024**2
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith("MemTotal")
    )
    gpus: list[str] = []
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version,memory.total",
                "--format=csv,noheader",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        gpus = [line.strip() for line in out.splitlines() if line.strip()]
    except (OSError, subprocess.CalledProcessError):
        pass
    return {
        "cpu_model": cpu,
        "logical_cpus": os.cpu_count(),
        "memory_gib": round(mem, 1),
        "gpus": gpus,
        "os": platform.platform(),
    }


def _uniform(rows: list[dict[str, Any]], key: str) -> Any:
    values = {r[key] for r in rows}
    if len(values) != 1:
        raise ValueError(f"mixed {key} across measurements: {sorted(values)}")
    return values.pop()


def load_bench(folder: Path) -> list[dict[str, Any]]:
    rows = [json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))]
    if not rows:
        raise ValueError("no measurements")
    for r in rows:
        r.pop("times_ms", None)
        if len(r["sha256"]) != 64 or r["batch"] != 1 or r["threads"] != 1:
            raise ValueError(f"{r['name']}: not a protocol measurement")
    return rows


def build(
    bench: list[dict[str, Any]],
    review: dict[str, dict[str, Any]],
    host: dict[str, Any],
    release: str,
) -> dict[str, Any]:
    if _uniform(bench, "cpu") != host["cpu_model"]:
        raise ValueError("measurements were not taken on this host's CPU")
    ort = _uniform(bench, "ort")
    hardware = {**host, "onnxruntime": ort}
    ident = hashlib.sha256(json.dumps(hardware, sort_keys=True).encode()).hexdigest()
    keys = ("name", "sha256", "provider", "n", "load_ms", "first_ms", "cold_ms")
    warm = ("mean_ms", "p95_ms", "fps", "peak_process_mib")
    return {
        "schema": SCHEMA,
        "requirement": "NFR-PERF-010",
        "classification": "C3: characterization only; no threshold or target is claimed",
        "release_commit": release,
        "hardware_profile": {"id": f"HP-{ident[:12]}", **hardware},
        "workload_profile": {
            "dataset": "KolektorSDD2 DEV (kolektorsdd2-official@2)",
            "protocol": PROTOCOL,
        },
        "models": sorted(
            ({k: r[k] for k in (*keys, *warm)} for r in bench),
            key=lambda r: (r["provider"], r["name"]),
        ),
        "review_timings": review,
        "limitations": [
            "single process, one thread, batch 1; no concurrency or load figures",
            "measured on the shared development host; load at measurement time was "
            "not recorded in the measurement files",
            "CPU and CUDA rows come from separate runs; not paired per frame",
            "CPU model and ONNX Runtime version are verified against every "
            "measurement file; OS, memory and GPU/driver are read when this record is "
            "assembled and are not attested per measurement",
            "the measuring Python version was not recorded",
        ],
    }


def summarize_review(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text())
    runs = []
    for r in data["runs"]:
        runs.append(
            {
                "model": r["model"],
                "seed": r["seed"],
                "classifier_ms": float(r["classifier_ms"]),
                "patch_ms": float(r["patch_ms"]),
                "mean_ms": float(r["mean_ms"]),
                "p95_ms": float(r["p95_ms"]),
                "fps": float(r["fps"]),
                "frames": len(r["rows"]),
            }
        )
    return {
        "provider": data["provider"],
        "warmup": data["warmup"],
        "patchcore": data["patchcore"],
        "runs": runs,
    }


def release_commit() -> str:
    out = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("bench", type=Path, help="folder of latency.py measurement files")
    p.add_argument("out", type=Path)
    p.add_argument("--review", type=Path, nargs="*", default=[])
    a = p.parse_args()
    reviews = {}
    for f in a.review:
        s = summarize_review(f)
        reviews[s["provider"]] = s
    record = build(load_bench(a.bench), reviews, host_profile(), release_commit())
    a.out.write_text(json.dumps(record, indent=2, allow_nan=False) + "\n")
    print(
        f"{record['hardware_profile']['id']}: {len(record['models'])} model rows, "
        f"{len(reviews)} review providers"
    )
