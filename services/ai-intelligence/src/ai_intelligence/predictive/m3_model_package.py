"""Integrity-checked loading for immutable M3 model-package artifacts."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .m3 import (
    M3Algorithm,
    M3CalibrationBin,
    M3Calibrator,
    M3Estimator,
    M3Metrics,
    M3ModelPackage,
    M3Predictor,
    M3PrevalenceProfile,
    M3TrainingError,
    M3TreeNode,
    _calibrator_dict,
    _estimator_dict,
    _identity_sha256,
)

_SHA256 = re.compile(r"[0-9a-f]{64}")
_GIT_SHA = re.compile(r"[0-9a-f]{40}")
_SCHEMA = "m3-model-package/v1"
_TARGET = "defect_present_at_next_inspection"


class M3ModelPackageError(ValueError):
    """An M3 package failed integrity, schema, or lineage verification."""


@dataclass(frozen=True, slots=True)
class LoadedM3ModelPackage:
    """Verified M3 package accepted by an inference adapter."""

    model_version: str
    package_sha256: str
    feature_set_version: str
    calibration_version: str
    predictor: M3Predictor


def load_m3_model_package(
    package_bytes: bytes,
    *,
    expected_package_sha256: str,
    expected_model_version: str,
) -> LoadedM3ModelPackage:
    """Verify trusted digest and model-version pins before inference."""
    if not isinstance(package_bytes, bytes) or not package_bytes:
        raise M3ModelPackageError("M3 ModelPackage bytes are required")
    if len(package_bytes) > 50_000_000:
        raise M3ModelPackageError("M3 ModelPackage exceeds the bounded size")
    if not isinstance(expected_package_sha256, str) or not _SHA256.fullmatch(
        expected_package_sha256
    ):
        raise M3ModelPackageError("expected package digest must be lowercase SHA-256")
    if (
        not isinstance(expected_model_version, str)
        or not expected_model_version.strip()
    ):
        raise M3ModelPackageError("expected model version must be non-empty")
    try:
        envelope = json.loads(package_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise M3ModelPackageError("M3 ModelPackage must be strict JSON") from None
    if not isinstance(envelope, Mapping) or set(envelope) != {
        "schema",
        "model_version",
        "artifact_sha256",
        "artifact",
    }:
        raise M3ModelPackageError("M3 ModelPackage envelope schema is invalid")
    if _canonical(envelope, "envelope") != package_bytes:
        raise M3ModelPackageError("M3 ModelPackage serialization is not canonical")
    if envelope["schema"] not in {_SCHEMA, "m3-model-package/v2"}:
        raise M3ModelPackageError("unsupported M3 ModelPackage schema")
    if envelope["model_version"] != expected_model_version:
        raise M3ModelPackageError(
            "M3 ModelPackage model version differs from trusted pin"
        )
    artifact = _mapping(envelope["artifact"], "artifact")
    artifact_bytes = _canonical(artifact, "artifact")
    artifact_digest = hashlib.sha256(artifact_bytes).hexdigest()
    declared_digest = envelope["artifact_sha256"]
    if (
        not isinstance(declared_digest, str)
        or not hmac.compare_digest(artifact_digest, declared_digest)
        or not hmac.compare_digest(artifact_digest, expected_package_sha256)
    ):
        raise M3ModelPackageError("M3 ModelPackage digest mismatch")
    try:
        package = _reconstruct_package(
            _string(envelope["model_version"], "model_version"), artifact
        )
    except (KeyError, TypeError, ValueError, M3TrainingError) as error:
        if isinstance(error, M3ModelPackageError):
            raise
        raise M3ModelPackageError(f"invalid M3 ModelPackage: {error}") from error
    if package.artifact_sha256 != artifact_digest:
        raise M3ModelPackageError("M3 reconstructed artifact digest mismatch")
    return LoadedM3ModelPackage(
        model_version=package.model_version,
        package_sha256=artifact_digest,
        feature_set_version=package.estimator.feature_set_version,
        calibration_version=package.calibrator.version,
        predictor=M3Predictor(package.estimator, package.calibrator),
    )


def _reconstruct_package(
    model_version: str, artifact: Mapping[str, Any]
) -> M3ModelPackage:
    _keys(
        artifact,
        {
            "schema",
            "target",
            "estimator",
            "calibration",
            "evaluation",
            "lineage",
            "promotion_decision",
            "evaluation_disposition",
        },
        "artifact",
    )
    if (
        artifact["schema"]
        not in {
            "m3-model-artifact/v1",
            "m3-model-artifact/v2",
        }
        or artifact["target"] != _TARGET
    ):
        raise M3ModelPackageError("unsupported M3 model artifact or target")
    lineage = _mapping(artifact["lineage"], "lineage")
    _keys(
        lineage,
        {
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
            "defect_taxonomy_version",
            "split_id",
            "split_version",
            "split_manifest_sha256",
            "source_revision",
            "training_run_id",
            "runtime_environment",
        },
        "lineage",
    )
    source_revision = _string(lineage["source_revision"], "source_revision")
    if not _GIT_SHA.fullmatch(source_revision):
        raise M3ModelPackageError("source_revision must be a full Git SHA")
    _string(lineage["split_id"], "split_id")
    _string(lineage["split_version"], "split_version")
    estimator = _load_estimator(_mapping(artifact["estimator"], "estimator"), lineage)
    calibrator = _load_calibrator(
        _mapping(artifact["calibration"], "calibration"),
        estimator,
        split_version=_string(lineage["split_version"], "split_version"),
    )
    evaluation = _load_metrics(_mapping(artifact["evaluation"], "evaluation"))
    if (
        estimator.dataset_version
        != _string(lineage["dataset_version"], "dataset_version")
        or estimator.feature_set_version
        != _string(lineage["feature_set_version"], "feature_set_version")
        or estimator.label_definition_version
        != _string(lineage["label_definition_version"], "label_definition_version")
        or estimator.defect_taxonomy_version
        != _string(lineage["defect_taxonomy_version"], "defect_taxonomy_version")
        or estimator.split_manifest_sha256
        != _digest(lineage["split_manifest_sha256"], "split_manifest_sha256")
        or evaluation.dataset_version != estimator.dataset_version
        or evaluation.split_manifest_sha256 != estimator.split_manifest_sha256
        or evaluation.algorithm is not estimator.algorithm
        or evaluation.estimator_sha256 != _identity_sha256(_estimator_dict(estimator))
        or evaluation.calibrator_sha256
        != _identity_sha256(_calibrator_dict(calibrator))
    ):
        raise M3ModelPackageError(
            "M3 estimator, calibration, evaluation, and lineage differ"
        )
    if artifact["promotion_decision"] != "NOT_MADE_BY_TRAINING_OR_EVALUATION":
        raise M3ModelPackageError(
            "M3 package cannot carry a training promotion decision"
        )
    disposition = (
        "BENCHMARK_ELIGIBLE_FOR_REVIEW"
        if evaluation.benchmark_eligible
        else "FIXTURE_OR_NONREPRESENTATIVE_ONLY"
    )
    if artifact["evaluation_disposition"] != disposition:
        raise M3ModelPackageError(
            "M3 evaluation disposition differs from evaluation eligibility"
        )
    return M3ModelPackage(
        model_version=model_version,
        training_run_id=_string(lineage["training_run_id"], "training_run_id"),
        source_revision=source_revision,
        runtime_environment=_string(
            lineage["runtime_environment"], "runtime_environment"
        ),
        estimator=estimator,
        calibrator=calibrator,
        evaluation=evaluation,
        artifact_sha256=hashlib.sha256(_canonical(artifact, "artifact")).hexdigest(),
        _artifact_json=_canonical(artifact, "artifact").decode("utf-8"),
    )


def _load_estimator(raw: Mapping[str, Any], lineage: Mapping[str, Any]) -> M3Estimator:
    _keys(
        raw,
        {
            "algorithm",
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
            "defect_taxonomy_version",
            "split_manifest_sha256",
            "simulation_time_unit",
            "training_cutoff_time",
            "feature_names",
            "means",
            "scales",
            "coefficients",
            "global_prior",
            "route_priors",
            "machine_recipe_priors",
            "base_logit",
            "trees",
            "algorithm_config",
        },
        "estimator",
    )
    priors = _mapping(raw["route_priors"], "route_priors")
    machine_priors_raw = _array(raw["machine_recipe_priors"], "machine_recipe_priors")
    machine_priors: dict[tuple[str, str], float] = {}
    for item in machine_priors_raw:
        record = _mapping(item, "machine_recipe_prior")
        _keys(record, {"machine_id", "recipe_version", "value"}, "machine_recipe_prior")
        key = (
            _string(record["machine_id"], "machine_id"),
            _string(record["recipe_version"], "recipe_version"),
        )
        if key in machine_priors:
            raise M3ModelPackageError("duplicate machine/recipe prior")
        machine_priors[key] = _number(record["value"], "machine recipe prior")
    config = _mapping(raw["algorithm_config"], "algorithm_config")
    estimator = M3Estimator(
        algorithm=M3Algorithm(_string(raw["algorithm"], "algorithm")),
        dataset_version=_string(raw["dataset_version"], "dataset_version"),
        feature_set_version=_string(raw["feature_set_version"], "feature_set_version"),
        label_definition_version=_string(
            raw["label_definition_version"], "label_definition_version"
        ),
        defect_taxonomy_version=_string(
            raw["defect_taxonomy_version"], "defect_taxonomy_version"
        ),
        split_manifest_sha256=_digest(
            raw["split_manifest_sha256"], "split_manifest_sha256"
        ),
        simulation_time_unit=_string(
            raw["simulation_time_unit"], "simulation_time_unit"
        ),
        training_cutoff_time=_integer(
            raw["training_cutoff_time"], "training_cutoff_time"
        ),
        feature_names=tuple(
            _string(value, "feature_name")
            for value in _array(raw["feature_names"], "feature_names")
        ),
        means=tuple(_number(value, "mean") for value in _array(raw["means"], "means")),
        scales=tuple(
            _number(value, "scale") for value in _array(raw["scales"], "scales")
        ),
        coefficients=tuple(
            _number(value, "coefficient")
            for value in _array(raw["coefficients"], "coefficients")
        ),
        global_prior=_nullable_number(raw["global_prior"], "global_prior"),
        route_priors={
            _string(key, "route family"): _number(value, "route prior")
            for key, value in priors.items()
        },
        machine_recipe_priors=machine_priors,
        base_logit=_nullable_number(raw["base_logit"], "base_logit"),
        trees=tuple(_load_tree(value) for value in _array(raw["trees"], "trees")),
        algorithm_config=dict(config),
    )
    for name in (
        "dataset_version",
        "feature_set_version",
        "label_definition_version",
        "defect_taxonomy_version",
        "split_manifest_sha256",
    ):
        if getattr(estimator, name) != lineage[name]:
            raise M3ModelPackageError(f"estimator {name} differs from package lineage")
    return estimator


def _load_tree(value: object) -> M3TreeNode:
    raw = _mapping(value, "tree node")
    if set(raw) == {"value"}:
        return M3TreeNode(value=_number(raw["value"], "tree leaf value"))
    _keys(raw, {"feature_name", "threshold", "left", "right"}, "tree split")
    return M3TreeNode(
        feature_name=_string(raw["feature_name"], "tree feature"),
        threshold=_number(raw["threshold"], "tree threshold"),
        left=_load_tree(raw["left"]),
        right=_load_tree(raw["right"]),
    )


def _load_calibrator(
    raw: Mapping[str, Any], estimator: M3Estimator, *, split_version: str
) -> M3Calibrator:
    calibration_fields = {
        "version",
        "method",
        "validation_sample_count",
        "validation_cutoff_time",
        "dataset_version",
        "split_manifest_sha256",
        "prevalence_profile",
        "bins",
    }
    if split_version == "2" or split_version.endswith("-v2"):
        calibration_fields |= {
            "fit_partition",
            "calibration_protocol_version",
            "calibration_partition_sha256",
            "calibration_group_count",
        }
    _keys(
        raw,
        calibration_fields,
        "calibration",
    )
    bins: list[M3CalibrationBin] = []
    for value in _array(raw["bins"], "calibration bins"):
        item = _mapping(value, "calibration bin")
        _keys(item, {"lower_score", "upper_score", "probability"}, "calibration bin")
        bins.append(
            M3CalibrationBin(
                lower_score=_number(item["lower_score"], "lower_score"),
                upper_score=_number(item["upper_score"], "upper_score"),
                probability=_number(item["probability"], "probability"),
            )
        )
    calibrator = M3Calibrator(
        version=_string(raw["version"], "calibration version"),
        coverage_method=_string(raw["method"], "calibration method"),
        bins=tuple(bins),
        validation_sample_count=_integer(
            raw["validation_sample_count"], "validation_sample_count"
        ),
        validation_cutoff_time=_integer(
            raw["validation_cutoff_time"], "validation_cutoff_time"
        ),
        dataset_version=_string(raw["dataset_version"], "calibration dataset_version"),
        split_manifest_sha256=_digest(
            raw["split_manifest_sha256"], "calibration split_manifest_sha256"
        ),
        prevalence_profile=M3PrevalenceProfile(
            _string(raw["prevalence_profile"], "prevalence_profile")
        ),
        fit_partition=_string(raw.get("fit_partition", "VALIDATION"), "fit_partition"),
        calibration_protocol_version=_string(
            raw.get("calibration_protocol_version", "legacy-validation-calibration-v1"),
            "calibration_protocol_version",
        ),
        calibration_partition_sha256=_string(
            raw.get("calibration_partition_sha256", "legacy-not-bound"),
            "calibration_partition_sha256",
        )
        if split_version == "2" or split_version.endswith("-v2")
        else "",
        calibration_group_count=_integer(
            raw.get("calibration_group_count", 0), "calibration_group_count"
        ),
    )
    is_v2 = split_version == "2" or split_version.endswith("-v2")
    if is_v2 and (
        calibrator.fit_partition != "CAL"
        or calibrator.calibration_protocol_version != "disjoint-calibration-v2"
        or not _SHA256.fullmatch(calibrator.calibration_partition_sha256)
        or calibrator.calibration_group_count < 1
    ):
        raise M3ModelPackageError("v2 ModelPackage requires an exact CAL binding")
    if (
        calibrator.dataset_version != estimator.dataset_version
        or calibrator.split_manifest_sha256 != estimator.split_manifest_sha256
    ):
        raise M3ModelPackageError("M3 calibrator lineage differs from estimator")
    return calibrator


def _load_metrics(raw: Mapping[str, Any]) -> M3Metrics:
    names = set(M3Metrics.__dataclass_fields__)
    _keys(raw, names, "evaluation")
    slices_raw = _mapping(raw["slices"], "evaluation slices")
    slices: dict[str, Mapping[str, float | int | None]] = {}
    for name, metrics_raw in slices_raw.items():
        slice_values = _mapping(metrics_raw, f"slice {name}")
        normalized: dict[str, float | int | None] = {}
        for key, value in slice_values.items():
            normalized[key] = None if value is None else _number_or_integer(value, key)
        slices[_string(name, "slice name")] = normalized
    values: dict[str, Any] = {"slices": slices}
    optional = {
        "prevalence",
        "pr_auc",
        "precision_at_budget",
        "recall_at_budget",
        "specificity_at_budget",
        "brier_score",
        "log_loss",
        "expected_calibration_error",
        "risk_lift_at_budget",
        "positive_mean_lead_time",
    }
    integer_fields = {"sample_count", "positive_count", "censored_count"}
    for name, value in raw.items():
        if name == "slices":
            continue
        if name == "algorithm":
            values[name] = M3Algorithm(_string(value, name))
        elif name == "prevalence_profile":
            values[name] = M3PrevalenceProfile(_string(value, name))
        elif name == "benchmark_eligible":
            if not isinstance(value, bool):
                raise M3ModelPackageError("benchmark_eligible must be boolean")
            values[name] = value
        elif name in optional and value is None:
            values[name] = None
        elif name in integer_fields:
            values[name] = _integer(value, name)
        elif name in {
            "dataset_version",
            "split_manifest_sha256",
            "estimator_sha256",
            "calibrator_sha256",
        }:
            values[name] = _string(value, name)
        else:
            values[name] = _number(value, name)
    metrics = M3Metrics(**values)
    if (
        metrics.sample_count < 0
        or metrics.positive_count < 0
        or metrics.censored_count < 0
        or metrics.positive_count > metrics.sample_count
    ):
        raise M3ModelPackageError("M3 evaluation counts are invalid")
    if (
        (metrics.log_loss is not None and metrics.log_loss < 0)
        or (metrics.risk_lift_at_budget is not None and metrics.risk_lift_at_budget < 0)
        or (
            metrics.positive_mean_lead_time is not None
            and metrics.positive_mean_lead_time < 0
        )
    ):
        raise M3ModelPackageError("M3 evaluation contains negative metrics")
    for name in (
        "prevalence",
        "pr_auc",
        "precision_at_budget",
        "recall_at_budget",
        "specificity_at_budget",
        "brier_score",
        "expected_calibration_error",
        "inspection_budget_fraction",
    ):
        value = getattr(metrics, name)
        if value is not None and not 0 <= value <= 1:
            raise M3ModelPackageError(f"M3 evaluation {name} is outside [0, 1]")
    return metrics


def _mapping(value: object, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or any(not isinstance(key, str) for key in value):
        raise M3ModelPackageError(f"{name} must be an object")
    return value


def _keys(value: Mapping[str, Any], expected: set[str], name: str) -> None:
    if set(value) != expected:
        raise M3ModelPackageError(f"{name} fields do not match the package schema")


def _array(value: object, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise M3ModelPackageError(f"{name} must be an array")
    return value


def _string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise M3ModelPackageError(f"{name} must be non-empty text")
    return value


def _number(value: object, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(float(value))
    ):
        raise M3ModelPackageError(f"{name} must be a finite number")
    return float(value)


def _number_or_integer(value: object, name: str) -> int | float | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(float(value))
    ):
        raise M3ModelPackageError(f"{name} must be a finite number")
    return value


def _nullable_number(value: object, name: str) -> float | None:
    return None if value is None else _number(value, name)


def _integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise M3ModelPackageError(f"{name} must be an integer")
    return value


def _digest(value: object, name: str) -> str:
    digest = _string(value, name)
    if not _SHA256.fullmatch(digest):
        raise M3ModelPackageError(f"{name} must be lowercase SHA-256")
    return digest


def _canonical(value: Mapping[str, Any], name: str) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    except (TypeError, ValueError):
        raise M3ModelPackageError(f"{name} is not strict JSON") from None
