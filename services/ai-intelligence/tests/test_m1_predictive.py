from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from ai_intelligence.predictive import (
    FeatureOrigin,
    FeatureValue,
    FinalPartitionAccessDenied,
    M1DataError,
    M1Dataset,
    M1Example,
    M1Outcome,
    M1RiskPredictor,
    M1Target,
    M1TargetKind,
    M1TrainingError,
    ModelPackageError,
    Partition,
    SplitManifest,
    ThresholdOperator,
    ThresholdRule,
    build_m1_model_package,
    calibrate_on_cal,
    calibrate_on_validation,
    compare_baselines,
    evaluate_on_partition,
    evaluate_on_test,
    fit_historical_prior,
    fit_logistic_baseline,
    fit_threshold_baseline,
)

BASE_TIME = datetime(2026, 12, 1, 12, tzinfo=UTC)
TARGET = M1Target(
    M1TargetKind.FAILURE_WITHIN_HORIZON,
    horizon_id="source-defined-horizon-short",
    label_definition_version="m1-labels-v1",
)


def _example(
    sample_id: str,
    partition: Partition,
    value: float,
    label: bool | None,
    *,
    target: M1Target = TARGET,
    group: str | None = None,
    event_delay_seconds: int = 1800,
) -> M1Example:
    prediction_time = BASE_TIME + timedelta(minutes=len(sample_id))
    outcome = M1Outcome(
        label,
        prediction_time + timedelta(seconds=event_delay_seconds) if label else None,
    )
    return M1Example(
        sample_id=sample_id,
        machine_id=f"machine-{sample_id}",
        split_group_id=group or f"group-{sample_id}",
        prediction_time=prediction_time,
        feature_cutoff_time=prediction_time,
        features={
            "vibration_rms": FeatureValue(
                value=value,
                observed_at=prediction_time - timedelta(seconds=10),
                origin=FeatureOrigin.OBSERVED,
            ),
            "load_ratio": FeatureValue(
                value=min(value * 0.8 + 0.1, 1.0),
                observed_at=prediction_time - timedelta(seconds=20),
                origin=FeatureOrigin.DERIVED_OBSERVED,
                derivation_lineage=("telemetry:load", "feature:load_ratio-v1"),
            ),
        },
        outcomes={target.key: outcome},
        operational_exposure=1.0,
        exposure_unit="fixture-time-unit",
    )


def _dataset(*, include_final: bool = False) -> M1Dataset:
    rows = [
        _example("train-0", Partition.TRAIN, 0.1, False),
        _example("train-1", Partition.TRAIN, 0.9, True),
        _example("train-2", Partition.TRAIN, 0.2, False),
        _example("train-3", Partition.TRAIN, 0.8, True),
        _example("validation-0", Partition.VALIDATION, 0.2, False),
        _example("validation-1", Partition.VALIDATION, 0.9, True),
        _example("validation-2", Partition.VALIDATION, 0.4, False),
        _example("validation-3", Partition.VALIDATION, 0.8, True),
        _example("test-0", Partition.TEST, 0.1, False),
        _example("test-1", Partition.TEST, 0.8, True),
        _example("test-2", Partition.TEST, 0.3, False),
        _example("test-3", Partition.TEST, 0.95, True),
        _example("test-4", Partition.TEST, 0.5, None),
    ]
    if include_final:
        rows.append(_example("final-0", Partition.FINAL, 0.9, True))
    assignments = {row.split_group_id: Partition.TRAIN for row in rows}
    for row in rows:
        if row.sample_id.startswith("validation"):
            assignments[row.split_group_id] = Partition.VALIDATION
        elif row.sample_id.startswith("test"):
            assignments[row.split_group_id] = Partition.TEST
        elif row.sample_id.startswith("final"):
            assignments[row.split_group_id] = Partition.FINAL
    return M1Dataset(
        dataset_version="fixture-dataset-v1",
        feature_set_version="fixture-features-v1",
        label_definition_version=TARGET.label_definition_version,
        targets=(TARGET,),
        split_manifest=SplitManifest.build("fixture-split-v1", "1", assignments),
        examples=tuple(rows),
    )


def test_point_in_time_features_reject_future_and_oracle_inputs() -> None:
    with pytest.raises(M1DataError, match="Oracle or future outcomes"):
        FeatureValue(0.2, BASE_TIME, FeatureOrigin.ORACLE_ONLY)

    prediction_time = BASE_TIME + timedelta(minutes=1)
    with pytest.raises(M1DataError, match="newer than the feature cutoff"):
        M1Example(
            sample_id="future-feature",
            machine_id="machine-1",
            split_group_id="group-1",
            prediction_time=prediction_time,
            feature_cutoff_time=prediction_time,
            features={
                "future": FeatureValue(
                    1.0,
                    prediction_time + timedelta(seconds=1),
                    FeatureOrigin.OBSERVED,
                )
            },
            outcomes={},
            operational_exposure=1.0,
            exposure_unit="fixture-time-unit",
        )


def test_v2_calibration_fits_only_cal_and_keeps_validation_separate() -> None:
    original = _dataset()
    rows = list(original.examples)
    rows.extend(
        [
            _example("new-validation-0", Partition.VALIDATION, 0.15, False),
            _example("new-validation-1", Partition.VALIDATION, 0.85, True),
        ]
    )
    assignments = dict(original.split_manifest.assignments)
    for group, partition in tuple(assignments.items()):
        if partition is Partition.VALIDATION:
            assignments[group] = Partition.CAL
    assignments["group-new-validation-0"] = Partition.VALIDATION
    assignments["group-new-validation-1"] = Partition.VALIDATION
    dataset = replace(
        original,
        split_manifest=SplitManifest.build("fixture-split-v2", "2", assignments),
        examples=tuple(rows),
    )
    estimator = fit_historical_prior(dataset, TARGET)
    calibrated = calibrate_on_cal(estimator, dataset, "calibration-v2")
    assert calibrated.calibrator is not None
    assert calibrated.calibrator.fit_partition == "CAL"
    assert (
        calibrated.calibrator.calibration_protocol_version == "disjoint-calibration-v2"
    )
    assert calibrated.calibrator.calibration_group_count == 4
    with pytest.raises(M1TrainingError, match="requires calibrate_on_cal"):
        calibrate_on_validation(estimator, dataset, "wrong-validation-calibration")


def test_censored_labels_are_not_converted_to_negative_and_events_must_be_future() -> (
    None
):
    sample = _example("test-censored", Partition.TEST, 0.3, None)
    assert sample.outcomes[TARGET.key].value is None

    with pytest.raises(M1DataError, match="after prediction_time"):
        M1Example(
            sample_id="past-event",
            machine_id="machine-1",
            split_group_id="group-1",
            prediction_time=BASE_TIME,
            feature_cutoff_time=BASE_TIME,
            features={
                "vibration_rms": FeatureValue(0.1, BASE_TIME, FeatureOrigin.OBSERVED)
            },
            outcomes={TARGET.key: M1Outcome(True, BASE_TIME)},
            operational_exposure=1.0,
            exposure_unit="fixture-time-unit",
        )


def test_split_manifest_is_frozen_and_digest_bound() -> None:
    manifest = SplitManifest.build(
        "split", "v1", {"machine-1-window-a": Partition.TRAIN}
    )
    assert manifest.frozen
    with pytest.raises(M1DataError, match="digest"):
        replace(manifest, manifest_sha256="0" * 64)
    with pytest.raises(M1DataError, match="frozen"):
        replace(manifest, frozen=False)


def test_all_rows_in_one_split_group_follow_its_single_manifest_assignment() -> None:
    train = _example("train-a", Partition.TRAIN, 0.1, False, group="machine-window")
    test = _example("test-a", Partition.TEST, 0.9, True, group="machine-window")
    manifest = SplitManifest.build("split", "v1", {"machine-window": Partition.TRAIN})
    dataset = M1Dataset(
        "dataset",
        "features",
        TARGET.label_definition_version,
        (TARGET,),
        manifest,
        (train, test),
    )
    assert len(dataset.rows(Partition.TRAIN)) == 2
    assert dataset.rows(Partition.TEST) == ()


def test_final_partition_is_sealed_from_normal_training_and_evaluation() -> None:
    dataset = _dataset(include_final=True)
    with pytest.raises(FinalPartitionAccessDenied, match="sealed"):
        dataset.rows(Partition.FINAL)
    with pytest.raises(FinalPartitionAccessDenied, match="sealed"):
        dataset.labeled_rows(TARGET, Partition.FINAL)


def test_b0_b1_and_b2_fit_only_on_training_partition_and_are_deterministic() -> None:
    dataset = _dataset()
    prior = fit_historical_prior(dataset, TARGET)
    threshold = fit_threshold_baseline(
        dataset,
        TARGET,
        ThresholdRule("vibration_rms", ThresholdOperator.GREATER_OR_EQUAL, 0.7),
    )
    logistic = fit_logistic_baseline(dataset, TARGET, ("vibration_rms", "load_ratio"))
    repeated = fit_logistic_baseline(dataset, TARGET, ("vibration_rms", "load_ratio"))
    assert prior.prior_probability == 0.5
    assert threshold.raw_score({"vibration_rms": 0.8}) == 1.0
    assert logistic.coefficients == repeated.coefficients


def test_logistic_candidate_fails_closed_when_training_partition_has_one_class() -> (
    None
):
    dataset = _dataset()
    only_negative = tuple(
        replace(row, outcomes={TARGET.key: M1Outcome(False)})
        if row.sample_id.startswith("train")
        else row
        for row in dataset.examples
    )
    one_class_dataset = replace(dataset, examples=only_negative)
    with pytest.raises(ValueError, match="both classes"):
        fit_logistic_baseline(one_class_dataset, TARGET, ("vibration_rms",))


def test_calibration_uses_validation_only_and_requires_both_classes() -> None:
    dataset = _dataset()
    prior = fit_historical_prior(dataset, TARGET)
    calibrated = calibrate_on_validation(prior, dataset, "calibration-v1")
    assert calibrated.calibrator is not None
    assert calibrated.calibrator.validation_sample_count == 4
    assert calibrated.predict({}) == pytest.approx(0.5)

    only_positive = tuple(
        replace(
            row,
            outcomes={
                TARGET.key: M1Outcome(True, row.prediction_time + timedelta(seconds=30))
            },
        )
        if row.sample_id.startswith("validation")
        else row
        for row in dataset.examples
    )
    one_class_validation = replace(dataset, examples=only_positive)
    with pytest.raises(ValueError, match="positive and negative"):
        calibrate_on_validation(prior, one_class_validation, "calibration-v1")


def test_test_evaluation_reports_separate_discrimination_calibration_and_lead_time() -> (
    None
):
    dataset = _dataset()
    prior = calibrate_on_validation(
        fit_historical_prior(dataset, TARGET), dataset, "calibration-v1"
    )
    metrics = evaluate_on_test(
        prior,
        dataset,
        decision_threshold=0.5,
        max_false_alarms_per_exposure_unit=0.1,
    )
    assert metrics.sample_count == 4
    assert metrics.censored_count == 1
    assert metrics.positive_count == 2
    assert metrics.negative_count == 2
    assert metrics.pr_auc is not None
    assert metrics.brier_score == pytest.approx(0.25)
    assert metrics.recall == 1.0
    assert metrics.false_alarms_per_exposure_unit == 1.0
    assert metrics.exposure_unit == "fixture-time-unit"
    assert metrics.calibration_error == 0.0
    assert metrics.calibration_curve[0].observed_event_rate == 0.5
    assert metrics.mean_detected_event_lead_time_seconds == 1800.0


def test_partition_evaluation_records_validation_and_keeps_final_sealed() -> None:
    dataset = _dataset(include_final=True)
    calibrated = calibrate_on_validation(
        fit_historical_prior(dataset, TARGET), dataset, "calibration-v1"
    )
    validation = evaluate_on_partition(
        calibrated,
        dataset,
        partition=Partition.VALIDATION,
        decision_threshold=0.5,
        max_false_alarms_per_exposure_unit=0.1,
    )
    assert validation.partition is Partition.VALIDATION
    assert validation.sample_count == 4
    with pytest.raises(FinalPartitionAccessDenied, match="sealed"):
        evaluate_on_partition(
            calibrated,
            dataset,
            partition=Partition.FINAL,
            decision_threshold=0.5,
            max_false_alarms_per_exposure_unit=0.1,
        )


def test_baseline_comparison_is_descriptive_and_does_not_promote() -> None:
    dataset = _dataset()
    prior = calibrate_on_validation(
        fit_historical_prior(dataset, TARGET), dataset, "calibration-v1"
    )
    logistic = calibrate_on_validation(
        fit_logistic_baseline(dataset, TARGET, ("vibration_rms",)),
        dataset,
        "calibration-v1",
    )
    comparison = compare_baselines(
        prior,
        logistic,
        dataset,
        decision_threshold=0.5,
        max_false_alarms_per_exposure_unit=0.1,
    )
    assert comparison.reference.algorithm.value == "B0_HISTORICAL_EVENT_PRIOR"
    assert comparison.candidate.algorithm.value == "B2_LOGISTIC_CLASSIFIER"
    assert comparison.promotion_decision == "NOT_MADE_BY_TRAINING_OR_EVALUATION"


def test_m1_model_package_binds_dataset_split_code_and_calibration_lineage() -> None:
    dataset = _dataset()
    estimator = calibrate_on_validation(
        fit_logistic_baseline(dataset, TARGET, ("vibration_rms",)),
        dataset,
        "calibration-v1",
    )
    package = build_m1_model_package(
        estimator,
        dataset,
        model_version="m1-0.1.0",
        training_run_id="training-run-fixture",
        calibration_version="calibration-v1",
        prediction_schema_version="prediction-v1-fixture",
        code_revision="a" * 40,
        model_artifact_ref="artifact://fixture/m1/model",
    )
    assert package.manifest["dataset_version"] == dataset.dataset_version
    assert (
        package.manifest["split_manifest_sha256"]
        == dataset.split_manifest.manifest_sha256
    )
    assert package.manifest["feature_set_version"] == dataset.feature_set_version
    assert (
        package.manifest["label_definition_version"] == TARGET.label_definition_version
    )
    assert package.manifest["calibration_version"] == "calibration-v1"
    assert package.manifest["model_artifact_sha256"] == package.model_artifact_sha256
    assert len(package.package_sha256) == 64


def test_m1_multi_horizon_predictions_and_package_keep_horizons_explicit() -> None:
    base = _dataset()
    targets = tuple(
        M1Target(
            TARGET.kind,
            horizon_id=f"m1-horizon-{label}",
            label_definition_version=TARGET.label_definition_version,
        )
        for label in ("short", "medium", "long")
    )
    rows = tuple(
        replace(
            row,
            outcomes={target.key: row.outcomes[TARGET.key] for target in targets},
        )
        for row in base.examples
    )
    dataset = replace(base, targets=targets, examples=rows)
    estimators = tuple(
        calibrate_on_validation(
            fit_historical_prior(dataset, target), dataset, "m1-calibration-bundle-v1"
        )
        for target in targets
    )
    predictor = M1RiskPredictor(tuple(reversed(estimators)))
    estimates = predictor.predict({})

    assert [estimate.horizon_id for estimate in estimates] == [
        "m1-horizon-long",
        "m1-horizon-medium",
        "m1-horizon-short",
    ]
    assert all(estimate.target_kind is TARGET.kind for estimate in estimates)
    assert all(estimate.probability == pytest.approx(0.5) for estimate in estimates)
    assert all(
        estimate.calibration_version == "m1-calibration-bundle-v1"
        for estimate in estimates
    )

    kwargs = {
        "model_version": "m1-multihorizon-v1",
        "training_run_id": "training-run-fixture",
        "calibration_version": "m1-calibration-bundle-v1",
        "prediction_schema_version": "prediction-v1-fixture",
        "code_revision": "a" * 40,
        "model_artifact_ref": "artifact://fixture/m1/multihorizon",
    }
    package = build_m1_model_package(estimators, dataset, **kwargs)
    reversed_package = build_m1_model_package(
        tuple(reversed(estimators)), dataset, **kwargs
    )
    assert package.manifest["targets"] == (
        {"target_name": TARGET.kind.value, "target_horizon_id": "m1-horizon-long"},
        {"target_name": TARGET.kind.value, "target_horizon_id": "m1-horizon-medium"},
        {"target_name": TARGET.kind.value, "target_horizon_id": "m1-horizon-short"},
    )
    assert package.model_artifact == reversed_package.model_artifact
    assert package.package_sha256 == reversed_package.package_sha256
    with pytest.raises(TypeError):
        package.manifest["targets"][0]["target_horizon_id"] = "changed"
    with pytest.raises(ModelPackageError, match="estimator lineage"):
        build_m1_model_package(
            estimators,
            replace(dataset, dataset_version="different-dataset-v1"),
            **kwargs,
        )


def test_model_package_rejects_uncalibrated_or_wrong_version_estimators() -> None:
    dataset = _dataset()
    estimator = fit_historical_prior(dataset, TARGET)
    kwargs = {
        "model_version": "m1-0.1.0",
        "training_run_id": "training-run-fixture",
        "calibration_version": "calibration-v1",
        "prediction_schema_version": "prediction-v1-fixture",
        "code_revision": "a" * 40,
        "model_artifact_ref": "artifact://fixture/m1/model",
    }
    with pytest.raises(ModelPackageError, match="uncalibrated"):
        build_m1_model_package(estimator, dataset, **kwargs)

    calibrated = calibrate_on_validation(estimator, dataset, "calibration-v2")
    with pytest.raises(ModelPackageError, match="calibration version"):
        build_m1_model_package(calibrated, dataset, **kwargs)
