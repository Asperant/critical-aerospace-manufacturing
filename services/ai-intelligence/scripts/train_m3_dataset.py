"""Train and compare M3 baselines from one explicit DatasetVersion artifact.

This research CLI never synthesizes labels, reads FINAL, promotes a model, or
registers a model. It consumes only a validated, content-addressed M3 dataset.
"""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path

from ai_intelligence.predictive.m3_dataset_artifact import (
    M3DatasetArtifactError,
    load_m3_dataset_file,
)
from ai_intelligence.predictive.m3_mlflow import M3MlflowError, M3MlflowTracker
from ai_intelligence.predictive.m3_training import run_m3_training


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--training-run-id")
    parser.add_argument("--model-version-prefix", required=True)
    parser.add_argument("--calibration-version", required=True)
    parser.add_argument("--runtime-environment", default=platform.python_version())
    parser.add_argument("--inspection-budget-fraction", type=float, required=True)
    parser.add_argument("--tracking-uri")
    parser.add_argument("--experiment-name")
    args = parser.parse_args()
    if bool(args.tracking_uri) != bool(args.experiment_name):
        parser.error("--tracking-uri and --experiment-name must be supplied together")
    try:
        dataset, digest = load_m3_dataset_file(args.dataset)
        tracker = (
            M3MlflowTracker(args.tracking_uri)
            if args.tracking_uri is not None
            else None
        )
        experiment_id: str | None = None
        if tracker is not None:
            experiment_id, run_id = tracker.prepare_m3_run(
                dataset,
                experiment_name=args.experiment_name,
                model_version=args.model_version_prefix,
                code_revision=args.source_revision,
                dataset_sha256=digest,
            )
        elif args.training_run_id:
            run_id = args.training_run_id
        else:
            parser.error("--training-run-id is required without MLflow tracking")
        report = run_m3_training(
            dataset,
            output_dir=args.output_dir,
            source_revision=args.source_revision,
            training_run_id=run_id,
            model_version_prefix=args.model_version_prefix,
            calibration_version=args.calibration_version,
            runtime_environment=args.runtime_environment,
            inspection_budget_fraction=args.inspection_budget_fraction,
            dataset_sha256=digest,
        )
        if tracker is not None and experiment_id is not None:
            package_bytes = tuple(
                path.read_bytes()
                for path in sorted(args.output_dir.glob("*.model-package.json"))
            )
            tracker.log_m3_training(
                dataset=dataset,
                report=report,
                dataset_artifact_bytes=args.dataset.read_bytes(),
                package_artifact_bytes=package_bytes,
                experiment_id=experiment_id,
                run_id=run_id,
                model_version_prefix=args.model_version_prefix,
                dataset_sha256=digest,
            )
            report["mlflow_recording"] = "RECORDED"
            (args.output_dir / "benchmark.json").write_text(
                json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
    except (M3DatasetArtifactError, M3MlflowError, OSError, ValueError) as error:
        if "tracker" in locals() and tracker is not None and "run_id" in locals():
            tracker.fail_run(run_id)
        parser.error(str(error))
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
