"""WP-VDATA-005 campaign runner (CHG-105).

    campaign.py plan  <matrix.yaml> [--stage screen] [--rows ID ...]
    campaign.py run   <matrix.yaml> <work dir> [--stage screen] [--rows ID ...]

Expands matrix rows into runs (model x resolution x stage seeds) and executes them
one at a time: ``train.py --track --campaign`` on the split-@2 prepared directory,
then ``parity.py`` (ONNX export and PyTorch / ORT Python / ORT C++ parity on DEV
images), then the DEV evaluation, whose report and ONNX are attached to the run.

Every outcome goes to ``<work dir>/ledger.jsonl``; a failed step is recorded with
its MLflow run id (the run itself ends FAILED with its cause) and the campaign
continues. A run already COMPLETED in the ledger is skipped, so the runner can be
restarted. FINAL_TEST is never read: the prepared directories have none.

Rows with ``trainer: torch`` run ``torch_train.py``, ``trainer: anomaly`` runs
``anomaly_train.py`` and ``trainer: classical`` runs ``classical.py``; other rows
are Ultralytics. Rows without an
implemented trainer are recorded as ``TRAINER_NOT_IMPLEMENTED``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
TASKS: dict[str, dict[str, str]] = {
    "T1-ksdd2-cls": {
        "train": "ksdd2-classify",
        "prep": "ksdd2-classify",
        "eval": "evaluate",
    },
    "T2-ksdd2-det": {
        "train": "ksdd2-detect",
        "prep": "ksdd2-detect",
        "eval": "evaluate",
    },
    "T3-ksdd2-seg": {
        "train": "ksdd2-segment",
        "prep": "ksdd2-segment",
        "eval": "segment",
    },
    "T4-ksdd2-anom": {
        "train": "ksdd2-anomaly",
        "prep": "ksdd2-segment",
        "eval": "anomaly",
    },
    "T5-sv-det": {"train": "sv-detect", "prep": "sv-detect", "eval": "evaluate"},
}
VRAM_HEAVY = ("m", "l", "x")  # model sizes that run at half batch at >= 512 px


def _models(row: dict[str, Any]) -> list[str]:
    if row.get("trainer_models"):
        return [str(m) for m in row["trainer_models"]]
    model = row["model"]
    return list(model) if isinstance(model, list) else [str(model)]


def _supported(model: str) -> bool:
    return model.startswith(("yolo11", "yolo26")) and "-p2" not in model


def expand(
    matrix: dict[str, Any],
    stage: str,
    rows: list[str] | None,
    models: list[str] | None = None,
) -> list[dict[str, Any]]:
    seeds = matrix["seed_protocol"][stage]
    runs: list[dict[str, Any]] = []
    for row in matrix["experiments"]:
        if rows and row["id"] not in rows:
            continue
        for model in _models(row):
            if models and model not in models:
                continue
            for res in row["res"]:
                for seed in seeds:
                    key = f"{row['id']}|{model}|{res}|{seed}"
                    runs.append(
                        {
                            "key": key,
                            "row": row["id"],
                            "task": row["task"],
                            "model": model,
                            "res": res,
                            "seed": seed,
                            "trainer": row.get("trainer", "ultralytics"),
                            "executable": row["task"] in TASKS
                            and (
                                row.get("trainer") == "classical"
                                or (
                                    res != "native"
                                    and (
                                        row.get("trainer") in {"torch", "anomaly"}
                                        or _supported(model)
                                    )
                                )
                            ),
                        }
                    )
    return runs


def _batch(task: str, model: str, res: int) -> int | None:
    size = model.split("-")[0][-1]
    base = {"ksdd2-classify": 32, "sv-detect": 32}.get(TASKS[task]["train"], 16)
    return base // 2 if size in VRAM_HEAVY and res >= 512 else None


def _ledger(work: Path) -> dict[str, dict[str, Any]]:
    path = work / "ledger.jsonl"
    if not path.exists():
        return {}
    return {
        e["key"]: e
        for e in (json.loads(line) for line in path.read_text().splitlines())
    }


def _append(work: Path, entry: dict[str, Any]) -> None:
    with (work / "ledger.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def _step(cmd: list[str], log: Path, env: dict[str, str]) -> int:
    with log.open("a", encoding="utf-8") as fh:
        fh.write(f"\n$ {' '.join(cmd)}\n")
        fh.flush()
        return subprocess.run(
            cmd, stdout=fh, stderr=subprocess.STDOUT, env=env
        ).returncode


def _set_aside(work: Path, run: dict[str, Any], last: str | None) -> None:
    """Move a previous attempt's run directory away so the run restarts from scratch.

    No ledger entry means the attempt was interrupted (its processes were killed);
    the move is recorded, nothing is deleted.
    """
    name = f"{run['row']}-{run['model']}-{run['res']}-s{run['seed']}"
    old = work / "runs" / name
    if not old.exists():
        return
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    target = work / "runs" / "_interrupted" / f"{name}-{stamp}"
    n = 1
    while target.exists():
        target = target.with_name(f"{name}-{stamp}-{n}")
        n += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    old.rename(target)
    _append(
        work,
        {
            **run,
            "status": "INTERRUPTED" if last is None else "SET_ASIDE",
            "previous_status": last,
            "moved_to": str(target.relative_to(work)),
        },
    )


def execute_own(run: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    """torch_train.py / classical.py: one tracked run that trains, exports, checks and evaluates."""
    work: Path = args.work
    spec = TASKS[run["task"]]
    name = f"{run['row']}-{run['model']}-{run['res']}-s{run['seed']}"
    run_dir = work / "runs" / name
    log = work / "logs" / f"{name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    entry: dict[str, Any] = {
        **run,
        "name": name,
        "started": time.strftime("%FT%TZ", time.gmtime()),
    }
    t0 = time.time()
    prepared = work.parent / "v2" / spec["prep"]
    script = {
        "torch": "torch_train.py",
        "anomaly": "anomaly_train.py",
        "classical": "classical.py",
    }[run["trainer"]]
    cmd = [
        sys.executable,
        str(HERE / script),
        run["model"],
        str(prepared),
        str(work / "runs"),
        "--seed",
        str(run["seed"]),
        "--name",
        name,
        "--track",
        "--campaign",
        args.campaign,
        "--row",
        run["row"],
    ]
    if run["trainer"] in {"torch", "anomaly"}:
        cmd += ["--res", str(run["res"]), "--cpp", str(args.cpp)]
    rc = _step(cmd, log, dict(os.environ))
    seconds = round(time.time() - t0)
    record = run_dir / "train-record.json"
    if rc != 0 or not (run_dir / "dev-eval.json").exists():
        return {**entry, "status": "TRAIN_FAILED", "seconds": seconds}
    data = json.loads(record.read_text())
    parity = run_dir / "parity.json"
    return {
        **entry,
        "status": "COMPLETED",
        "run_id": (data.get("tracking") or {}).get("run_id"),
        "parity": json.loads(parity.read_text())["verdict"]
        if parity.exists()
        else "N/A (no ONNX)",
        "dev_report": str(run_dir / "dev-eval.json"),
        "seconds": seconds,
    }


def execute(run: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    if run.get("trainer", "ultralytics") != "ultralytics":
        return execute_own(run, args)
    from ultralytics.utils.downloads import attempt_download_asset

    work: Path = args.work
    spec = TASKS[run["task"]]
    name = f"{run['row']}-{run['model']}-{run['res']}-s{run['seed']}"
    prepared = work.parent / "v2" / spec["prep"]
    run_dir = work / "runs" / name
    log = work / "logs" / f"{name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    py = sys.executable
    entry: dict[str, Any] = {
        **run,
        "name": name,
        "started": time.strftime("%FT%TZ", time.gmtime()),
    }
    t0 = time.time()
    weights = f"{run['model']}.pt"
    os.chdir(work)
    attempt_download_asset(weights)
    cmd = [
        py,
        str(HERE / "train.py"),
        spec["train"],
        str(prepared),
        str(work / "runs"),
        "--weights",
        weights,
        "--seed",
        str(run["seed"]),
        "--name",
        name,
        "--imgsz",
        str(run["res"]),
        "--track",
        "--campaign",
        args.campaign,
        "--row",
        run["row"],
    ]
    batch = _batch(run["task"], run["model"], int(run["res"]))
    if batch:
        cmd += ["--batch", str(batch)]
    if _step(cmd, log, env) != 0:
        return {**entry, "status": "TRAIN_FAILED", "seconds": round(time.time() - t0)}
    record = json.loads((run_dir / "train-record.json").read_text())
    run_id = record["tracking"]["run_id"]
    entry.update(run_id=run_id, best_weights_sha256=record["best_weights_sha256"])
    onnx = run_dir / "model.onnx"
    cmd = [
        py,
        str(HERE / "parity.py"),
        spec["train"],
        str(run_dir / "weights" / "best.pt"),
        str(prepared),
        str(onnx),
        str(args.cpp),
        "--imgsz",
        str(run["res"]),
    ]
    parity_rc = _step(cmd, log, env)
    if not onnx.exists():
        return {**entry, "status": "EXPORT_FAILED", "seconds": round(time.time() - t0)}
    report = run_dir / "dev-eval.json"
    script = "segment.py" if spec["eval"] == "segment" else "evaluate.py"
    cmd = [py, str(HERE / script)]
    if spec["eval"] != "segment":
        cmd.append(spec["train"])
    cmd += [
        str(prepared),
        str(onnx),
        str(report),
        "--imgsz",
        str(run["res"]),
        "--partition",
        "DEV",
    ]
    if _step(cmd, log, env) != 0:
        return {**entry, "status": "EVAL_FAILED", "seconds": round(time.time() - t0)}
    track = [py, str(HERE / "tracking.py"), "attach", run_id]
    _step([*track, str(report), "dev", "--onnx", str(onnx)], log, env)
    parity = run_dir / "parity.json"
    if parity.exists():
        _step([*track, str(parity), "parity"], log, env)
    verdict = (
        json.loads(parity.read_text())["verdict"] if parity.exists() else "MISSING"
    )
    return {
        **entry,
        "status": "COMPLETED",
        "parity": verdict if parity_rc == 0 else f"{verdict} (rc {parity_rc})",
        "dev_report": str(report),
        "seconds": round(time.time() - t0),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["plan", "run"])
    parser.add_argument("matrix", type=Path)
    parser.add_argument("work", type=Path, nargs="?")
    parser.add_argument(
        "--stage", default="screen", choices=["screen", "shortlist", "final"]
    )
    parser.add_argument("--rows", nargs="*")
    parser.add_argument("--models", nargs="*")
    parser.add_argument("--campaign", default="vdata005")
    parser.add_argument(
        "--cpp", type=Path, default=Path(os.environ.get("ORT_INFER", "ort_infer"))
    )
    args = parser.parse_args()
    matrix = yaml.safe_load(args.matrix.read_text())
    runs = expand(matrix, args.stage, args.rows, args.models)
    if args.command == "plan":
        for r in runs:
            print(("RUN " if r["executable"] else "SKIP") + " " + r["key"])
        print(f"{sum(r['executable'] for r in runs)} executable of {len(runs)}")
        return
    work: Path = args.work.resolve()
    args.work = work
    work.mkdir(parents=True, exist_ok=True)
    done = _ledger(work)
    for run in runs:
        if done.get(run["key"], {}).get("status") == "COMPLETED":
            continue
        if not run["executable"]:
            if run["key"] not in done:
                _append(work, {**run, "status": "TRAINER_NOT_IMPLEMENTED"})
            continue
        _set_aside(work, run, done.get(run["key"], {}).get("status"))
        try:
            result = execute(run, args)
        except Exception as exc:  # noqa: BLE001 - every failure is a recorded result
            result = {
                **run,
                "status": "RUNNER_ERROR",
                "error": f"{type(exc).__name__}: {exc}",
            }
        _append(work, result)
        print(
            json.dumps(
                {k: result.get(k) for k in ("key", "status", "parity", "seconds")}
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
