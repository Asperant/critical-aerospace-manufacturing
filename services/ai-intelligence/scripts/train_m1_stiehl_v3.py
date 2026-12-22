"""Train and evaluate M1 baselines on the pinned Stiehl milling dataset.

This research CLI writes local, reproducible artifacts. It does not register,
promote, deploy, or enable a model for runtime use.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ai_intelligence.predictive.dataset import Partition
from ai_intelligence.predictive.m1 import (
    calibrate_on_validation,
    compare_baselines,
    fit_historical_prior,
    fit_logistic_baseline,
)
from ai_intelligence.predictive.m1_milling_dataset import (
    SOURCE_ARCHIVE_SHA256,
    build_stiehl_m1_dataset,
    verify_source_archive,
)
from ai_intelligence.predictive.model_package import build_m1_model_package

FEATURES = (
    "cumulated_tool_contact_time_s",
    "force_sensor_x_mean",
    "force_sensor_x_std",
    "force_sensor_x_rms",
    "force_sensor_y_mean",
    "force_sensor_y_std",
    "force_sensor_y_rms",
    "force_sensor_z_mean",
    "force_sensor_z_std",
    "force_sensor_z_rms",
)


def _plain_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_plain_json(item) for item in value]
    return value


def _metrics(value: Any) -> dict[str, Any]:
    return {
        "target_key": value.target_key,
        "algorithm": value.algorithm.value,
        "partition": value.partition.value,
        "sample_count": value.sample_count,
        "positive_count": value.positive_count,
        "negative_count": value.negative_count,
        "censored_count": value.censored_count,
        "pr_auc": value.pr_auc,
        "brier_score": value.brier_score,
        "calibration_error": value.calibration_error,
        "precision_at_0_5": value.precision,
        "recall_at_0_5": value.recall,
        "recall_at_false_alarm_rate_limit": value.recall_at_false_alarm_rate_limit,
        "false_alarms_per_exposure_unit": value.false_alarms_per_exposure_unit,
        "exposure_unit": value.exposure_unit,
        "mean_detected_event_lead_time_seconds": value.mean_detected_event_lead_time_seconds,
    }


def train(archive: Path, extraction_root: Path, output_dir: Path) -> None:
    observed_archive_sha = verify_source_archive(archive)
    if observed_archive_sha != SOURCE_ARCHIVE_SHA256:
        raise ValueError("source archive is not the pinned Mendeley v3 release")
    dataset = build_stiehl_m1_dataset(extraction_root, observed_archive_sha)
    code_revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    output_dir.mkdir(parents=True, exist_ok=True)
    reports: list[dict[str, Any]] = []
    calibrated_candidates = []
    for target in dataset.targets:
        partition_counts = {
            partition.value: {
                "labeled": len(dataset.labeled_rows(target, partition)),
                "positive": sum(
                    int(label) for _, label in dataset.labeled_rows(target, partition)
                ),
                "censored": len(dataset.rows(partition))
                - len(dataset.labeled_rows(target, partition)),
            }
            for partition in (Partition.TRAIN, Partition.VALIDATION, Partition.TEST)
        }
        report: dict[str, Any] = {
            "target_key": target.key,
            "partition_counts": partition_counts,
            "candidate_status": "NOT_EVALUATED",
        }
        train_labels = dataset.labeled_rows(target, Partition.TRAIN)
        validation_labels = dataset.labeled_rows(target, Partition.VALIDATION)
        if len({label for _, label in train_labels}) < 2:
            report["candidate_status"] = "NOT_FIT_ONE_CLASS_TRAIN"
            reports.append(report)
            continue
        if len({label for _, label in validation_labels}) < 2:
            report["candidate_status"] = "NOT_CALIBRATED_ONE_CLASS_VALIDATION"
            reports.append(report)
            continue

        prior = calibrate_on_validation(
            fit_historical_prior(dataset, target), dataset, "stiehl-v3-isotonic-v1"
        )
        candidate = calibrate_on_validation(
            fit_logistic_baseline(dataset, target, FEATURES),
            dataset,
            "stiehl-v3-isotonic-v1",
        )
        comparison = compare_baselines(
            prior,
            candidate,
            dataset,
            decision_threshold=0.5,
            max_false_alarms_per_exposure_unit=0.1,
        )
        report["candidate_status"] = "EVALUATED"
        report["reference_test_metrics"] = _metrics(comparison.reference)
        report["candidate_test_metrics"] = _metrics(comparison.candidate)
        report["candidate_minus_reference_pr_auc"] = comparison.pr_auc_delta
        report["candidate_minus_reference_brier_score"] = comparison.brier_score_delta
        reports.append(report)
        calibrated_candidates.append(candidate)

    package_info: dict[str, Any] | None = None
    if calibrated_candidates:
        package = build_m1_model_package(
            calibrated_candidates,
            dataset,
            model_version="m1-stiehl-v3-logistic-research-v1",
            training_run_id=f"m1-stiehl-v3-{dataset.split_manifest.manifest_sha256[:16]}",
            calibration_version="stiehl-v3-isotonic-v1",
            prediction_schema_version="ai.prediction.v1",
            code_revision=code_revision,
            model_artifact_ref="local-research-artifact://m1-model-artifact.json",
        )
        (output_dir / "m1-model-manifest.json").write_text(
            json.dumps(
                _plain_json(package.manifest),
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n",
            encoding="utf-8",
        )
        (output_dir / "m1-model-artifact.json").write_bytes(package.model_artifact)
        package_info = {
            "model_version": package.manifest["model_version"],
            "package_sha256": package.package_sha256,
            "model_artifact_sha256": package.model_artifact_sha256,
            "target_count": len(calibrated_candidates),
        }
    result = {
        "source_doi": "10.17632/zpxs87bjt8.3",
        "source_archive_sha256": observed_archive_sha,
        "dataset_version": dataset.dataset_version,
        "feature_set_version": dataset.feature_set_version,
        "label_definition_version": dataset.label_definition_version,
        "split_id": dataset.split_manifest.split_id,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
        "split_assignments": {
            key: value.value
            for key, value in dataset.split_manifest.assignments.items()
        },
        "example_count": len(dataset.examples),
        "code_revision": code_revision,
        "decision_threshold": 0.5,
        "false_alarm_rate_limit_per_milling_run": 0.1,
        "reports": reports,
        "model_package": package_info,
        "promotion_decision": "NOT_MADE_BY_TRAINING_OR_EVALUATION",
    }
    (output_dir / "m1-benchmark.json").write_text(
        json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--extraction-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    train(args.archive, args.extraction_root, args.output_dir)


if __name__ == "__main__":
    main()
