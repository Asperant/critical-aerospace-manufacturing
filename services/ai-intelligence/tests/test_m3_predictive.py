"""WP-ML-004 M3 contract, leakage, and baseline tests (fixture-only)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from ai_intelligence.predictive.m3 import (
    M3Algorithm,
    M3Calibrator,
    M3Context,
    M3DataError,
    M3Dataset,
    M3Example,
    M3Feature,
    M3FeatureOrigin,
    M3FinalPartitionDenied,
    M3Input,
    M3Label,
    M3LabelSource,
    M3ModelPackage,
    M3Partition,
    M3Predictor,
    M3PrevalenceProfile,
    M3SplitManifest,
    M3TrainingError,
    compare_m3_baselines,
    evaluate_m3,
    fit_gradient_boosted_trees,
    fit_logistic_regression,
    fit_machine_recipe_prior,
    fit_route_prior,
)
from ai_intelligence.predictive.m3_dataset_artifact import (
    M3DatasetArtifactError,
    load_m3_dataset_artifact,
    serialize_m3_dataset,
    write_m3_dataset_file,
)
from ai_intelligence.predictive.m3_mlflow import M3MlflowError, M3MlflowTracker
from ai_intelligence.predictive.m3_model_package import (
    M3ModelPackageError,
    load_m3_model_package,
)
from ai_intelligence.predictive.m3_training import run_m3_training
from ai_intelligence.predictive.serving import M3PredictionAdapter

FEATURE_NAMES = ("process_deviation", "telemetry_rms", "prior_inspection_count")


def _example(index: int, label: bool | None) -> M3Example:
    prediction_time = 10 if index < 8 else 20 if index < 12 else 50
    feature_time = prediction_time - 1
    input_data = M3Input(
        sample_id=f"sample-{index:02d}",
        component_id=f"COMP-{index:02d}",
        component_revision=f"component-rev-{index:02d}",
        simulation_run_id=f"run-{index // 4:02d}",
        world_id="fixture-world",
        input_revision=f"context-rev-{index:02d}",
        prediction_time=prediction_time,
        feature_cutoff_time=feature_time,
        simulation_time_unit="simulation-second",
        context=M3Context(
            route_family="route-a" if index % 3 else "route-b",
            process_family="finish-cnc" if index % 2 else "rough-cnc",
            machine_id="machine-a" if index % 2 else "machine-b",
            recipe_version="recipe-1" if index % 3 else "recipe-2",
            load_regime="high" if index % 2 else "low",
            observed_at=feature_time,
        ),
        features={
            "process_deviation": M3Feature(
                2.0 if label else -0.5 + (index % 2) * 0.1,
                feature_time,
                M3FeatureOrigin.OBSERVED_OPERATIONAL,
                f"process:{index}",
            ),
            "telemetry_rms": M3Feature(
                1.7 if label else 0.4 + (index % 3) * 0.05,
                feature_time,
                M3FeatureOrigin.DERIVED_OBSERVED,
                f"telemetry-window:{index}",
                derivation_lineage=(f"sample:{index}", "rms:v1"),
            ),
            "prior_inspection_count": M3Feature(
                float(index % 3),
                feature_time,
                M3FeatureOrigin.HISTORICAL_INSPECTION,
                f"historical-inspection:{index}",
            ),
        },
    )
    if label is None:
        label_data = M3Label(None, M3LabelSource.CENSORED, None, None)
    else:
        label_data = M3Label(
            label,
            M3LabelSource.SIMULATOR_ORACLE,
            15 if index < 8 else 40 if index < 12 else 60,
            f"offline-oracle-label:{index}",
            "surface-defect" if label else None,
        )
    return M3Example(input_data, label_data)


def _dataset(
    *,
    changed_test_labels: bool = False,
    validation_profile: M3PrevalenceProfile = M3PrevalenceProfile.FIXTURE_ONLY,
) -> M3Dataset:
    labels: list[bool | None] = [
        False,
        False,
        True,
        False,
        True,
        False,
        False,
        True,
        False,
        True,
        False,
        True,
        False,
        False,
        True,
        True,
        None,
    ]
    if changed_test_labels:
        labels[12:16] = [True, True, True, False]
    assignments = {
        f"COMP-{index:02d}": (
            M3Partition.TRAIN
            if index < 8
            else M3Partition.VALIDATION
            if index < 12
            else M3Partition.TEST
        )
        for index in range(17)
    }
    assignments["COMP-FINAL"] = M3Partition.FINAL
    profiles = {
        M3Partition.TRAIN: M3PrevalenceProfile.FIXTURE_ONLY,
        M3Partition.VALIDATION: validation_profile,
        M3Partition.TEST: M3PrevalenceProfile.FIXTURE_ONLY,
        M3Partition.FINAL: M3PrevalenceProfile.UNKNOWN,
    }
    manifest = M3SplitManifest.build(
        "m3-split-fixture",
        "m3-split-v1",
        assignments,
        profiles,
    )
    return M3Dataset(
        dataset_version="m3-fixture-dataset-v1",
        feature_set_version="m3-features-v1",
        label_definition_version="defect-present-at-next-inspection-v1",
        defect_taxonomy_version="fixture-defect-taxonomy-v1",
        split_manifest=manifest,
        examples=tuple(_example(index, label) for index, label in enumerate(labels)),
    )


def _b2(dataset: M3Dataset):
    estimator = fit_logistic_regression(dataset, FEATURE_NAMES)
    calibrator = M3Calibrator.fit(estimator, dataset, version="m3-cal-v1")
    return M3Predictor(estimator, calibrator)


def test_upcoming_vision_oracle_scenario_and_future_features_are_rejected() -> None:
    for origin in (
        M3FeatureOrigin.UPCOMING_INSPECTION_RESULT,
        M3FeatureOrigin.UPCOMING_DEFECT_DETECTED,
        M3FeatureOrigin.UPCOMING_VISION_CLASSIFICATION,
        M3FeatureOrigin.UPCOMING_VISION_SEGMENTATION,
        M3FeatureOrigin.UPCOMING_IMAGE_EMBEDDING,
        M3FeatureOrigin.FUTURE_VISION_RESULT,
        M3FeatureOrigin.ORACLE_ONLY,
        M3FeatureOrigin.SCENARIO_ID,
    ):
        with pytest.raises(M3DataError, match="cannot be M3 features"):
            M3Feature(1.0, 10, origin, "forbidden:source")


def test_m3_dataset_artifact_round_trip_preserves_dataset_and_split_lineage() -> None:
    dataset = _dataset()
    payload = serialize_m3_dataset(dataset)
    restored, digest = load_m3_dataset_artifact(payload)

    assert (
        digest
        == hashlib.sha256(
            json.dumps(
                json.loads(payload)["dataset"],
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        ).hexdigest()
    )
    assert restored.dataset_version == dataset.dataset_version
    assert restored.defect_taxonomy_version == dataset.defect_taxonomy_version
    assert (
        restored.split_manifest.manifest_sha256
        == dataset.split_manifest.manifest_sha256
    )
    assert restored.examples == dataset.examples


def test_m3_dataset_artifact_rejects_digest_and_schema_mutations() -> None:
    payload = json.loads(serialize_m3_dataset(_dataset()))
    payload["dataset"]["examples"][0]["label"]["source_reference"] = "changed"
    with pytest.raises(M3DatasetArtifactError, match="digest mismatch"):
        load_m3_dataset_artifact(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        )

    payload = json.loads(serialize_m3_dataset(_dataset()))
    payload["dataset"]["unexpected"] = "not allowed"
    with pytest.raises(M3DatasetArtifactError, match="fields do not match"):
        load_m3_dataset_artifact(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        )


def test_m3_dataset_writer_is_immutable_and_training_packages_all_baselines(
    tmp_path: Path,
) -> None:
    dataset = _dataset()
    dataset_path = tmp_path / "dataset.json"
    dataset_sha = write_m3_dataset_file(dataset_path, dataset)
    with pytest.raises(M3DatasetArtifactError, match="overwrite"):
        write_m3_dataset_file(dataset_path, dataset)

    restored, loaded_sha = load_m3_dataset_artifact(dataset_path.read_bytes())
    output_dir = tmp_path / "training-output"
    report = run_m3_training(
        restored,
        output_dir=output_dir,
        source_revision="72d210938adc69c84e147bf0166f454e5eb882a1",
        training_run_id="m3-test-run-001",
        model_version_prefix="m3-test-v1",
        calibration_version="m3-test-cal-v1",
        runtime_environment="pytest-fixture-only",
        inspection_budget_fraction=0.25,
        dataset_sha256=loaded_sha,
    )

    assert loaded_sha == dataset_sha
    assert set(report["baselines"]) == {algorithm.value for algorithm in M3Algorithm}
    assert all(
        result["evaluation_disposition"] == "FIXTURE_OR_NONREPRESENTATIVE_ONLY"
        for result in report["baselines"].values()
    )
    assert report["registry_registration"] == "NOT_ATTEMPTED"
    assert sorted(path.name for path in output_dir.iterdir()) == [
        "b0_global_route_defect_prior.model-package.json",
        "b1_historical_machine_recipe_risk.model-package.json",
        "b2_logistic_regression.model-package.json",
        "b3_gradient_boosted_trees.model-package.json",
        "benchmark.json",
    ]
    for result in report["baselines"].values():
        package_bytes = next(
            path.read_bytes()
            for path in output_dir.glob("*.model-package.json")
            if json.loads(path.read_bytes())["artifact_sha256"]
            == result["package_sha256"]
        )
        loaded = load_m3_model_package(
            package_bytes,
            expected_package_sha256=result["package_sha256"],
            expected_model_version=result["model_version"],
        )
        assert loaded.package_sha256 == result["package_sha256"]


def test_m3_mlflow_records_lineage_packages_and_metrics_with_mocked_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = _dataset()
    dataset_artifact = serialize_m3_dataset(dataset)
    _, dataset_sha = load_m3_dataset_artifact(dataset_artifact)
    output_dir = tmp_path / "m3-run"
    report = run_m3_training(
        dataset,
        output_dir=output_dir,
        source_revision="72d210938adc69c84e147bf0166f454e5eb882a1",
        training_run_id="m3-mlflow-run-001",
        model_version_prefix="m3-mlflow-fixture-v1",
        calibration_version="m3-mlflow-cal-v1",
        runtime_environment="pytest-fixture-only",
        inspection_budget_fraction=0.25,
        dataset_sha256=dataset_sha,
    )
    package_bytes = tuple(
        path.read_bytes() for path in sorted(output_dir.glob("*.model-package.json"))
    )
    tracker = M3MlflowTracker("http://mlflow.test")
    requests: list[tuple[str, str, dict[str, object]]] = []
    artifacts: dict[str, bytes] = {}
    failed_runs: list[str] = []

    monkeypatch.setattr(tracker, "_experiment_id", lambda _: "m3-experiment-1")

    def fake_json(
        method: str, path: str, value: dict[str, object]
    ) -> dict[str, object]:
        requests.append((method, path, value))
        if path == "/api/2.0/mlflow/runs/create":
            return {"run": {"info": {"run_id": "m3-mlflow-run-001"}}}
        return {}

    def fake_request(
        method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, object]:
        if method == "PUT":
            artifacts[path] = body or b""
        if method == "GET":
            return {"run": {"info": {"status": "FINISHED"}}}
        return {}

    monkeypatch.setattr(tracker, "_json", fake_json)
    monkeypatch.setattr(tracker, "_request", fake_request)
    monkeypatch.setattr(tracker, "fail_run", failed_runs.append)

    experiment_id, run_id = tracker.prepare_m3_run(
        dataset,
        experiment_name="m3-fixture-test",
        model_version="m3-fixture-v1",
        code_revision="72d210938adc69c84e147bf0166f454e5eb882a1",
        dataset_sha256=dataset_sha,
    )
    assert (experiment_id, run_id) == ("m3-experiment-1", "m3-mlflow-run-001")
    create_tags = requests[0][2]["tags"]
    assert {item["key"]: item["value"] for item in create_tags}[  # type: ignore[index]
        "cap.split_manifest_sha256"
    ] == dataset.split_manifest.manifest_sha256

    tracker.log_m3_training(
        dataset=dataset,
        report=report,
        dataset_artifact_bytes=dataset_artifact,
        package_artifact_bytes=package_bytes,
        experiment_id=experiment_id,
        run_id=run_id,
        model_version_prefix="m3-mlflow-fixture-v1",
        dataset_sha256=dataset_sha,
    )

    assert not failed_runs
    assert any(path.endswith("/m3-dataset-version.json") for path in artifacts)
    assert any(path.endswith("/m3-split-manifest.json") for path in artifacts)
    assert sum("/m3-model-package-" in path for path in artifacts) == 4
    logged_report = json.loads(
        next(
            body
            for path, body in artifacts.items()
            if path.endswith("m3-training-report.json")
        )
    )
    assert logged_report["mlflow_recording"] == "RECORDED"
    assert logged_report["promotion_decision"] == "NOT_MADE_BY_TRAINING_OR_EVALUATION"
    assert logged_report["registry_registration"] == "NOT_ATTEMPTED"


def test_m3_mlflow_fails_run_on_artifact_write_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = _dataset()
    dataset_artifact = serialize_m3_dataset(dataset)
    _, dataset_sha = load_m3_dataset_artifact(dataset_artifact)
    output_dir = tmp_path / "m3-run-failing"
    report = run_m3_training(
        dataset,
        output_dir=output_dir,
        source_revision="72d210938adc69c84e147bf0166f454e5eb882a1",
        training_run_id="m3-failing-run",
        model_version_prefix="m3-failing-v1",
        calibration_version="m3-failing-cal-v1",
        runtime_environment="pytest-fixture-only",
        inspection_budget_fraction=0.25,
        dataset_sha256=dataset_sha,
    )
    package_bytes = tuple(
        path.read_bytes() for path in sorted(output_dir.glob("*.model-package.json"))
    )
    tracker = M3MlflowTracker("http://mlflow.test")
    failed_runs: list[str] = []
    monkeypatch.setattr(
        tracker,
        "_json",
        lambda method, path, value: {},
    )

    def fail_artifact_write(
        method: str, path: str, body: bytes | None = None, *, content_type: str
    ) -> dict[str, object]:
        if method == "PUT":
            raise M3MlflowError("mock artifact write failed")
        return {"run": {"info": {"status": "FINISHED"}}}

    monkeypatch.setattr(tracker, "_request", fail_artifact_write)
    monkeypatch.setattr(tracker, "fail_run", failed_runs.append)
    with pytest.raises(M3MlflowError, match="mock artifact write failed"):
        tracker.log_m3_training(
            dataset=dataset,
            report=report,
            dataset_artifact_bytes=dataset_artifact,
            package_artifact_bytes=package_bytes,
            experiment_id="m3-experiment-1",
            run_id="m3-failing-run",
            model_version_prefix="m3-failing-v1",
            dataset_sha256=dataset_sha,
        )
    assert failed_runs == ["m3-failing-run"]

    with pytest.raises(M3DataError, match="newer than the feature cutoff"):
        replace(
            _example(0, False).input,
            features={
                **_example(0, False).input.features,
                "late": M3Feature(
                    0.1,
                    20,
                    M3FeatureOrigin.OBSERVED_OPERATIONAL,
                    "telemetry:too-late",
                ),
            },
        )
    with pytest.raises(M3DataError, match="derivation lineage"):
        M3Feature(0.4, 10, M3FeatureOrigin.DERIVED_OBSERVED, "derived:bad")
    with pytest.raises(M3DataError, match="frozen model version"):
        M3Feature(0.7, 10, M3FeatureOrigin.UPSTREAM_M1_OOF, "m1:oof")


def test_label_provenance_is_offline_and_after_prediction_time() -> None:
    example = _example(1, True)
    assert example.label.source is M3LabelSource.SIMULATOR_ORACLE
    assert example.input.prediction_time < example.label.observed_at
    assert not hasattr(example.input, "label")

    with pytest.raises(M3DataError, match="must occur after prediction time"):
        M3Example(
            example.input,
            replace(example.label, observed_at=example.input.prediction_time),
        )
    with pytest.raises(M3DataError, match="positive M3 labels require a defect family"):
        M3Label(True, M3LabelSource.GENERATED_ARTIFACT_TRUTH, 40, "artifact:1")
    assert _example(2, None).label.source is M3LabelSource.CENSORED


def test_component_grouped_split_is_frozen_and_final_is_sealed() -> None:
    dataset = _dataset()
    train = dataset.rows(M3Partition.TRAIN)
    assert len({item.input.component_id for item in train}) == len(train)
    assert (
        dataset.split_manifest.assignments[train[0].input.component_id]
        is M3Partition.TRAIN
    )
    with pytest.raises(M3FinalPartitionDenied, match="sealed"):
        dataset.rows(M3Partition.FINAL)

    incomplete_manifest = M3SplitManifest.build(
        "m3-missing-group",
        "v1",
        {"COMP-00": M3Partition.TRAIN},
        dataset.split_manifest.prevalence_profiles,
    )
    with pytest.raises(M3DataError, match="absent from the frozen SplitManifest"):
        replace(dataset, split_manifest=incomplete_manifest)


def test_b0_through_b3_train_compare_and_calibrate_without_promotion() -> None:
    dataset = _dataset()
    estimators = (
        fit_route_prior(dataset),
        fit_machine_recipe_prior(dataset),
        fit_logistic_regression(dataset, FEATURE_NAMES),
        fit_gradient_boosted_trees(dataset, FEATURE_NAMES, estimators=6),
    )
    assert {item.algorithm for item in estimators} == set(M3Algorithm)
    for estimator in estimators:
        calibrator = M3Calibrator.fit(estimator, dataset, version="m3-cal-v1")
        metrics = evaluate_m3(
            M3Predictor(estimator, calibrator),
            dataset,
            inspection_budget_fraction=0.5,
        )
        assert metrics.sample_count == 4
        assert metrics.positive_count == 2
        assert metrics.censored_count == 1
        assert metrics.pr_auc is not None
        assert metrics.brier_score is not None
        assert 0 <= metrics.precision_at_budget <= 1
        assert 0 <= metrics.recall_at_budget <= 1
        assert metrics.benchmark_eligible is False
        assert metrics.prevalence_profile is M3PrevalenceProfile.FIXTURE_ONLY
        assert "machine:machine-a" in metrics.slices
        assert "defect_family:surface-defect" in metrics.slices
        assert "load_regime:low" in metrics.slices

    comparison = compare_m3_baselines(
        dataset,
        feature_names=FEATURE_NAMES,
        calibration_version="comparison-v1",
        inspection_budget_fraction=0.5,
    )
    assert set(comparison) == set(M3Algorithm)
    assert all(not result.benchmark_eligible for result in comparison.values())


def test_balanced_validation_prevalence_cannot_calibrate() -> None:
    dataset = _dataset(validation_profile=M3PrevalenceProfile.BALANCED)
    estimator = fit_route_prior(dataset)

    with pytest.raises(
        M3TrainingError, match="representative or fixture validation prevalence"
    ):
        M3Calibrator.fit(estimator, dataset, version="m3-cal-v1")


def test_machine_recipe_prior_excludes_labels_at_or_after_prediction_time() -> None:
    dataset = _dataset()
    estimator = fit_machine_recipe_prior(dataset)
    source = dataset.rows(M3Partition.VALIDATION)[0].input
    early = replace(
        source,
        prediction_time=15,
        feature_cutoff_time=14,
        context=replace(source.context, observed_at=14),
        features={
            name: replace(feature, observed_at=14)
            for name, feature in source.features.items()
        },
    )
    later = replace(
        early,
        prediction_time=16,
        feature_cutoff_time=15,
        context=replace(early.context, observed_at=15),
        features={
            name: replace(feature, observed_at=15)
            for name, feature in early.features.items()
        },
    )

    with pytest.raises(M3DataError, match="later than the training label cutoff"):
        estimator.raw_score(early)
    assert estimator.raw_score(later) != 0.5


def test_predictor_requires_test_time_after_calibration_label_cutoff() -> None:
    dataset = _dataset()
    predictor = _b2(dataset)
    source = dataset.rows(M3Partition.TEST)[0].input
    before_calibration_cutoff = replace(
        source,
        prediction_time=40,
        feature_cutoff_time=39,
        context=replace(source.context, observed_at=39),
        features={
            name: replace(feature, observed_at=39)
            for name, feature in source.features.items()
        },
    )

    with pytest.raises(M3DataError, match="calibration label cutoff"):
        predictor.raw_score(before_calibration_cutoff)


def test_test_labels_do_not_change_training_or_validation_artifacts() -> None:
    original = _dataset()
    modified_test = _dataset(changed_test_labels=True)
    original_predictor = _b2(original)
    modified_predictor = _b2(modified_test)

    assert (
        original_predictor.estimator.coefficients
        == modified_predictor.estimator.coefficients
    )
    assert original_predictor.calibrator.bins == modified_predictor.calibrator.bins
    fitters = (
        fit_route_prior,
        fit_machine_recipe_prior,
        lambda dataset: fit_gradient_boosted_trees(
            dataset, FEATURE_NAMES, estimators=6
        ),
    )
    for fit in fitters:
        assert fit(original) == fit(modified_test)
    original_b3 = fit_gradient_boosted_trees(original, FEATURE_NAMES, estimators=6)
    changed_b3 = fit_gradient_boosted_trees(modified_test, FEATURE_NAMES, estimators=6)
    original_b3_calibrator = M3Calibrator.fit(
        original_b3, original, version="b3-cal-v1"
    )
    changed_b3_calibrator = M3Calibrator.fit(
        changed_b3, modified_test, version="b3-cal-v1"
    )
    assert original_b3_calibrator.bins == changed_b3_calibrator.bins
    original_metrics = evaluate_m3(
        original_predictor,
        original,
        inspection_budget_fraction=0.5,
    )
    changed_metrics = evaluate_m3(
        modified_predictor,
        modified_test,
        inspection_budget_fraction=0.5,
    )
    assert original_metrics.prevalence != changed_metrics.prevalence


def test_prediction_is_risk_only_and_binds_component_revision_and_world() -> None:
    dataset = _dataset()
    predictor = _b2(dataset)
    item = dataset.rows(M3Partition.TEST)[0].input
    prediction = predictor.predict(
        item,
        model_version="m3-model-v1",
        model_package_sha256="a" * 64,
    )

    assert prediction.target == "defect_present_at_next_inspection"
    assert prediction.component_revision == item.component_revision
    assert prediction.world_id == item.world_id
    assert prediction.input_revision == item.input_revision
    assert 0 <= prediction.risk_probability <= 1
    assert prediction.authority == "INFORMATIONAL_ONLY"
    assert not hasattr(prediction, "defect_detected")
    assert not hasattr(prediction, "material_hold")


def test_model_package_hash_is_deterministic_and_binds_dataset_and_evaluation() -> None:
    dataset = _dataset()
    predictor = _b2(dataset)
    evaluation = evaluate_m3(
        predictor,
        dataset,
        inspection_budget_fraction=0.5,
    )
    args = {
        "model_version": "m3-model-v1",
        "training_run_id": "fixture-training-run",
        "source_revision": "c" * 40,
        "runtime_environment": "CPython 3.11 deterministic M3 baseline",
        "predictor": predictor,
        "evaluation": evaluation,
        "dataset": dataset,
    }
    package = M3ModelPackage.build(**args)
    repeated = M3ModelPackage.build(**args)
    envelope = json.loads(package.to_json())
    artifact_bytes = json.dumps(
        envelope["artifact"], sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()

    assert package.to_json() == repeated.to_json()
    assert hashlib.sha256(artifact_bytes).hexdigest() == package.artifact_sha256
    assert envelope["artifact_sha256"] == package.artifact_sha256
    assert envelope["artifact"]["target"] == "defect_present_at_next_inspection"
    assert envelope["artifact"]["estimator"]["training_cutoff_time"] == 15
    assert "prior_history" not in envelope["artifact"]["estimator"]
    assert envelope["artifact"]["calibration"]["validation_cutoff_time"] == 40
    assert (
        envelope["artifact"]["promotion_decision"]
        == "NOT_MADE_BY_TRAINING_OR_EVALUATION"
    )
    assert (
        envelope["artifact"]["evaluation_disposition"]
        == "FIXTURE_OR_NONREPRESENTATIVE_ONLY"
    )
    assert envelope["artifact"]["evaluation"]["algorithm"] == "B2_LOGISTIC_REGRESSION"
    assert len(envelope["artifact"]["evaluation"]["estimator_sha256"]) == 64
    assert len(envelope["artifact"]["evaluation"]["calibrator_sha256"]) == 64

    with pytest.raises(M3TrainingError, match="evaluation estimator mismatch"):
        M3ModelPackage.build(
            **{**args, "evaluation": replace(evaluation, estimator_sha256="0" * 64)}
        )


def test_m3_package_load_and_prediction_event_are_digest_and_version_bound() -> None:
    import jsonschema

    dataset = _dataset()
    predictor = _b2(dataset)
    package = M3ModelPackage.build(
        model_version="m3-serving-fixture-v1",
        training_run_id="m3-serving-fixture-run",
        source_revision="d" * 40,
        runtime_environment="fixture-only deterministic M3 baseline",
        predictor=predictor,
        evaluation=evaluate_m3(
            predictor,
            dataset,
            inspection_budget_fraction=0.5,
        ),
        dataset=dataset,
    )
    loaded = load_m3_model_package(
        package.to_json().encode(),
        expected_package_sha256=package.artifact_sha256,
        expected_model_version=package.model_version,
    )
    payload = M3PredictionAdapter(loaded).predict(
        dataset.rows(M3Partition.TEST)[0].input
    )
    schema_path = Path(__file__).parents[1] / "contracts/v1/prediction.v1.schema.json"
    jsonschema.validate(payload, json.loads(schema_path.read_text()))
    assert payload["prediction_type"] == "M3"
    assert payload["target"] == "pre-inspection-quality-risk"
    assert payload["model_identity"]["model_package_sha256"] == package.artifact_sha256

    tampered_version = package.to_json().replace(
        package.model_version, "m3-altered-version"
    )
    with pytest.raises(M3ModelPackageError, match="model version differs"):
        load_m3_model_package(
            tampered_version.encode(),
            expected_package_sha256=package.artifact_sha256,
            expected_model_version=package.model_version,
        )
    tampered_artifact = package.to_json().replace(
        "m3-serving-fixture-run", "m3-altered-run"
    )
    with pytest.raises(M3ModelPackageError, match="digest mismatch"):
        load_m3_model_package(
            tampered_artifact.encode(),
            expected_package_sha256=package.artifact_sha256,
            expected_model_version=package.model_version,
        )
