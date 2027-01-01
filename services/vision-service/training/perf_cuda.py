"""Single-model CUDA latency measurement with a recorded host-load context (WP-VIS-010).

Runs latency.py (same protocol as the CPU rows) for ONE trained artifact on
CUDAExecutionProvider, but only on an idle GPU: it refuses to start when another
process holds the GPU or utilisation is above --max-util, and it stores the GPU state
sampled before and after the measurement next to the result, closing the "load was not
recorded" limitation for this row. The measurement file goes to <out>/bench and the
context to <out>/context, so perf_record.load_bench keeps reading only measurements.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
QUERY = "utilization.gpu,memory.used,temperature.gpu,clocks.sm"


def gpu_state() -> dict[str, Any]:
    def run(*a: str) -> str:
        return subprocess.run(
            ["nvidia-smi", *a], capture_output=True, text=True, check=True
        ).stdout

    util, mem, temp, clock = (
        float(x)
        for x in run(f"--query-gpu={QUERY}", "--format=csv,noheader,nounits").split(",")
    )
    apps = [
        line.strip()
        for line in run(
            "--query-compute-apps=pid,used_memory", "--format=csv,noheader"
        ).splitlines()
        if line.strip()
    ]
    return {
        "util_pct": util,
        "memory_mib": mem,
        "temp_c": temp,
        "sm_mhz": clock,
        "compute_apps": apps,
    }


def sample(seconds: int) -> list[dict[str, Any]]:
    out = []
    for i in range(seconds):
        out.append(gpu_state())
        if i + 1 < seconds:
            time.sleep(1)
    return out


def idle(samples: list[dict[str, Any]], max_util: float) -> str | None:
    """Reason the GPU is not idle, or None."""
    if any(s["compute_apps"] for s in samples):
        return f"compute processes present: {samples[-1]['compute_apps']}"
    peak = max(s["util_pct"] for s in samples)
    if peak > max_util:
        return f"GPU utilisation {peak:.0f}% > {max_util:.0f}%"
    return None


def environment(ort_dir: Path, nvidia_lib_glob: Path) -> dict[str, str]:
    libs = sorted(glob.glob(str(nvidia_lib_glob)))
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(HERE), str(HERE.parent / "src"), str(ort_dir), env.get("PYTHONPATH", "")]
    )
    env["LD_LIBRARY_PATH"] = os.pathsep.join([*libs, env.get("LD_LIBRARY_PATH", "")])
    return env


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("work", type=Path, help="campaign work dir holding runs/<name>")
    p.add_argument(
        "name", help="run directory name, e.g. T1-Y26cls-yolo26n-cls-512-s20261207"
    )
    p.add_argument("out", type=Path)
    p.add_argument(
        "--ort-dir", type=Path, required=True, help="onnxruntime-gpu site dir"
    )
    p.add_argument(
        "--nvidia-libs", type=Path, required=True, help="glob, e.g. .../nvidia/*/lib"
    )
    p.add_argument("--repeat", type=int, default=200)
    p.add_argument("--max-util", type=float, default=5.0)
    p.add_argument("--idle-seconds", type=int, default=10)
    a = p.parse_args()
    if Path(a.name).name != a.name:
        p.error("name must be a plain run directory name")

    before = sample(a.idle_seconds)
    reason = idle(before, a.max_util)
    if reason:
        sys.exit(f"refusing to measure: {reason}")

    raw = subprocess.check_output(
        [sys.executable, str(HERE / "latency.py"), str(a.work), str(a.out),
         "--one", a.name, "--provider", "CUDAExecutionProvider", "--repeat", str(a.repeat)],
        text=True, env=environment(a.ort_dir, a.nvidia_libs),
    )  # fmt: skip
    after = sample(3)
    result = json.loads(raw)
    if result["provider"] != "CUDAExecutionProvider":
        sys.exit("measurement did not run on CUDA")
    (a.out / "bench").mkdir(parents=True, exist_ok=True)
    (a.out / "context").mkdir(parents=True, exist_ok=True)
    stem = f"{a.name}.CUDAExecutionProvider"
    (a.out / "bench" / f"{stem}.json").write_text(raw)
    (a.out / "context" / f"{stem}.json").write_text(
        json.dumps(
            {"before": before, "after": after, "max_util_pct": a.max_util}, indent=2
        )
        + "\n"
    )
    print(f"{a.name}: mean {result['mean_ms']:.2f} ms, p95 {result['p95_ms']:.2f} ms, "
          f"cold {result['cold_ms']:.0f} ms")  # fmt: skip
