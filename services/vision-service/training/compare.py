"""Side-by-side report of two ModelPackage versions of one model (WP-VDATA-004).

    compare.py <out.json> <package_id> <old version> <new version> \
        <old run dir> <new run dir> <old train log> <new train log>

Reads the committed package records, their pinned evaluation and parity reports,
the Ultralytics ``results.csv`` of both runs (wall time, epochs, best epoch) and the
training logs (peak ``GPU_mem`` that Ultralytics prints per batch, i.e. torch reserved
memory). Every numeric metric of the two evaluation reports is diffed; nothing is
summarised as PASS/OK without the number behind it.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
PACKAGES = REPO / "services/vision-service/model-packages"
_GPU = re.compile(r"\d+/\d+\s+([0-9.]+)G\s")


def _load(rel: str) -> dict[str, Any]:
    return json.loads((REPO / rel).read_text(encoding="utf-8"))


def _flatten(doc: object, prefix: str = "") -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(doc, dict):
        for key, value in doc.items():
            out.update(_flatten(value, f"{prefix}/{key}"))
    elif isinstance(doc, int | float) and not isinstance(doc, bool):
        out[prefix] = float(doc)
    return out


def _run(run_dir: Path, log: Path) -> dict[str, Any]:
    with (run_dir / "results.csv").open(newline="") as fh:
        rows = [{k.strip(): v for k, v in r.items()} for r in csv.DictReader(fh)]
    fitness_key = next(
        (
            k
            for k in (
                "metrics/mAP50-95(M)",
                "metrics/mAP50-95(B)",
                "metrics/accuracy_top1",
            )
            if k in rows[0]
        ),
        None,
    )
    best = (
        max(rows, key=lambda r: float(r[fitness_key]))["epoch"] if fitness_key else None
    )
    text = log.read_text(encoding="utf-8", errors="replace").replace("\r", "\n")
    gpu = [float(m) for m in _GPU.findall(text)]
    return {
        "epochs_run": len(rows),
        "best_epoch_by": fitness_key,
        "best_epoch": int(best) if best else None,
        "train_wall_seconds": round(float(rows[-1]["time"]), 1),
        "peak_gpu_mem_reserved_gb": max(gpu) if gpu else None,
    }


def compare(args: argparse.Namespace) -> dict[str, Any]:
    old = _load(f"{PACKAGES.relative_to(REPO)}/{args.package}/{args.old}/package.json")
    new = _load(f"{PACKAGES.relative_to(REPO)}/{args.package}/{args.new}/package.json")
    sides: dict[str, Any] = {}
    flat: dict[str, dict[str, float]] = {}
    for name, pkg, run_dir, log in (
        (args.old, old, args.old_run, args.old_log),
        (args.new, new, args.new_run, args.new_log),
    ):
        evaluation = _load(pkg["evaluation"]["path"])
        parity = _load(pkg["parity"]["path"])
        flat[name] = _flatten(evaluation)
        sides[name] = {
            "schema": pkg["schema"],
            "training_run": pkg.get("training_run", {}).get("run_id"),
            "recipe": pkg["lineage"]["recipe"],
            "environment": pkg["lineage"]["environment"],
            "operating_threshold": pkg["operating_threshold"],
            "onnx": {k: pkg["artifact"][k] for k in ("sha256", "bytes", "opset")},
            "best_weights_sha256": pkg["lineage"]["best_weights_sha256"],
            "evaluation": pkg["evaluation"],
            "parity": {
                k: v for k, v in parity.items() if not isinstance(v, dict | list)
            },
            "training": _run(run_dir, log),
        }
    a, b = flat[args.old], flat[args.new]
    deltas = {
        key: {"old": a[key], "new": b[key], "delta": b[key] - a[key]}
        for key in sorted(a.keys() & b.keys())
    }
    return {
        "schema": "vision.package-comparison/v1",
        "package": args.package,
        "versions": [args.old, args.new],
        "sides": sides,
        "metric_deltas": deltas,
        "max_abs_metric_delta": max(
            (abs(d["delta"]) for d in deltas.values()), default=0.0
        ),
        "metrics_only_in_one": sorted(a.keys() ^ b.keys()),
        "onnx_bytes_delta": new["artifact"]["bytes"] - old["artifact"]["bytes"],
        "thresholds_equal": old["operating_threshold"] == new["operating_threshold"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("package")
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("old_run", type=Path)
    parser.add_argument("new_run", type=Path)
    parser.add_argument("old_log", type=Path)
    parser.add_argument("new_log", type=Path)
    args = parser.parse_args()
    report = compare(args)
    out: Path = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
