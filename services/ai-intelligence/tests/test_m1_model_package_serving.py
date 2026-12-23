from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from ai_intelligence.predictive import (
    FeatureOrigin,
    FeatureValue,
    M1Dataset,
    M1Example,
    M1Outcome,
    M1PredictionAdapter,
    M1PredictionInput,
    M1Target,
    M1TargetKind,
    ModelPackageError,
    Partition,
    SplitManifest,
    build_m1_model_package,
    calibrate_on_validation,
    fit_logistic_baseline,
    load_m1_model_package,
)
from jsonschema import Draft202012Validator, FormatChecker

_BASE_TIME = datetime(2026, 12, 1, 12, tzinfo=UTC)
_TARGET = M1Target(
    M1TargetKind.FAILURE_WITHIN_HORIZON,
    "m1-failure-short-v1",
    "m1-labels-v1",
)


def _dataset() -> M1Dataset:
    assignments: dict[str, Partition] = {}
    examples: list[M1Example] = []
    rows = (
        ("train-0", Partition.TRAIN, 0.1, False),
        ("train-1", Partition.TRAIN, 0.9, True),
        ("train-2", Partition.TRAIN, 0.2, False),
        ("train-3", Partition.TRAIN, 0.8, True),
        ("cal-0", Partition.VALIDATION, 0.2, False),
        ("cal-1", Partition.VALIDATION, 0.8, True),
        ("test-0", Partition.TEST, 0.1, False),
        ("test-1", Partition.TEST, 0.9, True),
    )
    for index, (sample_id, partition, value, label) in enumerate(rows):
        instant = _BASE_TIME + timedelta(minutes=index)
        group_id = f"group-{sample_id}"
        assignments[group_id] = partition
        examples.append(
            M1Example(
                sample_id=sample_id,
                machine_id=f"machine-{sample_id}",
                split_group_id=group_id,
                prediction_time=instant,
                feature_cutoff_time=instant,
                features={
                    "vibration_rms": FeatureValue(
                        value,
                        instant - timedelta(seconds=1),
                        FeatureOrigin.OBSERVED,
                    )
                },
                outcomes={
                    _TARGET.key: M1Outcome(
                        label,
                        instant + timedelta(minutes=1) if label else None,
                    )
                },
                operational_exposure=1.0,
                exposure_unit="test-hour",
            )
        )
    return M1Dataset(
        dataset_version="test-m1-package-v1",
        feature_set_version="m1-feature-v1",
        label_definition_version="m1-labels-v1",
        targets=(_TARGET,),
        split_manifest=SplitManifest.build("test-split-v1", "1", assignments),
        examples=tuple(examples),
    )


def _package():
    dataset = _dataset()
    fitted = fit_logistic_baseline(dataset, _TARGET, ("vibration_rms",))
    calibrated = calibrate_on_validation(fitted, dataset, "m1-calibration-v1")
    return build_m1_model_package(
        calibrated,
        dataset,
        model_version="m1-test-v1",
        training_run_id="mlflow-run-test-1",
        calibration_version="m1-calibration-v1",
        prediction_schema_version="ai.prediction.v1",
        code_revision="a" * 40,
        model_artifact_ref="mlflow-artifacts:/2/run-test-1/m1-model-artifact.bin",
    )


def test_verified_package_loads_lineage_bound_calibrated_predictor() -> None:
    package = _package()

    loaded = load_m1_model_package(
        package.manifest,
        package.model_artifact,
        expected_package_sha256=package.package_sha256,
    )

    assert loaded.model_version == "m1-test-v1"
    assert loaded.package_sha256 == package.package_sha256
    assert loaded.model_artifact_sha256 == package.model_artifact_sha256
    assert loaded.feature_set_version == "m1-feature-v1"
    assert loaded.calibration_version == "m1-calibration-v1"
    assert loaded.prediction_schema_version == "ai.prediction.v1"
    assert 0 <= loaded.predictor.predict({"vibration_rms": 0.65})[0].probability <= 1


def test_package_loader_rejects_manifest_and_artifact_digest_mismatch() -> None:
    package = _package()

    with pytest.raises(ModelPackageError, match="manifest digest mismatch"):
        load_m1_model_package(
            package.manifest,
            package.model_artifact,
            expected_package_sha256="0" * 64,
        )

    changed_artifact = package.model_artifact + b" "
    with pytest.raises(ModelPackageError, match="artifact digest mismatch"):
        load_m1_model_package(
            package.manifest,
            changed_artifact,
            expected_package_sha256=package.package_sha256,
        )


def test_package_loader_rejects_lineage_tampering_even_with_recomputed_digests() -> (
    None
):
    package = _package()
    artifact = json.loads(package.model_artifact)
    artifact["estimators"][0]["split_manifest_sha256"] = "b" * 64
    artifact_bytes = json.dumps(
        artifact, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    manifest = {
        **dict(package.manifest),
        "targets": [dict(item) for item in package.manifest["targets"]],
    }
    manifest["model_artifact_sha256"] = hashlib.sha256(artifact_bytes).hexdigest()
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()

    with pytest.raises(ModelPackageError, match="estimator lineage does not match"):
        load_m1_model_package(
            manifest,
            artifact_bytes,
            expected_package_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        )


def test_m1_adapter_emits_the_common_prediction_shape_from_verified_package() -> None:
    package = _package()
    loaded = load_m1_model_package(
        package.manifest,
        package.model_artifact,
        expected_package_sha256=package.package_sha256,
    )
    adapter = M1PredictionAdapter(loaded)

    payload = adapter.predict(
        M1PredictionInput(
            target_key=_TARGET.key,
            features={"vibration_rms": 0.65},
            entity_type="Machine",
            entity_id="machine-runtime-1",
            entity_revision="machine-rev-12",
            world_id="SYNTHETIC-DEV",
            input_revision="twin-rev-44",
            prediction_time={
                "clock": "SIMULATION",
                "value": 1200,
                "unit": "simulation-tick",
                "simulation_run_id": "sim-run-dev-1",
            },
            simulation_run_id="sim-run-dev-1",
            inference_policy_version="m1-inference-v1",
            base_twin_revision="twin-rev-44",
        )
    )

    schema_path = (
        Path(__file__).resolve().parents[3]
        / "services/ai-intelligence/contracts/v1/prediction.v1.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)
    assert payload["event_type"] == "PredictionGenerated"
    assert payload["prediction_type"] == "M1"
    assert payload["input_context"]["world_id"] == "SYNTHETIC-DEV"
    assert payload["model_identity"]["model_package_sha256"] == package.package_sha256
    assert payload["value"]["value"] == payload["uncertainty"]["probability"]


def test_m1_adapter_fails_closed_for_wrong_target_or_simulation_binding() -> None:
    package = _package()
    adapter = M1PredictionAdapter(
        load_m1_model_package(
            package.manifest,
            package.model_artifact,
            expected_package_sha256=package.package_sha256,
        )
    )
    inputs = M1PredictionInput(
        target_key="unknown-target@unknown-horizon",
        features={"vibration_rms": 0.65},
        entity_type="Machine",
        entity_id="machine-runtime-1",
        entity_revision="machine-rev-12",
        world_id="SYNTHETIC-DEV",
        input_revision="twin-rev-44",
        prediction_time={
            "clock": "SIMULATION",
            "value": 1200,
            "unit": "simulation-tick",
            "simulation_run_id": "other-run",
        },
        simulation_run_id="sim-run-dev-1",
        inference_policy_version="m1-inference-v1",
    )
    with pytest.raises(ValueError, match="M1 target key"):
        adapter.predict(inputs)

    with pytest.raises(ValueError, match="simulation run"):
        adapter.predict(
            M1PredictionInput(
                target_key=_TARGET.key,
                features={"vibration_rms": 0.65},
                entity_type="Machine",
                entity_id="machine-runtime-1",
                entity_revision="machine-rev-12",
                world_id="SYNTHETIC-DEV",
                input_revision="twin-rev-44",
                prediction_time={
                    "clock": "SIMULATION",
                    "value": 1200,
                    "unit": "simulation-tick",
                    "simulation_run_id": "other-run",
                },
                simulation_run_id="sim-run-dev-1",
                inference_policy_version="m1-inference-v1",
            )
        )
