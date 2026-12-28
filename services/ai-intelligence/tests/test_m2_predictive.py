from __future__ import annotations

import hashlib
import json
import math
import urllib.parse
from dataclasses import replace
from pathlib import Path
from typing import Any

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
from ai_intelligence.predictive.m2_mlflow import M2MlflowError, M2MlflowTracker
from ai_intelligence.predictive.m2_model_package import (
    M2ModelPackageError,
    load_m2_model_package,
)
from ai_intelligence.predictive.serving import (
    M2PredictionAdapter,
    M2PredictionInput,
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


def test_m2_split_v2_keeps_cal_distinct_and_binds_lineage_policy() -> None:
    assignments = {
        "m2-lineage-v1:train": M2Partition.TRAIN,
        "m2-lineage-v1:validation": M2Partition.VALIDATION,
        "m2-lineage-v1:cal": M2Partition.CAL,
        "m2-lineage-v1:test": M2Partition.TEST,
    }

    split = M2SplitManifest.build(
        "split-v2",
        "2",
        assignments,
        grouping_policy_version="m2-canonical-lot-component-lineage-v1",
    )

    assert split.assignments["m2-lineage-v1:validation"] is M2Partition.VALIDATION
    assert split.assignments["m2-lineage-v1:cal"] is M2Partition.CAL
    assert split.grouping_policy_version == "m2-canonical-lot-component-lineage-v1"
    assert (
        split.manifest_sha256
        != hashlib.sha256(
            json.dumps(
                {key: value.value for key, value in sorted(assignments.items())},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
    )
    with pytest.raises(M2DataError, match="canonical lot/component lineage"):
        M2SplitManifest.build("bad-v2", "2", assignments)


def _mlflow_packages(dataset, run_id: str) -> tuple[M2ModelPackage, ...]:
    packages: list[M2ModelPackage] = []
    for estimator in (
        fit_nominal_remaining_work(dataset),
        fit_historical_route_family_mean(dataset),
    ):
        calibrator = M2IntervalCalibrator.fit(
            estimator,
            dataset,
            coverage_level=0.8,
            version=f"{estimator.algorithm.value.lower()}-cal-v1",
        )
        predictor = M2Predictor(estimator, calibrator)
        packages.append(
            M2ModelPackage(
                model_version=f"{estimator.algorithm.value.lower()}-v1",
                training_run_id=run_id,
                source_revision="abc123",
                runtime_environment="test-runtime",
                random_seed=None,
                predictor=predictor,
                label_definition_version=dataset.target.label_definition_version,
                evaluation=evaluate_m2(predictor, dataset),
                artifact_format_version=(
                    "m2-model-package-v2"
                    if calibrator.calibration_protocol_version
                    == "disjoint-calibration-v2"
                    else "m2-model-package-v1"
                ),
            )
        )
    return tuple(packages)


def test_m2_package_load_and_prediction_event_are_digest_bound() -> None:
    import jsonschema

    dataset = _dataset()
    original = _mlflow_packages(dataset, "m2-serving-run")[0]
    loaded = load_m2_model_package(
        original.to_json().encode(),
        expected_package_sha256=original.artifact_sha256,
    )
    row = dataset.rows(M2Partition.TEST)[0]
    inputs = M2PredictionInput(
        lot_id=row.lot_id,
        lot_revision="lot-revision-11",
        world_id="world-m2-test",
        input_revision="input-revision-17",
        simulation_run_id=row.simulation_run_id,
        prediction_time=row.prediction_time,
        feature_cutoff_time=row.feature_cutoff_time,
        simulation_time_unit=row.simulation_time_unit,
        route_position=row.route_position,
        product_family=row.product_family,
        nominal_remaining_work=row.nominal_remaining_work,
        due_date=row.due_date,
        due_date_known_at=row.due_date_known_at,
        features=row.features,
        inference_policy_version="m2-inference-v1",
        base_twin_revision="twin-revision-5",
    )

    payload = M2PredictionAdapter(loaded).predict(inputs)
    schema_path = Path(__file__).parents[1] / "contracts/v1/prediction.v1.schema.json"
    jsonschema.validate(payload, json.loads(schema_path.read_text()))
    assert payload["prediction_type"] == "M2"
    assert payload["model_identity"]["model_package_sha256"] == original.artifact_sha256
    assert payload["input_context"]["simulation_run_id"] == row.simulation_run_id
    assert "outcome" not in payload

    with pytest.raises(M2ModelPackageError, match="digest mismatch"):
        load_m2_model_package(
            original.to_json().replace(original.model_version, "tampered").encode(),
            expected_package_sha256=original.artifact_sha256,
        )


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


def test_development_split_rejects_final_assignment_and_extra_groups() -> None:
    dataset = _dataset()
    assignments = dict(dataset.split_manifest.assignments)
    assignments["unused-lineage-group"] = M2Partition.FINAL
    with pytest.raises(M2DataError, match="FINAL groups cannot be assigned"):
        M2SplitManifest.build("split-final", "1", assignments)

    assignments = dict(dataset.split_manifest.assignments)
    assignments["unused-lineage-group"] = M2Partition.TEST
    split = M2SplitManifest.build("split-extra", "1", assignments)
    with pytest.raises(M2DataError, match="assignments must exactly match"):
        replace(dataset, split_manifest=split)


def test_dataset_and_split_manifest_must_bind_the_same_grouping_policy() -> None:
    with pytest.raises(M2DataError, match="grouping policies differ"):
        replace(_dataset(), grouping_policy_version="unbound-grouping-policy-v1")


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


def test_m2_mlflow_persists_lineage_metrics_and_model_artifacts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = _dataset()
    packages = _mlflow_packages(dataset, "mlflow-run-1")
    report: dict[str, Any] = {
        "training_run_id": "mlflow-run-1",
        "dataset_version": dataset.dataset_version,
        "source_export": {
            "manifest_sha256": hashlib.sha256(b'{"source":"manifest"}').hexdigest(),
            "event_history_sha256": hashlib.sha256(
                b'{"event":"history"}\n'
            ).hexdigest(),
        },
        "baseline_comparison": {
            "reference": {"algorithm": "B0", "sample_count": 3, "mae": 1.0},
            "candidate": {"algorithm": "B1", "sample_count": 3, "mae": 0.5},
        },
    }
    split_artifact = {"sha256": dataset.split_manifest.manifest_sha256}
    dataset_artifact = {"dataset_version": dataset.dataset_version}
    calls: list[tuple[str, str, bytes | None]] = []
    tracker = M2MlflowTracker("http://mlflow.invalid")

    def request(
        method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, Any]:
        calls.append((method, path, body))
        if method == "GET" and "/runs/get?" in path:
            return {"run": {"info": {"status": "FINISHED"}}}
        return {}

    monkeypatch.setattr(tracker._client, "_request", request)
    tracker.log_m2_training(
        dataset=dataset,
        packages=packages,
        report=report,
        dataset_artifact=dataset_artifact,
        split_artifact=split_artifact,
        source_manifest_bytes=b'{"source":"manifest"}',
        source_event_history_bytes=b'{"event":"history"}\n',
        experiment_id="exp-1",
        run_id="mlflow-run-1",
        model_version="m2-fixture-v1",
    )

    uploaded = {
        path.rsplit("/", 1)[-1]: body
        for method, path, body in calls
        if method == "PUT" and body is not None
    }
    assert set(uploaded) == {
        "m2-dataset.json",
        "m2-split-manifest.json",
        "m2-training-report.json",
        "m2-model-package-b0_nominal_remaining_work.json",
        "m2-model-package-b1_historical_route_family_mean.json",
        "source-export-manifest.json",
        "source-event-history.jsonl",
    }
    assert (
        json.loads(uploaded["m2-training-report.json"])["mlflow_recording"]
        == "RECORDED"
    )
    assert uploaded["source-event-history.jsonl"] == b'{"event":"history"}\n'
    batch = next(
        json.loads(body)
        for method, path, body in calls
        if method == "POST" and path.endswith("runs/log-batch") and body is not None
    )
    params = {item["key"]: item["value"] for item in batch["params"]}
    assert params["calibration_partition"] == "VALIDATION"
    metric_keys = {metric["key"] for metric in batch["metrics"]}
    assert "test/reference/B0/mae" in metric_keys
    assert "test/candidate/B1/sample_count" in metric_keys
    assert all(math.isfinite(metric["value"]) for metric in batch["metrics"])
    assert any(
        method == "POST" and path.endswith("runs/update") for method, path, _ in calls
    )
    assert (
        len([call for call in calls if call[0] == "GET" and "/runs/get?" in call[1]])
        == 2
    )


def test_m2_mlflow_records_disjoint_v2_cal_partition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    legacy = _dataset()
    cal_rows = (
        _example("cal-1", "cal-1", 9, workload=1.5),
        _example("cal-2", "cal-2", 13, workload=3.5),
    )
    assignments = dict(legacy.split_manifest.assignments)
    assignments.update({row.split_group_id: M2Partition.CAL for row in cal_rows})
    split = M2SplitManifest.build(
        "split-v2",
        "2",
        assignments,
        grouping_policy_version="m2-canonical-lot-component-lineage-v1",
    )
    dataset = replace(
        legacy,
        dataset_version="sim-fixture-v2",
        split_manifest=split,
        examples=legacy.examples + cal_rows,
        grouping_policy_version="m2-canonical-lot-component-lineage-v1",
    )
    run_id = "mlflow-run-v2"
    packages = _mlflow_packages(dataset, run_id)
    report: dict[str, Any] = {
        "training_run_id": run_id,
        "dataset_version": dataset.dataset_version,
        "source_export": {
            "manifest_sha256": hashlib.sha256(b"manifest").hexdigest(),
            "event_history_sha256": hashlib.sha256(b"events").hexdigest(),
        },
        "baseline_comparison": {
            "reference": {"algorithm": "B0", "sample_count": 1, "mae": 1.0},
            "candidate": {"algorithm": "B1", "sample_count": 1, "mae": 0.5},
        },
    }
    tracker = M2MlflowTracker("http://mlflow.invalid")
    calls: list[tuple[str, str, bytes | None]] = []

    def request(
        method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, Any]:
        calls.append((method, path, body))
        if method == "GET" and "/runs/get?" in path:
            return {"run": {"info": {"status": "FINISHED"}}}
        return {}

    monkeypatch.setattr(tracker._client, "_request", request)
    tracker.log_m2_training(
        dataset=dataset,
        packages=packages,
        report=report,
        dataset_artifact={"dataset_version": dataset.dataset_version},
        split_artifact={"sha256": split.manifest_sha256},
        source_manifest_bytes=b"manifest",
        source_event_history_bytes=b"events",
        experiment_id="exp-1",
        run_id=run_id,
        model_version="m2-v2",
    )

    batch = next(
        json.loads(body)
        for method, path, body in calls
        if method == "POST" and path.endswith("runs/log-batch") and body is not None
    )
    params = {item["key"]: item["value"] for item in batch["params"]}
    assert params["calibration_partition"] == "CAL"


def test_m2_mlflow_artifact_failure_marks_run_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = _dataset()
    run_id = "mlflow-failing-run"
    manifest_bytes = b'{"source":"manifest"}'
    event_bytes = b'{"event":"history"}\n'
    report = {
        "training_run_id": run_id,
        "dataset_version": dataset.dataset_version,
        "source_export": {
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "event_history_sha256": hashlib.sha256(event_bytes).hexdigest(),
        },
        "baseline_comparison": {
            "reference": {"algorithm": "B0", "sample_count": 3, "mae": 1.0},
            "candidate": {"algorithm": "B1", "sample_count": 3, "mae": 0.5},
        },
    }
    updates: list[dict[str, Any]] = []
    tracker = M2MlflowTracker("http://mlflow.invalid")

    def request(
        method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, Any]:
        if method == "PUT":
            raise M2MlflowError("MLflow artifact store unavailable")
        if method == "POST" and path.endswith("runs/update") and body is not None:
            updates.append(json.loads(body))
        return {}

    monkeypatch.setattr(tracker._client, "_request", request)
    with pytest.raises(M2MlflowError, match="artifact store unavailable"):
        tracker.log_m2_training(
            dataset=dataset,
            packages=_mlflow_packages(dataset, run_id),
            report=report,
            dataset_artifact={"dataset_version": dataset.dataset_version},
            split_artifact={"sha256": dataset.split_manifest.manifest_sha256},
            source_manifest_bytes=manifest_bytes,
            source_event_history_bytes=event_bytes,
            experiment_id="exp-1",
            run_id=run_id,
            model_version="m2-fixture-v1",
        )

    assert len(updates) == 1
    assert updates[0]["status"] == "FAILED"
    assert updates[0]["run_id"] == run_id


def test_m2_mlflow_prepares_run_with_immutable_source_tags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker = M2MlflowTracker("http://mlflow.invalid")
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def request(
        method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, Any]:
        parsed = json.loads(body) if body is not None else None
        calls.append((method, path, parsed))
        if path.startswith("/api/2.0/mlflow/experiments/get-by-name?"):
            raise M2MlflowError("MLflow resource does not exist (HTTP 404)")
        if path == "/api/2.0/mlflow/experiments/create":
            return {"experiment_id": "exp-1"}
        if path == "/api/2.0/mlflow/runs/create":
            return {"run": {"info": {"run_id": "mlflow-run-2"}}}
        return {}

    monkeypatch.setattr(tracker._client, "_request", request)
    experiment_id, run_id = tracker.prepare_m2_run(
        _dataset(),
        experiment_name="m2-test",
        user_id="test-user",
        model_version="m2-fixture-v1",
        code_revision="abc123",
        source_manifest_sha256="a" * 64,
        source_event_sha256="b" * 64,
        nominal_work_profile_sha256="c" * 64,
    )

    assert (experiment_id, run_id) == ("exp-1", "mlflow-run-2")
    payload = next(body for method, path, body in calls if path.endswith("runs/create"))
    tags = {tag["key"]: tag["value"] for tag in payload["tags"]}
    assert tags["cap.dataset_version"] == "sim-fixture-v1"
    assert tags["cap.source_manifest_sha256"] == "a" * 64
    assert tags["cap.source_event_history_sha256"] == "b" * 64
    assert tags["cap.nominal_work_profile_sha256"] == "c" * 64
    assert tags["cap.oracle_data_included"] == "false"
    assert tags["cap.final_partition_accessed"] == "false"
    assert payload["user_id"] == "test-user"
    assert next(
        body for _, path, body in calls if path.endswith("experiments/create")
    ) == {"name": "m2-test"}


def test_m2_mlflow_registers_candidate_versions_with_exact_lineage_and_no_promotion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mock only: synthetic package bytes never reach a real registry."""
    dataset = _dataset()
    run_id = "m2-registry-fixture-run"
    packages = _mlflow_packages(dataset, run_id)
    manifest_bytes = b"mocked-validated-manifest"
    event_bytes = b"mocked-validated-events\n"
    profile_bytes = b"mocked-matching-profile"
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    event_sha = hashlib.sha256(event_bytes).hexdigest()
    profile_sha = hashlib.sha256(profile_bytes).hexdigest()
    report: dict[str, Any] = {
        "training_run_id": run_id,
        "dataset_version": dataset.dataset_version,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
        "m2_binding_ready": True,
        "m2_binding_gaps": [],
        "nominal_work_profile_sha256": profile_sha,
        "source_export": {
            "manifest_sha256": manifest_sha,
            "event_history_sha256": event_sha,
        },
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "final_partition_accessed": False,
        "model_packages": [
            {
                "algorithm": package.predictor.estimator.algorithm.value,
                "model_version": package.model_version,
                "artifact_sha256": package.artifact_sha256,
            }
            for package in packages
        ],
    }
    tracker = M2MlflowTracker("http://mlflow.invalid")
    calls: list[tuple[str, str, dict[str, Any] | None]] = []
    created_versions: dict[tuple[str, str], dict[str, Any]] = {}
    created_models: set[str] = set()
    uploads: dict[str, bytes] = {}

    def request(
        method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, Any]:
        payload = (
            json.loads(body)
            if body is not None and content_type == "application/json"
            else None
        )
        calls.append((method, path, payload))
        if method == "GET" and "/registered-models/get?" in path:
            name = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)["name"][0]
            if name not in created_models:
                raise M2MlflowError("MLflow resource does not exist (HTTP 404)")
            return {"registered_model": {"name": name}}
        if method == "POST" and path.endswith("/registered-models/create"):
            assert payload is not None
            created_models.add(payload["name"])
            return {"registered_model": {"name": payload["name"]}}
        if method == "POST" and path.endswith("/model-versions/search"):
            return {"model_versions": []}
        if method == "POST" and path.endswith("/model-versions/create"):
            assert payload is not None
            version = "1"
            created_versions[(payload["name"], version)] = {
                **payload,
                "version": version,
                "status": "READY",
                "current_stage": "None",
                "aliases": [],
            }
            return {"model_version": {"version": version}}
        if method == "GET" and "/model-versions/get?" in path:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
            return {
                "model_version": created_versions[
                    (query["name"][0], query["version"][0])
                ]
            }
        if method == "PUT":
            uploads[path] = body or b""
        return {}

    monkeypatch.setattr(tracker._client, "_request", request)
    registrations = tracker.register_m2_candidates(
        packages=packages,
        report=report,
        experiment_id="m2-test-experiment",
        run_id=run_id,
        registry_name_prefix="m2-candidate-fixture",
        source_manifest_sha256=manifest_sha,
        source_event_sha256=event_sha,
        nominal_work_profile_sha256=profile_sha,
    )

    assert len(registrations) == len(packages) == 2
    assert all(item["promotion"] == "NOT_MADE" for item in registrations)
    assert all(
        item["stage"] == "NONE" and item["alias"] == "NONE" for item in registrations
    )
    version_creates = [
        payload for _, path, payload in calls if path.endswith("/model-versions/create")
    ]
    assert len(version_creates) == 2
    assert sum(path.endswith("/registered-models/create") for _, path, _ in calls) == 2
    assert all(
        "stage" not in payload and "alias" not in payload for payload in version_creates
    )
    assert all(
        "transition-stage" not in path and "aliases" not in path for _, path, _ in calls
    )

    tracker.record_m2_registry_registration(
        experiment_id="m2-test-experiment",
        run_id=run_id,
        registrations=registrations,
    )
    record_bytes = next(
        value
        for key, value in uploads.items()
        if key.endswith("m2-candidate-model-versions.json")
    )
    record = json.loads(record_bytes)
    assert record["registration_mode"] == "OPT_IN_CANDIDATE_ONLY"
    assert record["promotion"] == "NOT_MADE"
    assert record["deployment"] == "NOT_MADE"


def test_m2_mlflow_refuses_candidate_registration_without_validated_m2_gates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = _dataset()
    run_id = "m2-registry-ineligible-run"
    packages = _mlflow_packages(dataset, run_id)
    tracker = M2MlflowTracker("http://mlflow.invalid")
    calls: list[str] = []
    monkeypatch.setattr(
        tracker._client,
        "_request",
        lambda method, path, body=None, *, content_type: calls.append(path) or {},
    )
    report = {"training_run_id": run_id, "m2_binding_ready": False}
    with pytest.raises(M2MlflowError, match="complete Core bindings"):
        tracker.register_m2_candidates(
            packages=packages,
            report=report,
            experiment_id="m2-test-experiment",
            run_id=run_id,
            registry_name_prefix="m2-candidate-fixture",
            source_manifest_sha256="a" * 64,
            source_event_sha256="b" * 64,
            nominal_work_profile_sha256="c" * 64,
        )
    assert calls == []


def test_v1_and_v2_nominal_work_profile_cohort_compatibility(tmp_path: Path) -> None:
    import sys
    from types import SimpleNamespace

    scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))

    from ai_intelligence.predictive.history_v3 import HistoryV3Error
    from train_m2_history_v3 import _read_profile

    def _export(
        config_sha256: str,
        *,
        scenario_family: str = "component-follows-canonical-lot-route-v1",
    ) -> SimpleNamespace:
        return SimpleNamespace(
            manifest={
                "scenario": {
                    "scenario_id": "core-bound-component-history",
                    "scenario_version": "1.0.0",
                    "scenario_family": scenario_family,
                    "simulator_version": "opsem-1",
                    "simulation_time_unit": "us",
                    "config_sha256": config_sha256,
                }
            }
        )

    cfg_a = "sha256:" + ("a" * 64)
    cfg_b = "sha256:" + ("b" * 64)
    v1_path = tmp_path / "profile.v1.json"
    v1_path.write_text(
        json.dumps(
            {
                "schema_version": "m2-nominal-work-profile.v1",
                "profile_id": "p1",
                "scenario_id": "core-bound-component-history",
                "scenario_version": "1.0.0",
                "scenario_config_sha256": cfg_a,
                "time_unit": "us",
                "source": "unit-test",
                "routes": [{"id": "R1", "revision": "r1", "nominal_remaining_work": 4}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(
        HistoryV3Error, match="M2_CROSS_EXPORT_SCENARIO_CONFIG_MISMATCH"
    ):
        _read_profile(v1_path, (_export(cfg_a), _export(cfg_b)))

    v2_path = tmp_path / "profile.v2.json"
    v2_path.write_text(
        json.dumps(
            {
                "schema_version": "m2-nominal-work-profile.v2",
                "profile_id": "p2",
                "scenario_id": "core-bound-component-history",
                "scenario_version": "1.0.0",
                "scenario_family": "component-follows-canonical-lot-route-v1",
                "simulator_version": "opsem-1",
                "time_unit": "us",
                "allowed_scenario_config_sha256s": [cfg_a, cfg_b],
                "source": "unit-test",
                "routes": [
                    {"id": "R1", "revision": "r1", "nominal_remaining_work": 4},
                    {"id": "R2", "revision": "r1", "nominal_remaining_work": 4},
                ],
            }
        ),
        encoding="utf-8",
    )
    values, profile = _read_profile(v2_path, (_export(cfg_a), _export(cfg_b)))
    assert profile["profile_id"] == "p2"
    assert values == {("R1", "r1"): 4.0, ("R2", "r1"): 4.0}

    with pytest.raises(
        HistoryV3Error, match="M2_NOMINAL_WORK_PROFILE_SCENARIO_MISMATCH"
    ):
        _read_profile(v2_path, (_export(cfg_a), _export("sha256:" + ("c" * 64))))

    with pytest.raises(HistoryV3Error, match="M2_CROSS_EXPORT_SCENARIO_MISMATCH"):
        _read_profile(
            v2_path,
            (_export(cfg_a), _export(cfg_b, scenario_family="different-family")),
        )


def _tardiness_cohort_export(cohort_idx: int) -> Any:
    from types import MappingProxyType

    from ai_intelligence.predictive.history_v3 import HistoryV3Export

    run_id = f"sim-run-{cohort_idx:02d}"
    route_id = f"SIM-HISTORY-COHORT-{cohort_idx:02d}-ROUTE"
    route_rev = f"route-cohort-{cohort_idx:02d}-r1"
    family_id = f"C{cohort_idx:02d}-FAMILY"
    digest = hashlib.sha256(f"snap-{cohort_idx}".encode()).hexdigest()
    config_sha = hashlib.sha256(f"cfg-{cohort_idx}".encode()).hexdigest()
    records: list[dict[str, Any]] = []
    event_index = 0
    for lot_num in range(1, 4):
        lot_id = f"C{cohort_idx:02d}-LOT-{lot_num}"
        due_at = 6 if lot_num == 1 else 40
        start_tick = (lot_num - 1) * 8
        comp_tick = start_tick + 8
        base_refs = {
            "binding_status": "BOUND",
            "product_family": {"id": family_id, "revision": "family-r1"},
            "route": {"id": route_id, "revision": route_rev},
            "lot": {"id": lot_id, "revision": "lot-r1"},
            "serialized_component": {"id": f"{lot_id}-COMP", "revision": "comp-r1"},
        }
        for kind, tick, attrs, op in (
            (
                "LOT_RELEASED",
                0,
                {"due_at": due_at, "due_at_source": "SIMULATOR_SCENARIO_CONFIG"},
                None,
            ),
            (
                "DISPATCH_STARTED",
                start_tick,
                {"route_step": "OP-10"},
                {"id": "OP-10", "revision": "visit-r1"},
            ),
            (
                "PROCESS_COMPLETED",
                start_tick + 4,
                {"route_step": "OP-10"},
                {"id": "OP-10", "revision": "visit-r1"},
            ),
            (
                "DISPATCH_STARTED",
                start_tick + 4,
                {"route_step": "OP-20"},
                {"id": "OP-20", "revision": "visit-r1"},
            ),
            (
                "PROCESS_COMPLETED",
                comp_tick,
                {"route_step": "OP-20"},
                {"id": "OP-20", "revision": "visit-r1"},
            ),
            ("LOT_COMPLETED", comp_tick, {}, None),
        ):
            refs = dict(base_refs)
            if op is not None:
                refs["operation"] = op
            records.append(
                {
                    "simulation_run_id": run_id,
                    "seed": 100 + cohort_idx,
                    "event_index": event_index,
                    "simulation_time": {"tick": tick},
                    "simulation_time_unit": "us",
                    "scenario_id": "core-bound-m2-tardiness-cohort",
                    "scenario_version": "1.0.0",
                    "scenario_revision_sha256": f"sha256:{config_sha}",
                    "core_snapshot_digest": digest,
                    "canonical_references": refs,
                    "event": {"kind": kind, "attributes": attrs},
                }
            )
            event_index += 1
    manifest = {
        "provenance_class": "SYNTHETIC",
        "oracle_data_included": False,
        "core_binding_status": "BOUND",
        "scenario": {
            "scenario_id": "core-bound-m2-tardiness-cohort",
            "scenario_version": "1.0.0",
            "scenario_family": "m2-tardiness-cohort-v1",
            "simulator_version": "opsem-1",
            "simulation_time_unit": "us",
            "config_sha256": f"sha256:{config_sha}",
        },
        "runs": [
            {
                "simulation_run_id": run_id,
                "core_snapshot_digests": [digest],
            }
        ],
    }
    manifest_sha = hashlib.sha256(
        json.dumps(manifest, sort_keys=True).encode("utf-8")
    ).hexdigest()
    event_sha = hashlib.sha256(
        json.dumps(records, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return HistoryV3Export(
        manifest=MappingProxyType(manifest),
        records=tuple(records),
        manifest_sha256=manifest_sha,
        event_history_sha256=event_sha,
    )


def test_history_v3_extracts_multivisit_tardiness_labels_and_trains_b2() -> None:
    from ai_intelligence.predictive.history_v3 import (
        build_m2_dataset_from_history_v3_exports,
        m2_lineage_groups_for_history_v3_exports,
        m2_split_manifest_id_for_exports,
    )

    exports = tuple(_tardiness_cohort_export(i) for i in range(1, 9))
    nom = {
        (f"SIM-HISTORY-COHORT-{i:02d}-ROUTE", f"route-cohort-{i:02d}-r1"): 8.0
        for i in range(1, 9)
    }
    groups = sorted(set(m2_lineage_groups_for_history_v3_exports(exports).values()))
    n = len(groups)
    split_assign: dict[str, M2Partition] = {}
    for i, group in enumerate(groups):
        if i < int(n * 0.5):
            split_assign[group] = M2Partition.TRAIN
        elif i < int(n * 0.625):
            split_assign[group] = M2Partition.VALIDATION
        elif i < int(n * 0.75):
            split_assign[group] = M2Partition.CAL
        else:
            split_assign[group] = M2Partition.TEST

    dataset = build_m2_dataset_from_history_v3_exports(
        exports,
        nominal_remaining_work_by_route=nom,
        nominal_work_profile_sha256=hashlib.sha256(b"test-profile").hexdigest(),
        feature_set_version="m2-history-v3-features-v2",
        label_definition_version="remaining-cycle-time-v1",
        split_id=m2_split_manifest_id_for_exports(exports),
        split_assignments=split_assign,
    )
    for part in (
        M2Partition.TRAIN,
        M2Partition.VALIDATION,
        M2Partition.CAL,
        M2Partition.TEST,
    ):
        for row in dataset.rows(part):
            assert row.due_date is not None
            assert row.due_date_known_at == 0
            assert row.due_date_known_at <= row.feature_cutoff_time

    b0 = fit_nominal_remaining_work(dataset)
    b1 = fit_historical_route_family_mean(dataset)
    b2 = fit_ridge_regression(dataset, dataset.feature_names(), l2_penalty=1.0)
    for est in (b0, b1, b2):
        cal = M2IntervalCalibrator.fit(
            est,
            dataset,
            coverage_level=0.8,
            version=f"{est.algorithm.value.lower()}-cal-v1",
        )
        ev = evaluate_m2(M2Predictor(est, cal), dataset)
        assert ev.tardiness_sample_count > 0
        assert ev.tardy_count > 0
        assert ev.tardiness_pr_auc is not None
        assert ev.tardiness_brier_score is not None
        assert ev.tardiness_calibration_error is not None


def test_history_v3_rejects_invalid_release_due_at() -> None:
    from ai_intelligence.predictive.history_v3 import (
        HistoryV3Error,
        HistoryV3Export,
        build_m2_dataset_from_history_v3_exports,
        m2_lineage_groups_for_history_v3_exports,
        m2_split_manifest_id_for_exports,
    )

    exports = [_tardiness_cohort_export(i) for i in range(1, 5)]
    bad_records = []
    for rec in exports[0].records:
        rec_copy = dict(rec)
        if rec_copy.get("event", {}).get("kind") == "LOT_RELEASED":
            event_copy = dict(rec_copy["event"])
            attrs = dict(event_copy["attributes"])
            attrs["due_at"] = -5
            event_copy["attributes"] = attrs
            rec_copy["event"] = event_copy
        bad_records.append(rec_copy)
    exports[0] = HistoryV3Export(
        manifest=exports[0].manifest,
        records=tuple(bad_records),
        manifest_sha256=exports[0].manifest_sha256,
        event_history_sha256=exports[0].event_history_sha256,
    )
    nom = {
        (f"SIM-HISTORY-COHORT-{i:02d}-ROUTE", f"route-cohort-{i:02d}-r1"): 8.0
        for i in range(1, 5)
    }
    groups = sorted(
        set(m2_lineage_groups_for_history_v3_exports(tuple(exports)).values())
    )
    split_assign = {g: M2Partition.TRAIN for g in groups}
    with pytest.raises(HistoryV3Error, match="M2_RELEASE_DUE_AT_INVALID"):
        build_m2_dataset_from_history_v3_exports(
            tuple(exports),
            nominal_remaining_work_by_route=nom,
            nominal_work_profile_sha256=hashlib.sha256(b"test-profile").hexdigest(),
            feature_set_version="m2-history-v3-features-v2",
            label_definition_version="remaining-cycle-time-v1",
            split_id=m2_split_manifest_id_for_exports(tuple(exports)),
            split_assignments=split_assign,
        )
