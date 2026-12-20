"""Reproducibility check of a retraining against a released run (WP-VDATA-004).

Compares two Ultralytics runs of the same recipe and seed:
- model tensors of ``weights/best.pt`` (bitwise equality and max absolute difference;
  checkpoint metadata such as the save date is ignored);
- per-epoch training curves in ``results.csv`` (every column except wall time);
- every numeric metric of the two evaluation reports (max absolute difference).

Writes a ``vision.reproducibility/v1`` report. Verdict ``BITWISE`` when tensors are
equal, ``WITHIN_TOLERANCE`` when the largest evaluation-metric difference is at most
``--metric-tol``, otherwise ``DIFFERENT``. A DIFFERENT verdict is a result to report,
not an error.

Usage (training environment):
  reproduce.py <task> <released run dir> <new run dir> <released eval.json>
               <new eval.json> <out.json> [--metric-tol 0.01]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import torch


def _numbers(value: Any, prefix: str = "") -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(value, bool):
        return out
    if isinstance(value, int | float):
        out[prefix] = float(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            if k not in {"rows", "bootstrap"}:
                out.update(_numbers(v, f"{prefix}/{k}"))
    return out


def _curves(path: Path) -> list[dict[str, str]]:
    rows = list(csv.DictReader(path.open()))
    return [
        {k.strip(): v for k, v in r.items() if k and k.strip() != "time"} for r in rows
    ]


def _tensors(path: Path) -> dict[str, torch.Tensor]:
    ckpt = torch.load(path, map_location="cpu", weights_only=False)
    return {k: v.float() for k, v in ckpt["model"].state_dict().items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("released", type=Path)
    ap.add_argument("new", type=Path)
    ap.add_argument("released_eval", type=Path)
    ap.add_argument("new_eval", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--metric-tol", type=float, default=0.01)
    args = ap.parse_args()

    a = _tensors(args.released / "weights/best.pt")
    b = _tensors(args.new / "weights/best.pt")
    same_keys = set(a) == set(b)
    bitwise = same_keys and all(torch.equal(a[k], b[k]) for k in a)
    max_tensor = max(float((a[k] - b[k]).abs().max()) for k in a) if same_keys else None
    ca, cb = _curves(args.released / "results.csv"), _curves(args.new / "results.csv")
    ea = _numbers(json.loads(args.released_eval.read_text()))
    eb = _numbers(json.loads(args.new_eval.read_text()))
    shared = sorted(set(ea) & set(eb))
    diffs = {k: abs(ea[k] - eb[k]) for k in shared}
    worst = max(diffs.items(), key=lambda kv: kv[1], default=(None, 0.0))
    verdict = (
        "BITWISE"
        if bitwise
        else "WITHIN_TOLERANCE"
        if worst[1] <= args.metric_tol
        else "DIFFERENT"
    )
    report = {
        "schema": "vision.reproducibility/v1",
        "task": args.task,
        "released_best_sha256": hashlib.sha256(
            (args.released / "weights/best.pt").read_bytes()
        ).hexdigest(),
        "new_best_sha256": hashlib.sha256(
            (args.new / "weights/best.pt").read_bytes()
        ).hexdigest(),
        "tensors": {
            "count": len(a),
            "same_keys": same_keys,
            "bitwise_equal": bitwise,
            "max_abs_diff": max_tensor,
        },
        "curves": {
            "epochs": [len(ca), len(cb)],
            "identical_except_wall_time": ca == cb,
        },
        "evaluation": {
            "released_sha256": hashlib.sha256(
                args.released_eval.read_bytes()
            ).hexdigest(),
            "new_sha256": hashlib.sha256(args.new_eval.read_bytes()).hexdigest(),
            "compared_metrics": len(shared),
            "max_abs_diff": worst[1],
            "max_abs_diff_metric": worst[0],
            "only_in_one": sorted(set(ea) ^ set(eb)),
        },
        "metric_tolerance": args.metric_tol,
        "verdict": verdict,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
