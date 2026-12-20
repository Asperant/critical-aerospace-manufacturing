"""MLflow experiment tracking for Vision training runs (WP-VDATA-004; FR-VIS-015).

MLflow is tracking support only (02): it records what a run did, it never decides a
promotion. Governance stays in the committed ModelPackage and promotion records
(``vision_service.model_packages``, ``vision_service.promotion``).

The tracking server comes from ``MLFLOW_TRACKING_URI`` (or ``CAP_MLFLOW_URL``). A
tracked run fails closed when neither is set: a formal training run without a run
record would break the package lineage.

One run per training. It records:
- params: recipe, seed, pretrained weight name/sha, DatasetVersion, SplitManifest and
  its FINAL_TEST digest, base commit;
- tags: task, work package, data lane, training code sha256 per file;
- per-epoch metrics from the Ultralytics ``results.csv``;
- artifacts: ``train-record.json``, ``results.csv``, ``args.yaml``, plots and
  ``weights/best.pt``.

``attach`` adds an evaluation or parity report to an existing run: the report file
as an artifact and its top-level numbers as ``<prefix>.<key>`` metrics.

``register`` mirrors a promotion that already passed the repository gate
(``vision_service.promotion``) into the MLflow Model Registry: a model version of
the run's logged ONNX, tagged with the package version, under the ``promoted`` alias.
It prints the registered version for the promotion register entry.

Usage (training environment):
  tracking.py attach <run_id> <report.json> <prefix> [--onnx model.onnx]
  tracking.py register <run_id> <package_id> <package_version>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import mlflow

EXPERIMENT_PREFIX = "vision"
REPO = Path(__file__).resolve().parents[3]
TRAINING_CODE = (
    "services/vision-service/training/prepare.py",
    "services/vision-service/training/train.py",
    "services/vision-service/training/tracking.py",
    "services/vision-service/training/nets.py",
    "services/vision-service/training/torch_train.py",
    "services/vision-service/training/classical.py",
    "services/vision-service/training/anomaly_train.py",
    "services/vision-service/training/anomaly.py",
    "services/vision-service/training/evaluate.py",
    "services/vision-service/training/segment.py",
)


class TrackingError(RuntimeError):
    """The tracking server is not configured or a run record is inconsistent."""


def tracking_uri() -> str:
    uri = os.environ.get("MLFLOW_TRACKING_URI") or os.environ.get("CAP_MLFLOW_URL")
    if not uri:
        raise TrackingError("MLFLOW_TRACKING_URI or CAP_MLFLOW_URL is required")
    return uri


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def base_commit() -> str:
    out = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


def code_hashes() -> dict[str, str]:
    return {p: sha256(REPO / p) for p in TRAINING_CODE if (REPO / p).exists()}


@contextmanager
def training_run(
    task: str, run_name: str, params: dict[str, Any], tags: dict[str, str]
) -> Iterator[str]:
    """Start one MLflow run; yields its run id."""
    mlflow.set_tracking_uri(tracking_uri())
    mlflow.set_experiment(f"{EXPERIMENT_PREFIX}/{task}")
    with mlflow.start_run(run_name=run_name) as run:
        mlflow.log_params({k: str(v) for k, v in params.items()})
        mlflow.set_tags(
            {
                "task": task,
                "work_package": "WP-VDATA-004",
                "split_manifest": str(params.get("split_manifest", "")),
                "base_commit": base_commit(),
                **{f"code_sha256.{Path(p).name}": h for p, h in code_hashes().items()},
                **tags,
            }
        )
        try:
            yield run.info.run_id
        except BaseException as exc:
            # Failed runs are results (CHG-105): the run ends FAILED with its cause.
            mlflow.set_tags(
                {"failure": type(exc).__name__, "failure_detail": str(exc)[:500]}
            )
            raise


def log_epochs(results_csv: Path) -> int:
    """Per-epoch metrics from an Ultralytics results.csv; returns the epoch count."""
    rows = list(csv.DictReader(results_csv.open()))
    for row in rows:
        clean = {k.strip(): v for k, v in row.items() if k}
        epoch = int(float(clean.pop("epoch")))
        metrics = {}
        for key, value in clean.items():
            try:
                metrics[key.replace("(", "_").replace(")", "")] = float(value)
            except (TypeError, ValueError):
                continue
        mlflow.log_metrics(metrics, step=epoch)
    return len(rows)


def log_run_dir(save_dir: Path) -> None:
    for name in ("train-record.json", "results.csv", "args.yaml"):
        if (save_dir / name).exists():
            mlflow.log_artifact(str(save_dir / name))
    for plot in sorted(save_dir.glob("*.png")):
        mlflow.log_artifact(str(plot), artifact_path="plots")
    mlflow.log_artifact(str(save_dir / "weights" / "best.pt"), artifact_path="weights")


def _numbers(report: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}

    def walk(prefix: str, value: Any, depth: int) -> None:
        if isinstance(value, bool):
            return
        if isinstance(value, int | float):
            out[prefix] = float(value)
        elif isinstance(value, dict) and depth < 3:
            for k, v in value.items():
                if k != "rows":
                    walk(f"{prefix}.{k}" if prefix else str(k), v, depth + 1)

    walk("", report, 0)
    return out


def attach(run_id: str, report: Path, prefix: str, onnx: Path | None = None) -> None:
    mlflow.set_tracking_uri(tracking_uri())
    data = json.loads(report.read_text())
    with mlflow.start_run(run_id=run_id):
        mlflow.log_artifact(str(report), artifact_path=prefix)
        metrics = {
            f"{prefix}.{k}"[:250].replace("@", "_at_"): v
            for k, v in _numbers(data).items()
        }
        if metrics:
            mlflow.log_metrics(metrics)
        mlflow.set_tag(f"{prefix}.sha256", sha256(report))
        if onnx is not None:
            mlflow.log_artifact(str(onnx), artifact_path="onnx")
            mlflow.set_tag("onnx_sha256", sha256(onnx))


def register(run_id: str, package_id: str, version: str) -> int:
    mlflow.set_tracking_uri(tracking_uri())
    client = mlflow.MlflowClient()
    run = client.get_run(run_id)
    onnx = run.data.tags.get("onnx_sha256")
    if not onnx:
        raise TrackingError("run has no logged ONNX artifact")
    # MLflow 3 resolves ``runs:/`` sources only for logged models; the ONNX is a
    # plain run artifact, so the version is created from its artifact URI.
    try:
        client.get_registered_model(package_id)
    except mlflow.exceptions.MlflowException:
        client.create_registered_model(package_id)
    mv = client.create_model_version(
        package_id,
        f"{run.info.artifact_uri}/onnx/model.onnx",
        run_id=run_id,
        tags={"package_version": version, "onnx_sha256": onnx},
    )
    client.set_registered_model_alias(package_id, "promoted", mv.version)
    return int(mv.version)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("attach")
    a.add_argument("run_id")
    a.add_argument("report", type=Path)
    a.add_argument("prefix")
    a.add_argument("--onnx", type=Path)
    r = sub.add_parser("register")
    r.add_argument("run_id")
    r.add_argument("package_id")
    r.add_argument("version")
    args = parser.parse_args()
    if args.command == "attach":
        attach(args.run_id, args.report, args.prefix, args.onnx)
    else:
        print(
            json.dumps(
                {
                    "registered_version": register(
                        args.run_id, args.package_id, args.version
                    )
                }
            )
        )


if __name__ == "__main__":
    main()
