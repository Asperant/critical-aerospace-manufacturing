from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest
from ai_intelligence.predictive.m2 import (
    M2DataError,
    M2Example,
    M2Feature,
    M2FeatureOrigin,
    M2FinalPartitionDenied,
    M2IntervalCalibrator,
    M2ModelPackage,
    M2Outcome,
    M2Partition,
    M2Predictor,
    M2SplitManifest,
    M2Target,
    compare_m2_baselines,
    evaluate_m2,
    fit_historical_route_family_mean,
    fit_nominal_remaining_work,
    fit_ridge_regression,
)


def _example(
    sample_id: str,
    partition_group: str,
    remaining: int | None,
    *,
    workload: float,
    due_date: int | None = 110,
) -> M2Example:
    run_id = f"run-{partition_group}"
    lot_id = f"lot-{partition_group}"
    return M2Example(
        sample_id=sample_id,
        lot_id=lot_id,
        simulation_run_id=run_id,
        prediction_time=100,
        feature_cutoff_time=100,
        simulation_time_unit="sim_tick",
        route_position="finish-cnc",
        product_family="turbine-disc",
        nominal_remaining_work=M2Feature(
            value=max(0, (remaining or 12) - 3),
            observed_at=95,
            origin=M2FeatureOrigin.DERIVED_OBSERVED,
            derivation_lineage=("route-revision:7", "nominal-duration-table:3"),
        ),
        due_date=due_date,
        due_date_known_at=90 if due_date is not None else None,
        features={
            "workload": M2Feature(
                value=workload,
                observed_at=99,
                origin=M2FeatureOrigin.OBSERVED_OPERATIONAL,
            )
        },
        outcome=M2Outcome(None if remaining is None else 100 + remaining),
    )


def _dataset(*, changed_test_outcomes: bool = False):
    rows = [
        _example("train-1", "train-1", 8, workload=1.0),
        _example("train-2", "train-2", 10, workload=2.0),
        _example("train-3", "train-3", 12, workload=3.0),
        _example("train-4", "train-4", 14, workload=4.0),
        _example("validation-1", "validation-1", 9, workload=1.5),
        _example("validation-2", "validation-2", 13, workload=3.5),
        _example(
            "test-1", "test-1", 8 if not changed_test_outcomes else 18, workload=1.0
        ),
        _example(
            "test-2", "test-2", 12 if not changed_test_outcomes else 20, workload=2.5
        ),
        _example(
            "test-3", "test-3", 16 if not changed_test_outcomes else 22, workload=4.0
        ),
        _example("test-censored", "test-censored", None, workload=5.0),
    ]
    assignments = {
        row.split_group_id: (
            M2Partition.TRAIN
            if row.sample_id.startswith("train-")
            else M2Partition.VALIDATION
            if row.sample_id.startswith("validation-")
            else M2Partition.TEST
        )
        for row in rows
    }
    from ai_intelligence.predictive.m2 import M2Dataset

    return M2Dataset(
        dataset_version="sim-fixture-v1",
        feature_set_version="m2-features-v1",
        target=M2Target("remaining-cycle-time-v1"),
        split_manifest=M2SplitManifest.build("split-v1", "1", assignments),
        examples=tuple(rows),
    )


def _b2_predictor(dataset) -> M2Predictor:
    estimator = fit_ridge_regression(dataset, ("workload",), l2_penalty=0.1)
    calibrator = M2IntervalCalibrator.fit(
        estimator,
        dataset,
        coverage_level=0.8,
        version="m2-calibration-v1",
    )
    return M2Predictor(estimator, calibrator)


def test_point_in_time_and_oracle_features_are_rejected() -> None:
    base = _example("sample", "group", 12, workload=1.0)
    with pytest.raises(M2DataError, match="Oracle"):
        M2Feature(1.0, 99, M2FeatureOrigin.ORACLE_ONLY)
    with pytest.raises(M2DataError, match="newer than the feature cutoff"):
        replace(
            base,
            features={
                "workload": M2Feature(1.0, 101, M2FeatureOrigin.OBSERVED_OPERATIONAL)
            },
        )
    with pytest.raises(M2DataError, match="point-in-time availability"):
        replace(base, due_date=110, due_date_known_at=None)
    with pytest.raises(M2DataError, match="finite number"):
        M2Feature(True, 99, M2FeatureOrigin.OBSERVED_OPERATIONAL)


def test_labels_use_simulation_time_and_censor_incomplete_lots() -> None:
    completed = _example("completed", "g1", 12, workload=1.0, due_date=110)
    censored = _example("censored", "g2", None, workload=2.0)

    assert completed.remaining_cycle_time == 12.0
    assert completed.tardy is True
    assert censored.remaining_cycle_time is None
    assert censored.tardy is None
    assert completed.split_group_id == '["run-g1","lot-g1"]'
    with pytest.raises(M2DataError, match="must occur after prediction time"):
        replace(completed, outcome=M2Outcome(100))


def test_final_partition_is_sealed() -> None:
    dataset = _dataset()

    with pytest.raises(M2FinalPartitionDenied, match="sealed"):
        dataset.rows(M2Partition.FINAL)


def test_baselines_evaluate_with_censoring_and_compare_without_promotion() -> None:
    dataset = _dataset()
    b0 = fit_nominal_remaining_work(dataset)
    b1 = fit_historical_route_family_mean(dataset)
    b2_predictor = _b2_predictor(dataset)
    b0_predictor = M2Predictor(
        b0,
        M2IntervalCalibrator.fit(
            b0, dataset, coverage_level=0.8, version="b0-calibration-v1"
        ),
    )
    result = evaluate_m2(b2_predictor, dataset)
    comparison = compare_m2_baselines(b0_predictor, b2_predictor, dataset)

    assert b1.predict_remaining(dataset.rows(M2Partition.TEST)[0]) >= 0
    assert result.sample_count == 3
    assert result.censored_count == 1
    assert result.tardy_count == 2
    assert result.tardiness_pr_auc is not None
    assert 0 <= result.interval_coverage <= 1
    assert result.mean_interval_width >= 0
    assert comparison.promotion_decision == "NOT_MADE_BY_TRAINING_OR_EVALUATION"


def test_prediction_returns_interval_completion_and_due_date_risk() -> None:
    dataset = _dataset()
    predictor = _b2_predictor(dataset)
    row = dataset.rows(M2Partition.TEST)[0]
    prediction = predictor.predict(row)

    assert prediction.remaining_cycle_time_lower <= prediction.remaining_cycle_time
    assert prediction.remaining_cycle_time <= prediction.remaining_cycle_time_upper
    assert prediction.estimated_completion_time == 100 + prediction.remaining_cycle_time
    assert prediction.tardiness_risk is not None
    assert 0 <= prediction.tardiness_risk <= 1
    assert (
        predictor.predict(
            replace(row, due_date=None, due_date_known_at=None)
        ).tardiness_risk
        is None
    )


def test_model_package_is_deterministic_and_binds_lineage() -> None:
    dataset = _dataset()
    predictor = _b2_predictor(dataset)
    evaluation = evaluate_m2(predictor, dataset)
    package = M2ModelPackage(
        model_version="m2-model-v1",
        training_run_id="training-run-1",
        source_revision="fixture-source-revision",
        runtime_environment="CPython 3.11 deterministic baseline",
        random_seed=None,
        predictor=predictor,
        label_definition_version=dataset.target.label_definition_version,
        evaluation=evaluation,
    )
    envelope = json.loads(package.to_json())
    canonical_artifact = json.dumps(
        envelope["artifact"], sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()

    assert package.to_json() == package.to_json()
    assert hashlib.sha256(canonical_artifact).hexdigest() == package.artifact_sha256
    assert envelope["artifact_sha256"] == package.artifact_sha256
    assert (
        envelope["artifact"]["lineage"]["label_definition_version"]
        == "remaining-cycle-time-v1"
    )
    assert (
        envelope["artifact"]["lineage"]["split_manifest_sha256"]
        == dataset.split_manifest.manifest_sha256
    )


def test_test_partition_outcomes_do_not_change_fitted_model_or_calibration() -> None:
    original = _dataset()
    changed_test_labels = _dataset(changed_test_outcomes=True)
    original_model = fit_ridge_regression(original, ("workload",), l2_penalty=0.1)
    changed_model = fit_ridge_regression(
        changed_test_labels, ("workload",), l2_penalty=0.1
    )
    original_calibration = M2IntervalCalibrator.fit(
        original_model, original, coverage_level=0.8, version="cal-v1"
    )
    changed_calibration = M2IntervalCalibrator.fit(
        changed_model, changed_test_labels, coverage_level=0.8, version="cal-v1"
    )

    assert original_model.coefficients == changed_model.coefficients
    assert (
        original_calibration.residual_distribution
        == changed_calibration.residual_distribution
    )
