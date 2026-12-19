"""Immutable M1 model artifact and lineage manifest construction."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .dataset import M1DataError, M1Dataset
from .m1 import M1Estimator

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
