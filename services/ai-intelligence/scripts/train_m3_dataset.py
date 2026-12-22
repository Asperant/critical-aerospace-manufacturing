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
from ai_intelligence.predictive.m3_training import run_m3_training


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--training-run-id", required=True)
    parser.add_argument("--model-version-prefix", required=True)
    parser.add_argument("--calibration-version", required=True)
    parser.add_argument("--runtime-environment", default=platform.python_version())
    parser.add_argument("--inspection-budget-fraction", type=float, required=True)
    args = parser.parse_args()
    try:
        dataset, digest = load_m3_dataset_file(args.dataset)
        report = run_m3_training(
            dataset,
            output_dir=args.output_dir,
            source_revision=args.source_revision,
            training_run_id=args.training_run_id,
            model_version_prefix=args.model_version_prefix,
            calibration_version=args.calibration_version,
            runtime_environment=args.runtime_environment,
            inspection_budget_fraction=args.inspection_budget_fraction,
            dataset_sha256=digest,
        )
    except (M3DatasetArtifactError, OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
