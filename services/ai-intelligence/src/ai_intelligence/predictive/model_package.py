"""Immutable M1 model artifact and lineage manifest construction."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .dataset import M1DataError, M1Dataset
from .m1 import (
    CalibrationBin,
    IsotonicCalibrator,
    M1Algorithm,
    M1Estimator,
    M1RiskPredictor,
    M1Target,
    M1TargetKind,
    ThresholdOperator,
    ThresholdRule,
)
from .partition_protocol import calibration_binding

_SHA256 = re.compile(r"[0-9a-f]{64}")
_GIT_SHA = re.compile(r"[0-9a-f]{40}")


class ModelPackageError(ValueError):
    """The model artifact cannot be bound to complete M1 lineage."""


@dataclass(frozen=True, slots=True)
class M1ModelPackage:
    """A content-addressed component manifest; it does not promote or deploy a model."""

    manifest: Mapping[str, Any]
    model_artifact: bytes
    model_artifact_sha256: str
    package_sha256: str


@dataclass(frozen=True, slots=True)
class LoadedM1ModelPackage:
    """Verified, inference-ready model artifact with its immutable identity."""

    model_version: str
    package_sha256: str
    model_artifact_sha256: str
    feature_set_version: str
    calibration_version: str
    prediction_schema_version: str
    predictor: M1RiskPredictor


def load_m1_model_package(
    manifest: Mapping[str, Any],
    model_artifact: bytes,
    *,
    expected_package_sha256: str,
) -> LoadedM1ModelPackage:
    """Verify and load the exact calibrated M1 artifact from its ModelPackage.

    The resolver for an artifact reference remains application-owned. This
    boundary accepts bytes only after retrieval and checks both content digests,
    schema versions, and estimator lineage before allowing inference.
    """
    try:
        normalized_manifest = _json_mapping(manifest, "manifest")
        manifest_bytes = json.dumps(
            normalized_manifest,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        actual_package_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
        _require_digest(expected_package_sha256, "expected_package_sha256")
        if actual_package_sha256 != expected_package_sha256:
            raise ModelPackageError("ModelPackage manifest digest mismatch")
        if normalized_manifest.get("schema") != "m1-model-package-manifest/v2":
            raise ModelPackageError("unsupported M1 ModelPackage manifest schema")
        if normalized_manifest.get("prediction_type") != "M1":
            raise ModelPackageError("ModelPackage prediction_type must be M1")
        if normalized_manifest.get("prediction_schema_version") != "ai.prediction.v1":
            raise ModelPackageError("ModelPackage prediction schema is unsupported")

        actual_artifact_sha256 = hashlib.sha256(model_artifact).hexdigest()
        expected_artifact_sha256 = _text(
            normalized_manifest.get("model_artifact_sha256"),
            "model_artifact_sha256",
        )
        _require_digest(expected_artifact_sha256, "model_artifact_sha256")
        if actual_artifact_sha256 != expected_artifact_sha256:
            raise ModelPackageError("M1 model artifact digest mismatch")

        artifact = json.loads(model_artifact)
        if (
            not isinstance(artifact, Mapping)
            or artifact.get("schema") != "m1-model-artifact/v2"
        ):
            raise ModelPackageError("unsupported M1 model artifact schema")
        raw_estimators = artifact.get("estimators")
        if not isinstance(raw_estimators, list) or not raw_estimators:
            raise ModelPackageError("M1 model artifact requires estimators")

        dataset_version = _text(
            normalized_manifest.get("dataset_version"), "dataset_version"
        )
        feature_set_version = _text(
            normalized_manifest.get("feature_set_version"), "feature_set_version"
        )
        split_sha256 = _text(
            normalized_manifest.get("split_manifest_sha256"),
            "split_manifest_sha256",
        )
        _require_digest(split_sha256, "split_manifest_sha256")
        split_version = normalized_manifest.get("split_manifest_version", "1")
        if split_version not in {"1", "2"}:
            raise ModelPackageError("unsupported SplitManifest version")
        calibration_version = _text(
            normalized_manifest.get("calibration_version"), "calibration_version"
        )
        label_definition_version = _text(
            normalized_manifest.get("label_definition_version"),
            "label_definition_version",
        )

        estimators = tuple(
            _load_estimator(
                raw,
                dataset_version=dataset_version,
                feature_set_version=feature_set_version,
                split_sha256=split_sha256,
                split_version=split_version,
                calibration_version=calibration_version,
                label_definition_version=label_definition_version,
            )
            for raw in raw_estimators
        )
        targets = normalized_manifest.get("targets")
        expected_targets = [
            {
                "target_name": estimator.target.kind.value,
                "target_horizon_id": estimator.target.horizon_id,
            }
            for estimator in estimators
        ]
        if targets != expected_targets:
            raise ModelPackageError("ModelPackage target list does not match artifact")

        return LoadedM1ModelPackage(
            model_version=_text(
                normalized_manifest.get("model_version"), "model_version"
            ),
            package_sha256=actual_package_sha256,
            model_artifact_sha256=actual_artifact_sha256,
            feature_set_version=feature_set_version,
            calibration_version=calibration_version,
            prediction_schema_version="ai.prediction.v1",
            predictor=M1RiskPredictor(estimators),
        )
    except ModelPackageError:
        raise
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ModelPackageError("invalid M1 ModelPackage content") from exc


def _load_estimator(
    value: object,
    *,
    dataset_version: str,
    feature_set_version: str,
    split_sha256: str,
    split_version: str,
    calibration_version: str,
    label_definition_version: str,
) -> M1Estimator:
    raw = _mapping(value, "estimator")
    target_data = _mapping(raw.get("target"), "target")
    target = M1Target(
        kind=M1TargetKind(_text(target_data.get("kind"), "target.kind")),
        horizon_id=_text(target_data.get("horizon_id"), "target.horizon_id"),
        label_definition_version=_text(
            target_data.get("label_definition_version"),
            "target.label_definition_version",
        ),
    )
    if target.label_definition_version != label_definition_version:
        raise ModelPackageError("estimator label lineage does not match manifest")
    if (
        _text(raw.get("dataset_version"), "estimator.dataset_version")
        != dataset_version
        or _text(raw.get("feature_set_version"), "estimator.feature_set_version")
        != feature_set_version
        or _text(raw.get("split_manifest_sha256"), "estimator.split_manifest_sha256")
        != split_sha256
    ):
        raise ModelPackageError("estimator lineage does not match manifest")

    raw_calibrator = _mapping(raw.get("calibrator"), "calibrator")
    if (
        _text(raw_calibrator.get("version"), "calibrator.version")
        != calibration_version
        or _text(raw_calibrator.get("dataset_version"), "calibrator.dataset_version")
        != dataset_version
        or _text(
            raw_calibrator.get("split_manifest_sha256"),
            "calibrator.split_manifest_sha256",
        )
        != split_sha256
    ):
        raise ModelPackageError("calibrator lineage does not match manifest")
    count = raw_calibrator.get("validation_sample_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 2:
        raise ModelPackageError("calibrator validation sample count is invalid")
    raw_bins = raw_calibrator.get("bins")
    if not isinstance(raw_bins, list) or not raw_bins:
        raise ModelPackageError("calibrator bins are required")
    bins: list[CalibrationBin] = []
    prior_upper: float | None = None
    prior_probability: float | None = None
    for item in raw_bins:
        calibration_bin = _mapping(item, "calibrator bin")
        lower = _finite_number(calibration_bin.get("lower_score"), "lower_score")
        upper = _finite_number(calibration_bin.get("upper_score"), "upper_score")
        probability = _finite_number(calibration_bin.get("probability"), "probability")
        if (
            lower < 0
            or upper > 1
            or lower > upper
            or probability < 0
            or probability > 1
            or (prior_upper is not None and lower <= prior_upper)
            or (prior_probability is not None and probability < prior_probability)
        ):
            raise ModelPackageError("calibrator bins are malformed or non-monotone")
        bins.append(CalibrationBin(lower, upper, probability))
        prior_upper = upper
        prior_probability = probability
    calibrator = IsotonicCalibrator(
        bins=tuple(bins),
        validation_sample_count=count,
        version=calibration_version,
        dataset_version=dataset_version,
        split_manifest_sha256=split_sha256,
        fit_partition=raw_calibrator.get("fit_partition", "VALIDATION"),
        calibration_protocol_version=raw_calibrator.get(
            "calibration_protocol_version", "legacy-validation-calibration-v1"
        ),
        calibration_partition_sha256=raw_calibrator.get(
            "calibration_partition_sha256", ""
        ),
        calibration_group_count=raw_calibrator.get("calibration_group_count", 0),
    )
    if split_version in {"2", "v2"} and (
        calibrator.fit_partition != "CAL"
        or calibrator.calibration_protocol_version != "disjoint-calibration-v2"
        or not _SHA256.fullmatch(calibrator.calibration_partition_sha256)
        or calibrator.calibration_group_count < 1
    ):
        raise ModelPackageError("v2 ModelPackage lacks exact CAL calibration binding")

    threshold_data = raw.get("threshold_rule")
    threshold = None
    if threshold_data is not None:
        threshold_mapping = _mapping(threshold_data, "threshold_rule")
        threshold = ThresholdRule(
            feature_name=_text(threshold_mapping.get("feature_name"), "feature_name"),
            operator=ThresholdOperator(
                _text(threshold_mapping.get("operator"), "threshold operator")
            ),
            threshold=_finite_number(
                threshold_mapping.get("threshold"), "threshold value"
            ),
        )
    prior_probability = raw.get("prior_probability")
    if prior_probability is not None:
        prior_probability = _finite_number(prior_probability, "prior_probability")
        if not 0 <= prior_probability <= 1:
            raise ModelPackageError("prior probability is outside [0,1]")
    algorithm = M1Algorithm(_text(raw.get("algorithm"), "algorithm"))
    feature_names = tuple(
        _text(item, "feature name")
        for item in _list(raw.get("feature_names"), "feature_names")
    )
    means = _numbers(raw.get("means"), "means")
    scales = _numbers(raw.get("scales"), "scales")
    coefficients = _numbers(raw.get("coefficients"), "coefficients")
    if len(set(feature_names)) != len(feature_names):
        raise ModelPackageError("estimator feature names must be unique")
    if algorithm is M1Algorithm.LOGISTIC and (
        not feature_names
        or len(coefficients) != len(feature_names) + 1
        or len(means) != len(feature_names)
        or len(scales) != len(feature_names)
        or any(scale <= 0 for scale in scales)
        or threshold is not None
        or prior_probability is not None
    ):
        raise ModelPackageError("logistic estimator parameters are incomplete")
    if algorithm is M1Algorithm.HISTORICAL_PRIOR and (
        feature_names
        or prior_probability is None
        or threshold is not None
        or means
        or scales
        or coefficients
    ):
        raise ModelPackageError("historical-prior estimator parameters are invalid")
    if algorithm is M1Algorithm.THRESHOLD and (
        threshold is None
        or feature_names != (threshold.feature_name,)
        or prior_probability is not None
        or means
        or scales
        or coefficients
    ):
        raise ModelPackageError("threshold estimator parameters are invalid")
    return M1Estimator(
        target=target,
        algorithm=algorithm,
        dataset_version=dataset_version,
        feature_set_version=feature_set_version,
        split_manifest_sha256=split_sha256,
        feature_names=feature_names,
        means=means,
        scales=scales,
        coefficients=coefficients,
        prior_probability=prior_probability,
        threshold_rule=threshold,
        calibrator=calibrator,
    )


def _json_mapping(value: Mapping[str, Any], field: str) -> dict[str, Any]:
    return {
        str(key): _json_value(item, f"{field}.{key}") for key, item in value.items()
    }


def _json_value(value: Any, field: str) -> Any:
    if isinstance(value, Mapping):
        return _json_mapping(value, field)
    if isinstance(value, tuple | list):
        return [_json_value(item, field) for item in value]
    return value


def _mapping(value: object, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ModelPackageError(f"{field} must be an object")
    return value


def _list(value: object, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise ModelPackageError(f"{field} must be an array")
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ModelPackageError(f"{field} must be non-empty")
    return value


def _finite_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ModelPackageError(f"{field} must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise ModelPackageError(f"{field} must be finite")
    return result


def _numbers(value: object, field: str) -> tuple[float, ...]:
    return tuple(_finite_number(item, field) for item in _list(value, field))


def _require_digest(value: str, field: str) -> None:
    if not _SHA256.fullmatch(value):
        raise ModelPackageError(f"{field} must be a lowercase SHA-256 digest")


def build_m1_model_package(
    estimators: M1Estimator | Sequence[M1Estimator],
    dataset: M1Dataset,
    *,
    model_version: str,
    training_run_id: str,
    calibration_version: str,
    prediction_schema_version: str,
    code_revision: str,
    model_artifact_ref: str,
) -> M1ModelPackage:
    """Bind calibrated horizon estimators to the exact versions that produced them."""
    normalized_estimators = (
        (estimators,) if isinstance(estimators, M1Estimator) else tuple(estimators)
    )
    if not normalized_estimators:
        raise ModelPackageError("an M1 ModelPackage requires at least one estimator")
    target_keys = [estimator.target.key for estimator in normalized_estimators]
    if len(target_keys) != len(set(target_keys)):
        raise ModelPackageError(
            "an M1 ModelPackage cannot duplicate a target/horizon pair"
        )
    for field, value in (
        ("model_version", model_version),
        ("training_run_id", training_run_id),
        ("calibration_version", calibration_version),
        ("prediction_schema_version", prediction_schema_version),
        ("model_artifact_ref", model_artifact_ref),
    ):
        if not value.strip():
            raise ModelPackageError(f"{field} must be non-empty")
    if not _GIT_SHA.fullmatch(code_revision):
        raise ModelPackageError("code_revision must be a full Git SHA")
    feature_set = set(dataset.feature_names())
    try:
        expected_calibration = calibration_binding(
            dataset.split_manifest.version, dataset.split_manifest.assignments
        )
    except ValueError as exc:
        raise ModelPackageError(str(exc)) from exc
    label_versions = {
        estimator.target.label_definition_version for estimator in normalized_estimators
    }
    if label_versions != {dataset.label_definition_version}:
        raise ModelPackageError(
            "target LabelDefinitionVersion does not match the DatasetVersion"
        )

    def serialize_estimator(estimator: M1Estimator) -> dict[str, Any]:
        calibrator = estimator.calibrator
        if calibrator is None:
            raise ModelPackageError(
                "an uncalibrated estimator cannot form an M1 ModelPackage"
            )
        if (
            estimator.dataset_version != dataset.dataset_version
            or estimator.feature_set_version != dataset.feature_set_version
            or estimator.split_manifest_sha256 != dataset.split_manifest.manifest_sha256
        ):
            raise ModelPackageError(
                "estimator lineage does not match the DatasetVersion and SplitManifest"
            )
        if (
            calibrator.dataset_version != dataset.dataset_version
            or calibrator.split_manifest_sha256
            != dataset.split_manifest.manifest_sha256
        ):
            raise ModelPackageError(
                "calibrator lineage does not match the DatasetVersion and SplitManifest"
            )
        if calibrator.version != calibration_version:
            raise ModelPackageError(
                "calibration version does not match every fitted calibrator"
            )
        if (
            calibrator.fit_partition != expected_calibration.partition
            or calibrator.calibration_protocol_version
            != expected_calibration.protocol_version
            or calibrator.calibration_partition_sha256
            != expected_calibration.assignment_sha256
            or calibrator.calibration_group_count != expected_calibration.group_count
        ):
            raise ModelPackageError(
                "calibrator does not bind the versioned calibration partition"
            )
        if any(name not in feature_set for name in estimator.feature_names):
            raise ModelPackageError(
                "estimator FeatureSetVersion is not present in the DatasetVersion"
            )
        return {
            "algorithm": estimator.algorithm.value,
            "target": {
                "kind": estimator.target.kind.value,
                "horizon_id": estimator.target.horizon_id,
                "label_definition_version": estimator.target.label_definition_version,
            },
            "feature_names": list(estimator.feature_names),
            "dataset_version": estimator.dataset_version,
            "feature_set_version": estimator.feature_set_version,
            "split_manifest_sha256": estimator.split_manifest_sha256,
            "means": list(estimator.means),
            "scales": list(estimator.scales),
            "coefficients": list(estimator.coefficients),
            "prior_probability": estimator.prior_probability,
            "threshold_rule": (
                {
                    "feature_name": estimator.threshold_rule.feature_name,
                    "operator": estimator.threshold_rule.operator.value,
                    "threshold": estimator.threshold_rule.threshold,
                }
                if estimator.threshold_rule is not None
                else None
            ),
            "calibrator": {
                "version": calibrator.version,
                "validation_sample_count": calibrator.validation_sample_count,
                "dataset_version": calibrator.dataset_version,
                "split_manifest_sha256": calibrator.split_manifest_sha256,
                "fit_partition": calibrator.fit_partition,
                "calibration_protocol_version": calibrator.calibration_protocol_version,
                "calibration_partition_sha256": calibrator.calibration_partition_sha256,
                "calibration_group_count": calibrator.calibration_group_count,
                "bins": [
                    {
                        "lower_score": item.lower_score,
                        "upper_score": item.upper_score,
                        "probability": item.probability,
                    }
                    for item in calibrator.bins
                ],
            },
        }

    ordered_estimators = tuple(
        sorted(
            normalized_estimators,
            key=lambda estimator: (
                estimator.target.kind.value,
                estimator.target.horizon_id,
            ),
        )
    )
    artifact_payload = {
        "schema": "m1-model-artifact/v2",
        "estimators": [
            serialize_estimator(estimator) for estimator in ordered_estimators
        ],
    }
    artifact_bytes = json.dumps(
        artifact_payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    artifact_sha = hashlib.sha256(artifact_bytes).hexdigest()
    manifest = {
        "schema": "m1-model-package-manifest/v2",
        "model_version": model_version,
        "prediction_type": "M1",
        "targets": [
            {
                "target_name": estimator.target.kind.value,
                "target_horizon_id": estimator.target.horizon_id,
            }
            for estimator in ordered_estimators
        ],
        "model_artifact_ref": model_artifact_ref,
        "model_artifact_sha256": artifact_sha,
        "training_run_id": training_run_id,
        "dataset_version": dataset.dataset_version,
        "split_manifest_id": dataset.split_manifest.split_id,
        "split_manifest_version": dataset.split_manifest.version,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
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
                "simulation_time_unit": source.simulation_time_unit,
                "event_count": source.event_count,
                "provenance_class": source.provenance_class,
                "oracle_data_included": source.oracle_data_included,
            }
            for source in dataset.source_runs
        ],
        "feature_set_version": dataset.feature_set_version,
        "label_definition_version": dataset.label_definition_version,
        "calibration_version": calibration_version,
        "prediction_schema_version": prediction_schema_version,
        "code_revision": code_revision,
    }
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    package_sha = hashlib.sha256(manifest_bytes).hexdigest()
    if not _SHA256.fullmatch(artifact_sha) or not _SHA256.fullmatch(package_sha):
        raise M1DataError("internal artifact digest is malformed")
    return M1ModelPackage(
        manifest=MappingProxyType(
            {
                **manifest,
                "targets": tuple(
                    MappingProxyType(target) for target in manifest["targets"]
                ),
            }
        ),
        model_artifact=artifact_bytes,
        model_artifact_sha256=artifact_sha,
        package_sha256=package_sha,
    )
