"""Integrity-checked loading for immutable M2 model-package artifacts."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .m2 import (
    M2Algorithm,
    M2Estimator,
    M2Evaluation,
    M2IntervalCalibrator,
    M2ModelPackage,
    M2Predictor,
    M2TrainingError,
)

_SHA256 = re.compile(r"[0-9a-f]{64}")


class M2ModelPackageError(ValueError):
    """An M2 package failed integrity, schema, or lineage verification."""


@dataclass(frozen=True, slots=True)
class LoadedM2ModelPackage:
    """Verified M2 package accepted by an inference adapter."""

    model_version: str
    package_sha256: str
    feature_set_version: str
    calibration_version: str
    predictor: M2Predictor


def load_m2_model_package(
    package_bytes: bytes,
    *,
    expected_package_sha256: str,
) -> LoadedM2ModelPackage:
    """Load a serialized package only when its digest matches a trusted pin.

    The caller resolves package bytes and obtains the expected digest from its
    governed model reference. This function neither discovers nor promotes a
    model and never accesses the evaluation dataset.
    """
    if not isinstance(package_bytes, bytes) or not package_bytes:
        raise M2ModelPackageError("M2 ModelPackage bytes are required")
    if not _SHA256.fullmatch(expected_package_sha256):
        raise M2ModelPackageError("expected package digest must be lowercase SHA-256")
    try:
        envelope = json.loads(package_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise M2ModelPackageError("M2 ModelPackage must be strict JSON") from None
    if not isinstance(envelope, Mapping):
        raise M2ModelPackageError("M2 ModelPackage envelope schema is invalid")
    canonical_envelope = json.dumps(
        envelope,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    if canonical_envelope != package_bytes:
        raise M2ModelPackageError("M2 ModelPackage serialization is not canonical")
    if not isinstance(envelope, Mapping) or set(envelope) != {
        "artifact",
        "artifact_sha256",
    }:
        raise M2ModelPackageError("M2 ModelPackage envelope schema is invalid")
    artifact = envelope["artifact"]
    if not isinstance(artifact, Mapping):
        raise M2ModelPackageError("M2 model artifact must be an object")
    try:
        canonical = json.dumps(
            artifact,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise M2ModelPackageError("M2 model artifact is not strict JSON") from None
    actual_digest = hashlib.sha256(canonical).hexdigest()
    declared_digest = envelope["artifact_sha256"]
    if (
        not isinstance(declared_digest, str)
        or not hmac.compare_digest(actual_digest, declared_digest)
        or not hmac.compare_digest(actual_digest, expected_package_sha256)
    ):
        raise M2ModelPackageError("M2 ModelPackage digest mismatch")
    if artifact.get("artifact_format_version") not in {
        "m2-model-package-v1",
        "m2-model-package-v2",
    }:
        raise M2ModelPackageError("unsupported M2 ModelPackage format")

    try:
        package = _reconstruct_package(artifact)
    except (KeyError, TypeError, ValueError, M2TrainingError) as error:
        if isinstance(error, M2ModelPackageError):
            raise
        raise M2ModelPackageError(f"invalid M2 ModelPackage: {error}") from error
    return LoadedM2ModelPackage(
        model_version=package.model_version,
        package_sha256=actual_digest,
        feature_set_version=package.predictor.estimator.feature_set_version,
        calibration_version=package.predictor.interval_calibrator.version,
        predictor=package.predictor,
    )


def _reconstruct_package(raw: Mapping[str, Any]) -> M2ModelPackage:
    _keys(
        raw,
        {
            "artifact_format_version",
            "model_version",
            "training_run",
            "lineage",
            "estimator",
            "calibration",
            "evaluation",
        },
        "artifact",
    )
    training = _mapping(raw["training_run"], "training_run")
    _keys(
        training,
        {"training_run_id", "source_revision", "runtime_environment", "random_seed"},
        "training_run",
    )
    lineage = _mapping(raw["lineage"], "lineage")
    _keys(
        lineage,
        {
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
            "split_manifest_sha256",
            "split_manifest_id",
            "simulation_time_unit",
        },
        "lineage",
    )
    estimator_raw = _mapping(raw["estimator"], "estimator")
    _keys(
        estimator_raw,
        {
            "algorithm",
            "algorithm_config",
            "feature_names",
            "means",
            "scales",
            "coefficients",
            "global_route_family_mean",
            "route_family_means",
        },
        "estimator",
    )
    route_means_raw = estimator_raw["route_family_means"]
    if not isinstance(route_means_raw, list):
        raise M2ModelPackageError("route_family_means must be an array")
    route_means: dict[tuple[str, str], float] = {}
    for item in route_means_raw:
        record = _mapping(item, "route_family_mean")
        _keys(record, {"route_position", "product_family", "mean"}, "route_family_mean")
        key = (
            _string(record["route_position"], "route_position"),
            _string(record["product_family"], "product_family"),
        )
        if key in route_means:
            raise M2ModelPackageError("duplicate route-family mean")
        route_means[key] = _number(record["mean"], "route-family mean")
    algorithm_config = estimator_raw["algorithm_config"]
    if not isinstance(algorithm_config, Mapping):
        raise M2ModelPackageError("algorithm_config must be an object")
    estimator = M2Estimator(
        algorithm=M2Algorithm(_string(estimator_raw["algorithm"], "algorithm")),
        dataset_version=_string(lineage["dataset_version"], "dataset_version"),
        feature_set_version=_string(
            lineage["feature_set_version"], "feature_set_version"
        ),
        split_manifest_sha256=_digest(
            lineage["split_manifest_sha256"], "split_manifest_sha256"
        ),
        simulation_time_unit=_string(
            lineage["simulation_time_unit"], "simulation_time_unit"
        ),
        feature_names=tuple(
            _string(value, "feature_name")
            for value in _array(estimator_raw["feature_names"], "feature_names")
        ),
        means=tuple(
            _number(value, "mean") for value in _array(estimator_raw["means"], "means")
        ),
        scales=tuple(
            _number(value, "scale")
            for value in _array(estimator_raw["scales"], "scales")
        ),
        coefficients=tuple(
            _number(value, "coefficient")
            for value in _array(estimator_raw["coefficients"], "coefficients")
        ),
        global_route_family_mean=(
            None
            if estimator_raw["global_route_family_mean"] is None
            else _number(
                estimator_raw["global_route_family_mean"], "global_route_family_mean"
            )
        ),
        route_family_means=route_means,
        algorithm_config=dict(algorithm_config),
    )
    calibration_raw = _mapping(raw["calibration"], "calibration")
    calibration_fields = {
        "calibration_version",
        "coverage_level",
        "lower_residual",
        "upper_residual",
        "residual_distribution",
        "validation_sample_count",
    }
    format_version = raw["artifact_format_version"]
    if format_version == "m2-model-package-v2":
        calibration_fields |= {
            "fit_partition",
            "calibration_protocol_version",
            "calibration_partition_sha256",
            "calibration_group_count",
        }
    _keys(
        calibration_raw,
        calibration_fields,
        "calibration",
    )
    calibration = M2IntervalCalibrator(
        version=_string(calibration_raw["calibration_version"], "calibration_version"),
        coverage_level=_number(calibration_raw["coverage_level"], "coverage_level"),
        lower_residual=_number(calibration_raw["lower_residual"], "lower_residual"),
        upper_residual=_number(calibration_raw["upper_residual"], "upper_residual"),
        residual_distribution=tuple(
            _number(value, "residual")
            for value in _array(
                calibration_raw["residual_distribution"], "residual_distribution"
            )
        ),
        validation_sample_count=_integer(
            calibration_raw["validation_sample_count"], "validation_sample_count"
        ),
        dataset_version=estimator.dataset_version,
        split_manifest_sha256=estimator.split_manifest_sha256,
        simulation_time_unit=estimator.simulation_time_unit,
        fit_partition=_string(
            calibration_raw.get("fit_partition", "VALIDATION"), "fit_partition"
        ),
        calibration_protocol_version=_string(
            calibration_raw.get(
                "calibration_protocol_version", "legacy-validation-calibration-v1"
            ),
            "calibration_protocol_version",
        ),
        calibration_partition_sha256=_string(
            calibration_raw.get("calibration_partition_sha256", "legacy-not-bound"),
            "calibration_partition_sha256",
        )
        if format_version == "m2-model-package-v2"
        else "",
        calibration_group_count=_integer(
            calibration_raw.get("calibration_group_count", 0),
            "calibration_group_count",
        ),
    )
    evaluation_raw = _mapping(raw["evaluation"], "evaluation")
    evaluation_fields = set(M2Evaluation.__dataclass_fields__)
    _keys(evaluation_raw, evaluation_fields, "evaluation")
    evaluation_values: dict[str, Any] = {}
    for name, value in evaluation_raw.items():
        if name == "algorithm":
            evaluation_values[name] = M2Algorithm(_string(value, name))
        elif name in {
            "sample_count",
            "censored_count",
            "tardiness_sample_count",
            "tardy_count",
        }:
            evaluation_values[name] = _integer(value, name)
        elif (
            name
            in {
                "tardiness_pr_auc",
                "tardiness_precision",
                "tardiness_recall",
                "tardiness_brier_score",
                "tardiness_calibration_error",
            }
            and value is None
        ):
            evaluation_values[name] = None
        elif name in {
            "tardiness_pr_auc",
            "tardiness_precision",
            "tardiness_recall",
            "tardiness_brier_score",
            "tardiness_calibration_error",
        }:
            evaluation_values[name] = _number(value, name)
        elif name in {
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
            "split_manifest_id",
            "split_manifest_sha256",
            "simulation_time_unit",
            "calibration_version",
        }:
            evaluation_values[name] = _string(value, name)
        else:
            evaluation_values[name] = _number(value, name)
    evaluation = M2Evaluation(**evaluation_values)
    if (
        evaluation.sample_count <= 0
        or evaluation.censored_count < 0
        or evaluation.tardiness_sample_count < 0
        or evaluation.tardy_count < 0
        or evaluation.tardy_count > evaluation.tardiness_sample_count
        or not 0.0 <= evaluation.interval_coverage <= 1.0
        or evaluation.mean_interval_width < 0.0
    ):
        raise M2ModelPackageError("M2 evaluation counts or metrics are invalid")
    return M2ModelPackage(
        model_version=_string(raw["model_version"], "model_version"),
        training_run_id=_string(training["training_run_id"], "training_run_id"),
        source_revision=_string(training["source_revision"], "source_revision"),
        runtime_environment=_string(
            training["runtime_environment"], "runtime_environment"
        ),
        random_seed=(
            None
            if training["random_seed"] is None
            else _integer(training["random_seed"], "random_seed")
        ),
        predictor=M2Predictor(estimator, calibration),
        label_definition_version=_string(
            lineage["label_definition_version"], "label_definition_version"
        ),
        evaluation=evaluation,
        artifact_format_version=_string(
            raw["artifact_format_version"], "artifact_format_version"
        ),
    )


def _mapping(value: object, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise M2ModelPackageError(f"{name} must be an object")
    return value


def _keys(value: Mapping[str, Any], expected: set[str], name: str) -> None:
    if set(value) != expected:
        raise M2ModelPackageError(f"{name} fields do not match the package schema")


def _array(value: object, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise M2ModelPackageError(f"{name} must be an array")
    return value


def _string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise M2ModelPackageError(f"{name} must be non-empty text")
    return value


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise M2ModelPackageError(f"{name} must be numeric")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise M2ModelPackageError(f"{name} must be finite")
    return numeric


def _integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise M2ModelPackageError(f"{name} must be an integer")
    return value


def _digest(value: object, name: str) -> str:
    digest = _string(value, name)
    if not _SHA256.fullmatch(digest):
        raise M2ModelPackageError(f"{name} must be lowercase SHA-256")
    return digest
