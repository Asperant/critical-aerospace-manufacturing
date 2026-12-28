"""Deterministic M3 baseline training and package assembly."""

from __future__ import annotations

import json
import tempfile
from dataclasses import fields
from pathlib import Path
from typing import Any

from .m3 import (
    M3Algorithm,
    M3Calibrator,
    M3Dataset,
    M3ModelPackage,
    M3Predictor,
    evaluate_m3,
    fit_gradient_boosted_trees,
    fit_logistic_regression,
    fit_machine_recipe_prior,
    fit_route_prior,
)


def _metric_dict(metrics: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for item in fields(metrics):
        value = getattr(metrics, item.name)
        if item.name in {"algorithm", "prevalence_profile"}:
            value = value.value
        elif item.name == "slices":
            value = {name: dict(values) for name, values in value.items()}
        result[item.name] = value
    return result


def run_m3_training(
    dataset: M3Dataset,
    *,
    output_dir: Path,
    source_revision: str,
    training_run_id: str,
    model_version_prefix: str,
    calibration_version: str,
    runtime_environment: str,
    inspection_budget_fraction: float,
    dataset_sha256: str,
) -> dict[str, Any]:
    """Fit B0–B3, calibrate on VALIDATION, evaluate TEST, and package results."""
    if output_dir.exists():
        raise ValueError("refusing to overwrite existing M3 training output")
    feature_names = dataset.feature_names()
    fitters = (
        (M3Algorithm.ROUTE_PRIOR, lambda: fit_route_prior(dataset)),
        (M3Algorithm.MACHINE_RECIPE_PRIOR, lambda: fit_machine_recipe_prior(dataset)),
        (
            M3Algorithm.LOGISTIC_REGRESSION,
            lambda: fit_logistic_regression(dataset, feature_names),
        ),
        (
            M3Algorithm.GRADIENT_BOOSTED_TREES,
            lambda: fit_gradient_boosted_trees(dataset, feature_names),
        ),
    )
    results: dict[str, Any] = {}
    packages: list[tuple[str, str]] = []
    for algorithm, fit in fitters:
        estimator = fit()
        calibrator = M3Calibrator.fit(
            estimator,
            dataset,
            version=f"{calibration_version}-{algorithm.value.lower()}",
        )
        predictor = M3Predictor(estimator, calibrator)
        metrics = evaluate_m3(
            predictor,
            dataset,
            inspection_budget_fraction=inspection_budget_fraction,
        )
        package = M3ModelPackage.build(
            model_version=f"{model_version_prefix}-{algorithm.value.lower()}",
            training_run_id=training_run_id,
            source_revision=source_revision,
            runtime_environment=runtime_environment,
            predictor=predictor,
            evaluation=metrics,
            dataset=dataset,
        )
        name = f"{algorithm.value.lower()}.model-package.json"
        packages.append((name, package.to_json()))
        results[algorithm.value] = {
            "metrics": _metric_dict(metrics),
            "model_version": package.model_version,
            "package_sha256": package.artifact_sha256,
            "evaluation_disposition": (
                "BENCHMARK_ELIGIBLE_FOR_REVIEW"
                if metrics.benchmark_eligible
                else "FIXTURE_OR_NONREPRESENTATIVE_ONLY"
            ),
        }
    report = {
        "schema": "m3-benchmark-result/v1",
        "target": "defect_present_at_next_inspection",
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset_sha256,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
        "source_revision": source_revision,
        "training_run_id": training_run_id,
        "runtime_environment": runtime_environment,
        "promotion_decision": "NOT_MADE_BY_TRAINING_OR_EVALUATION",
        "registry_registration": "NOT_ATTEMPTED",
        "mlflow_recording": "NOT_ATTEMPTED",
        "baselines": results,
    }
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="m3-run-", dir=output_dir.parent) as temp:
        staging = Path(temp)
        (staging / "benchmark.json").write_text(
            json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        for name, package in packages:
            (staging / name).write_text(package, encoding="utf-8")
        staging.rename(output_dir)
    return report
