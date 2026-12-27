"""Train M1 from a verified Simulator v2 export and record it to MLflow."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ai_intelligence.predictive.dataset import Partition
from ai_intelligence.predictive.m1_history import (
    build_m1_dataset,
    calibration_evaluation_record,
    train_m1_from_history,
)
from ai_intelligence.predictive.mlflow_tracking import M1MlflowTracker


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-dir", type=Path, required=True)
    parser.add_argument("--tracking-uri", required=True)
    parser.add_argument("--experiment-name", required=True)
    parser.add_argument("--code-revision", required=True)
    parser.add_argument("--split-version", choices=("1", "2"), default="1")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    dataset = build_m1_dataset(args.export_dir, split_version=args.split_version)
    model_version = "m1-sim-" + dataset.dataset_version.removeprefix("m1-sim:")[:16]
    tracker = M1MlflowTracker(args.tracking_uri)
    experiment_id, run_id = tracker.prepare_run(
        dataset,
        experiment_name=args.experiment_name,
        model_version=model_version,
        code_revision=args.code_revision,
    )
    artifact_ref = (
        f"mlflow-artifacts:/{experiment_id}/{run_id}/artifacts/m1-model-artifact.bin"
    )
    try:
        training = train_m1_from_history(
            args.export_dir,
            code_revision=args.code_revision,
            training_run_id=run_id,
            model_version=model_version,
            artifact_ref=artifact_ref,
            split_version=args.split_version,
        )
    except Exception:
        tracker.fail_run(run_id)
        raise
    if training.dataset.dataset_version != dataset.dataset_version:
        parser.error("dataset changed between verified preparation and training")
    tracker.log_training(
        training,
        experiment_id=experiment_id,
        run_id=run_id,
        model_version=model_version,
    )

    report: dict[str, Any] = {
        "schema_version": "m1-mlflow-training-evidence.v1",
        "mlflow_experiment_id": experiment_id,
        "mlflow_run_id": run_id,
        "dataset_version": dataset.dataset_version,
        "split_manifest_id": dataset.split_manifest.split_id,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
        "feature_set_version": dataset.feature_set_version,
        "label_definition_version": dataset.label_definition_version,
        "source_runs": [
            {
                "scenario_id": source.scenario_id,
                "scenario_version": source.scenario_version,
                "seed_set_id": source.seed_set_id,
                "seed_set_version": source.seed_set_version,
                "seed": source.seed,
                "world_id": source.world_id,
                "simulator_version": source.simulator_version,
                "scenario_revision_sha256": source.scenario_revision_sha256,
                "simulation_run_id": source.simulation_run_id,
                "event_history_sha256": source.event_history_sha256,
                "event_count": source.event_count,
                "provenance_class": source.provenance_class,
                "oracle_data_included": source.oracle_data_included,
            }
            for source in dataset.source_runs
        ],
        "partition_counts": {
            partition.value: len(dataset.rows(partition))
            for partition in (Partition.TRAIN, Partition.VALIDATION, Partition.TEST)
        },
        "calibration_partition": "VALIDATION",
        "calibration_evaluation_sample_counts": [
            result.sample_count for result in training.calibration_evaluations
        ],
        "calibration_evaluations": [
            calibration_evaluation_record(result)
            for result in training.calibration_evaluations
        ],
        "test_metrics": [
            {
                "target_key": comparison.candidate.target_key,
                "reference_algorithm": comparison.reference.algorithm.value,
                "candidate_algorithm": comparison.candidate.algorithm.value,
                "reference_brier_score": comparison.reference.brier_score,
                "candidate_brier_score": comparison.candidate.brier_score,
                "reference_pr_auc": comparison.reference.pr_auc,
                "candidate_pr_auc": comparison.candidate.pr_auc,
                "candidate_sample_count": comparison.candidate.sample_count,
                "promotion_decision": comparison.promotion_decision,
            }
            for comparison in training.comparisons
        ],
        "model_package_sha256": training.model_package.package_sha256,
        "model_artifact_sha256": training.model_package.model_artifact_sha256,
        "oracle_data_included": False,
        "final_partition_accessed": False,
        "performance_claim": "SYNTHETIC_SIMULATOR_ONLY",
        "promotion_decision": "NOT_MADE_BY_TRAINING_OR_EVALUATION",
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"report": str(args.report), "mlflow_run_id": run_id}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
