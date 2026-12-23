"""Strict, immutable JSON artifacts for offline M3 DatasetVersions.

This internal research artifact format preserves existing M3 inputs, labels,
source references, DatasetVersion metadata and the frozen SplitManifest. It
does not derive labels from Vision observations or Simulator scenario fields.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .m3 import (
    M3Context,
    M3Dataset,
    M3Example,
    M3Feature,
    M3Input,
    M3Label,
    M3Partition,
    M3PrevalenceProfile,
    M3SplitManifest,
)

_SCHEMA = "m3-dataset-artifact/v1"


class M3DatasetArtifactError(ValueError):
    """A DatasetVersion artifact failed schema, digest or lineage validation."""


def _canonical(value: object) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise M3DatasetArtifactError(
            "M3 dataset artifact is not canonical JSON"
        ) from error


def _keys(value: object, expected: set[str], name: str) -> Mapping[str, Any]:
    if not isinstance(value, dict) or set(value) != expected:
        raise M3DatasetArtifactError(f"{name} fields do not match the v1 schema")
    return value


def _dataset_payload(dataset: M3Dataset) -> dict[str, Any]:
    split = dataset.split_manifest
    return {
        "dataset_version": dataset.dataset_version,
        "feature_set_version": dataset.feature_set_version,
        "label_definition_version": dataset.label_definition_version,
        "defect_taxonomy_version": dataset.defect_taxonomy_version,
        "split_manifest": {
            "split_id": split.split_id,
            "version": split.version,
            "assignments": {
                key: value.value for key, value in sorted(split.assignments.items())
            },
            "prevalence_profiles": {
                key.value: value.value
                for key, value in sorted(
                    split.prevalence_profiles.items(), key=lambda item: item[0].value
                )
            },
            "manifest_sha256": split.manifest_sha256,
            "frozen": split.frozen,
        },
        "examples": [
            {
                "input": {
                    "sample_id": example.input.sample_id,
                    "component_id": example.input.component_id,
                    "component_revision": example.input.component_revision,
                    "simulation_run_id": example.input.simulation_run_id,
                    "world_id": example.input.world_id,
                    "input_revision": example.input.input_revision,
                    "prediction_time": example.input.prediction_time,
                    "feature_cutoff_time": example.input.feature_cutoff_time,
                    "simulation_time_unit": example.input.simulation_time_unit,
                    "context": {
                        "route_family": example.input.context.route_family,
                        "process_family": example.input.context.process_family,
                        "machine_id": example.input.context.machine_id,
                        "recipe_version": example.input.context.recipe_version,
                        "load_regime": example.input.context.load_regime,
                        "observed_at": example.input.context.observed_at,
                    },
                    "features": {
                        name: {
                            "value": feature.value,
                            "observed_at": feature.observed_at,
                            "origin": feature.origin.value,
                            "source_reference": feature.source_reference,
                            "derivation_lineage": list(feature.derivation_lineage),
                            "source_model_version": feature.source_model_version,
                        }
                        for name, feature in sorted(example.input.features.items())
                    },
                },
                "label": {
                    "defect_present": example.label.defect_present,
                    "source": example.label.source.value,
                    "observed_at": example.label.observed_at,
                    "source_reference": example.label.source_reference,
                    "defect_family": example.label.defect_family,
                },
            }
            for example in dataset.examples
        ],
    }


def serialize_m3_dataset(dataset: M3Dataset) -> bytes:
    """Return deterministic, digest-bound bytes for one M3 DatasetVersion."""
    payload = _dataset_payload(dataset)
    envelope = {
        "schema": _SCHEMA,
        "dataset_sha256": hashlib.sha256(_canonical(payload)).hexdigest(),
        "dataset": payload,
    }
    return _canonical(envelope)


def _from_payload(payload: Mapping[str, Any]) -> M3Dataset:
    _keys(
        payload,
        {
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
            "defect_taxonomy_version",
            "split_manifest",
            "examples",
        },
        "dataset",
    )
    raw_split = _keys(
        payload["split_manifest"],
        {
            "split_id",
            "version",
            "assignments",
            "prevalence_profiles",
            "manifest_sha256",
            "frozen",
        },
        "SplitManifest",
    )
    assignments = raw_split["assignments"]
    profiles = raw_split["prevalence_profiles"]
    if not isinstance(assignments, dict) or not isinstance(profiles, dict):
        raise M3DatasetArtifactError("SplitManifest mappings are invalid")
    split = M3SplitManifest(
        split_id=raw_split["split_id"],
        version=raw_split["version"],
        assignments={key: M3Partition(value) for key, value in assignments.items()},
        prevalence_profiles={
            M3Partition(key): M3PrevalenceProfile(value)
            for key, value in profiles.items()
        },
        manifest_sha256=raw_split["manifest_sha256"],
        frozen=raw_split["frozen"],
    )
    raw_examples = payload["examples"]
    if not isinstance(raw_examples, list):
        raise M3DatasetArtifactError("examples must be an array")
    examples: list[M3Example] = []
    for index, raw in enumerate(raw_examples):
        row = _keys(raw, {"input", "label"}, f"example[{index}]")
        raw_input = _keys(
            row["input"],
            {
                "sample_id",
                "component_id",
                "component_revision",
                "simulation_run_id",
                "world_id",
                "input_revision",
                "prediction_time",
                "feature_cutoff_time",
                "simulation_time_unit",
                "context",
                "features",
            },
            f"example[{index}].input",
        )
        raw_context = _keys(
            raw_input["context"],
            {
                "route_family",
                "process_family",
                "machine_id",
                "recipe_version",
                "load_regime",
                "observed_at",
            },
            f"example[{index}].context",
        )
        raw_features = raw_input["features"]
        if not isinstance(raw_features, dict):
            raise M3DatasetArtifactError(f"example[{index}].features must be an object")
        features: dict[str, M3Feature] = {}
        for name, raw_feature in raw_features.items():
            feature = _keys(
                raw_feature,
                {
                    "value",
                    "observed_at",
                    "origin",
                    "source_reference",
                    "derivation_lineage",
                    "source_model_version",
                },
                f"example[{index}].features.{name}",
            )
            lineage = feature["derivation_lineage"]
            if not isinstance(lineage, list):
                raise M3DatasetArtifactError("derivation_lineage must be an array")
            features[name] = M3Feature(
                value=feature["value"],
                observed_at=feature["observed_at"],
                origin=feature["origin"],
                source_reference=feature["source_reference"],
                derivation_lineage=tuple(lineage),
                source_model_version=feature["source_model_version"],
            )
        input_data = M3Input(
            sample_id=raw_input["sample_id"],
            component_id=raw_input["component_id"],
            component_revision=raw_input["component_revision"],
            simulation_run_id=raw_input["simulation_run_id"],
            world_id=raw_input["world_id"],
            input_revision=raw_input["input_revision"],
            prediction_time=raw_input["prediction_time"],
            feature_cutoff_time=raw_input["feature_cutoff_time"],
            simulation_time_unit=raw_input["simulation_time_unit"],
            context=M3Context(**raw_context),
            features=features,
        )
        raw_label = _keys(
            row["label"],
            {
                "defect_present",
                "source",
                "observed_at",
                "source_reference",
                "defect_family",
            },
            f"example[{index}].label",
        )
        examples.append(M3Example(input_data, M3Label(**raw_label)))
    return M3Dataset(
        dataset_version=payload["dataset_version"],
        feature_set_version=payload["feature_set_version"],
        label_definition_version=payload["label_definition_version"],
        defect_taxonomy_version=payload["defect_taxonomy_version"],
        split_manifest=split,
        examples=tuple(examples),
    )


def load_m3_dataset_artifact(data: bytes) -> tuple[M3Dataset, str]:
    """Validate a canonical, content-addressed DatasetVersion artifact."""
    try:
        envelope = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise M3DatasetArtifactError("M3 dataset artifact is not valid JSON") from error
    raw = _keys(envelope, {"schema", "dataset_sha256", "dataset"}, "envelope")
    if raw["schema"] != _SCHEMA:
        raise M3DatasetArtifactError("unsupported M3 dataset artifact schema")
    payload = _keys(
        raw["dataset"],
        {
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
            "defect_taxonomy_version",
            "split_manifest",
            "examples",
        },
        "dataset",
    )
    digest = hashlib.sha256(_canonical(payload)).hexdigest()
    if raw["dataset_sha256"] != digest:
        raise M3DatasetArtifactError("M3 dataset artifact digest mismatch")
    if _canonical(envelope) != data:
        raise M3DatasetArtifactError("M3 dataset artifact is not canonical")
    try:
        return _from_payload(payload), digest
    except (KeyError, TypeError, ValueError) as error:
        raise M3DatasetArtifactError(
            f"M3 dataset artifact is invalid: {error}"
        ) from error


def load_m3_dataset_file(path: Path) -> tuple[M3Dataset, str]:
    """Read one bounded local DatasetVersion artifact without rewriting it."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise M3DatasetArtifactError("M3 dataset artifact is unavailable") from error
    if not data or len(data) > 100_000_000:
        raise M3DatasetArtifactError("M3 dataset artifact exceeds size bounds")
    return load_m3_dataset_artifact(data)


def write_m3_dataset_file(path: Path, dataset: M3Dataset) -> str:
    """Create an immutable local DatasetVersion artifact; existing paths fail."""
    data = serialize_m3_dataset(dataset)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
    except FileExistsError as error:
        raise M3DatasetArtifactError(
            "refusing to overwrite an M3 dataset artifact"
        ) from error
    return hashlib.sha256(_canonical(_dataset_payload(dataset))).hexdigest()
