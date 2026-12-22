"""Offline M3 pre-inspection defect-risk modeling with explicit label lineage.

This module estimates the probability that a serialized component will have a
material defect recorded at its next inspection. Predictions remain
informational; only offline labels may use simulator Oracle/generated truth.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any, TypedDict

from .partition_protocol import calibration_binding, split_protocol_version

M3_TARGET = "defect_present_at_next_inspection"


class M3DataError(ValueError):
    """An M3 input, label, DatasetVersion, or split is invalid."""


class M3TrainingError(ValueError):
    """An M3 baseline cannot be fitted or evaluated from its declared data."""


class M3FinalPartitionDenied(M3DataError):
    """The frozen FINAL partition is sealed from this training API."""


class M3Partition(StrEnum):
    TRAIN = "TRAIN"
    VALIDATION = "VALIDATION"
    CAL = "CAL"
    TEST = "TEST"
    FINAL = "FINAL"


class M3PrevalenceProfile(StrEnum):
    REPRESENTATIVE = "REPRESENTATIVE"
    BALANCED = "BALANCED"
    OVERSAMPLED = "OVERSAMPLED"
    FIXTURE_ONLY = "FIXTURE_ONLY"
    UNKNOWN = "UNKNOWN"


class M3FeatureOrigin(StrEnum):
    OBSERVED_OPERATIONAL = "OBSERVED_OPERATIONAL"
    DERIVED_OBSERVED = "DERIVED_OBSERVED"
    HISTORICAL_INSPECTION = "HISTORICAL_INSPECTION"
    UPSTREAM_M1_OOF = "UPSTREAM_M1_OOF"
    UPSTREAM_M1_FROZEN = "UPSTREAM_M1_FROZEN"
    ORACLE_ONLY = "ORACLE_ONLY"
    SCENARIO_ID = "SCENARIO_ID"
    UPCOMING_INSPECTION_RESULT = "UPCOMING_INSPECTION_RESULT"
    UPCOMING_DEFECT_DETECTED = "UPCOMING_DEFECT_DETECTED"
    UPCOMING_VISION_CLASSIFICATION = "UPCOMING_VISION_CLASSIFICATION"
    UPCOMING_VISION_SEGMENTATION = "UPCOMING_VISION_SEGMENTATION"
    UPCOMING_IMAGE_EMBEDDING = "UPCOMING_IMAGE_EMBEDDING"
    FUTURE_VISION_RESULT = "FUTURE_VISION_RESULT"


class M3LabelSource(StrEnum):
    SIMULATOR_ORACLE = "SIMULATOR_ORACLE"
    GENERATED_ARTIFACT_TRUTH = "GENERATED_ARTIFACT_TRUTH"
    CENSORED = "CENSORED"


class M3Algorithm(StrEnum):
    ROUTE_PRIOR = "B0_GLOBAL_ROUTE_DEFECT_PRIOR"
    MACHINE_RECIPE_PRIOR = "B1_HISTORICAL_MACHINE_RECIPE_RISK"
    LOGISTIC_REGRESSION = "B2_LOGISTIC_REGRESSION"
    GRADIENT_BOOSTED_TREES = "B3_GRADIENT_BOOSTED_TREES"


class _M3Lineage(TypedDict):
    dataset_version: str
    feature_set_version: str
    label_definition_version: str
    defect_taxonomy_version: str
    split_manifest_sha256: str
    simulation_time_unit: str
    training_cutoff_time: int


_FORBIDDEN_FEATURE_ORIGINS = {
    M3FeatureOrigin.ORACLE_ONLY,
    M3FeatureOrigin.SCENARIO_ID,
    M3FeatureOrigin.UPCOMING_INSPECTION_RESULT,
    M3FeatureOrigin.UPCOMING_DEFECT_DETECTED,
    M3FeatureOrigin.UPCOMING_VISION_CLASSIFICATION,
    M3FeatureOrigin.UPCOMING_VISION_SEGMENTATION,
    M3FeatureOrigin.UPCOMING_IMAGE_EMBEDDING,
    M3FeatureOrigin.FUTURE_VISION_RESULT,
}


def _nonempty(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise M3DataError(f"{name} must be non-empty")


def _tick(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise M3DataError(f"{name} must be a non-negative simulation tick")


def _finite(value: float, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(float(value))
    ):
        raise M3DataError(f"{name} must be a finite number")
    return float(value)


def _probability(value: float, name: str) -> float:
    numeric = _finite(value, name)
    if not 0.0 <= numeric <= 1.0:
        raise M3DataError(f"{name} must be between zero and one")
    return numeric


@dataclass(frozen=True, slots=True)
class M3Feature:
    """Numeric pre-inspection feature with point-in-time and source lineage."""

    value: float
    observed_at: int
    origin: M3FeatureOrigin
    source_reference: str
    derivation_lineage: tuple[str, ...] = ()
    source_model_version: str | None = None

    def __post_init__(self) -> None:
        try:
            origin = M3FeatureOrigin(self.origin)
        except ValueError as exc:
            raise M3DataError(f"unknown M3 feature origin: {self.origin}") from exc
        object.__setattr__(self, "origin", origin)
        object.__setattr__(self, "derivation_lineage", tuple(self.derivation_lineage))
        _finite(self.value, "feature value")
        _tick(self.observed_at, "feature observed_at")
        _nonempty(self.source_reference, "feature source_reference")
        if origin in _FORBIDDEN_FEATURE_ORIGINS:
            raise M3DataError(
                "Oracle, scenario identity, and upcoming inspection/Vision data "
                "cannot be M3 features"
            )
        if origin is M3FeatureOrigin.DERIVED_OBSERVED and not self.derivation_lineage:
            raise M3DataError("derived M3 features require derivation lineage")
        if any(
            not isinstance(item, str) or not item.strip()
            for item in self.derivation_lineage
        ):
            raise M3DataError("derivation lineage entries must be non-empty strings")
        upstream_m1 = {
            M3FeatureOrigin.UPSTREAM_M1_OOF,
            M3FeatureOrigin.UPSTREAM_M1_FROZEN,
        }
        if origin in upstream_m1 and not (self.source_model_version or "").strip():
            raise M3DataError("upstream M1 features require a frozen model version")
        if origin not in upstream_m1 and self.source_model_version is not None:
            raise M3DataError(
                "source_model_version is only valid for upstream M1 features"
            )


@dataclass(frozen=True, slots=True)
class M3Context:
    """Observable route and equipment context known at prediction time."""

    route_family: str
    process_family: str
    machine_id: str
    recipe_version: str
    load_regime: str
    observed_at: int

    def __post_init__(self) -> None:
        for name in (
            "route_family",
            "process_family",
            "machine_id",
            "recipe_version",
            "load_regime",
        ):
            _nonempty(getattr(self, name), name)
        _tick(self.observed_at, "context observed_at")


@dataclass(frozen=True, slots=True)
class M3Input:
    """Inference-only input; it deliberately contains no inspection label."""

    sample_id: str
    component_id: str
    component_revision: str
    simulation_run_id: str
    world_id: str
    input_revision: str
    prediction_time: int
    feature_cutoff_time: int
    simulation_time_unit: str
    context: M3Context
    features: Mapping[str, M3Feature]

    def __post_init__(self) -> None:
        for name in (
            "sample_id",
            "component_id",
            "component_revision",
            "simulation_run_id",
            "world_id",
            "input_revision",
            "simulation_time_unit",
        ):
            _nonempty(getattr(self, name), name)
        _tick(self.prediction_time, "prediction_time")
        _tick(self.feature_cutoff_time, "feature_cutoff_time")
        if self.feature_cutoff_time > self.prediction_time:
            raise M3DataError("feature cutoff cannot be newer than prediction time")
        if self.context.observed_at > self.feature_cutoff_time:
            raise M3DataError(
                "route/equipment context is newer than the feature cutoff"
            )
        normalized = dict(self.features)
        if not normalized:
            raise M3DataError("M3Input requires at least one pre-inspection feature")
        if any(not isinstance(name, str) or not name.strip() for name in normalized):
            raise M3DataError("feature names must be non-empty strings")
        if any(not isinstance(value, M3Feature) for value in normalized.values()):
            raise M3DataError("features must contain typed M3Feature values")
        if any(
            value.observed_at > self.feature_cutoff_time
            for value in normalized.values()
        ):
            raise M3DataError("an M3 feature is newer than the feature cutoff")
        object.__setattr__(self, "features", MappingProxyType(normalized))

    @property
    def split_group_id(self) -> str:
        """Keep every sample for one immutable serialized component together."""

        return self.component_id


@dataclass(frozen=True, slots=True)
class M3Label:
    """Offline next-inspection label and immutable provenance reference."""

    defect_present: bool | None
    source: M3LabelSource
    observed_at: int | None
    source_reference: str | None
    defect_family: str | None = None

    def __post_init__(self) -> None:
        try:
            source = M3LabelSource(self.source)
        except ValueError as exc:
            raise M3DataError(f"unknown M3 label source: {self.source}") from exc
        object.__setattr__(self, "source", source)
        if self.defect_present is not None and not isinstance(
            self.defect_present, bool
        ):
            raise M3DataError("defect_present label must be boolean or censored")
        if self.defect_present is None:
            if source is not M3LabelSource.CENSORED:
                raise M3DataError("censored M3 labels require CENSORED source")
            if self.observed_at is not None or self.source_reference is not None:
                raise M3DataError(
                    "censored labels cannot claim an inspection observation"
                )
            if self.defect_family is not None:
                raise M3DataError("censored labels cannot claim a defect family")
            return
        if source is M3LabelSource.CENSORED:
            raise M3DataError("observed M3 labels cannot use CENSORED source")
        if self.observed_at is None:
            raise M3DataError("observed M3 labels require an inspection time")
        _tick(self.observed_at, "label observed_at")
        if not self.source_reference or not self.source_reference.strip():
            raise M3DataError("observed M3 labels require a truth source reference")
        if self.defect_present and not (self.defect_family or "").strip():
            raise M3DataError("positive M3 labels require a defect family")
        if not self.defect_present and self.defect_family is not None:
            raise M3DataError("negative M3 labels cannot claim a defect family")


@dataclass(frozen=True, slots=True)
class M3Example:
    """Offline training/evaluation row, separate from the inference input type."""

    input: M3Input
    label: M3Label

    def __post_init__(self) -> None:
        if self.label.defect_present is not None:
            assert self.label.observed_at is not None
            if self.label.observed_at <= self.input.prediction_time:
                raise M3DataError(
                    "next-inspection label must occur after prediction time"
                )


def _split_digest(
    assignments: Mapping[str, M3Partition],
    prevalence_profiles: Mapping[M3Partition, M3PrevalenceProfile],
) -> str:
    payload = {
        "assignments": {key: assignments[key].value for key in sorted(assignments)},
        "prevalence_profiles": {
            partition.value: prevalence_profiles[partition].value
            for partition in sorted(prevalence_profiles, key=lambda item: item.value)
        },
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class M3SplitManifest:
    split_id: str
    version: str
    assignments: Mapping[str, M3Partition]
    prevalence_profiles: Mapping[M3Partition, M3PrevalenceProfile]
    manifest_sha256: str
    frozen: bool

    @classmethod
    def build(
        cls,
        split_id: str,
        version: str,
        assignments: Mapping[str, M3Partition],
        prevalence_profiles: Mapping[M3Partition, M3PrevalenceProfile],
    ) -> M3SplitManifest:
        normalized = {key: M3Partition(value) for key, value in assignments.items()}
        profiles = {
            M3Partition(key): M3PrevalenceProfile(value)
            for key, value in prevalence_profiles.items()
        }
        return cls(
            split_id,
            version,
            normalized,
            profiles,
            _split_digest(normalized, profiles),
            True,
        )

    def __post_init__(self) -> None:
        _nonempty(self.split_id, "split_id")
        _nonempty(self.version, "split version")
        if not self.frozen:
            raise M3DataError("M3 requires a frozen SplitManifest")
        assignments = {
            key: M3Partition(value) for key, value in self.assignments.items()
        }
        profiles = {
            M3Partition(key): M3PrevalenceProfile(value)
            for key, value in self.prevalence_profiles.items()
        }
        if not assignments or any(not key.strip() for key in assignments):
            raise M3DataError("SplitManifest requires non-empty component assignments")
        if self.version == "2" and {"TRAIN", "VALIDATION", "CAL", "TEST"} - {
            p.value for p in assignments.values()
        }:
            raise M3DataError(
                "SplitManifest v2 requires disjoint TRAIN, VALIDATION, CAL, and TEST groups"
            )
        expected_profiles = set(M3Partition)
        if split_protocol_version(self.version) == "1":
            expected_profiles.remove(M3Partition.CAL)
        if set(profiles) != expected_profiles:
            raise M3DataError(
                "SplitManifest requires an explicit prevalence profile per partition"
            )
        if self.manifest_sha256 != _split_digest(assignments, profiles):
            raise M3DataError("SplitManifest digest does not match its content")
        object.__setattr__(self, "assignments", MappingProxyType(assignments))
        object.__setattr__(self, "prevalence_profiles", MappingProxyType(profiles))


@dataclass(frozen=True, slots=True)
class M3Dataset:
    dataset_version: str
    feature_set_version: str
    label_definition_version: str
    defect_taxonomy_version: str
    split_manifest: M3SplitManifest
    examples: tuple[M3Example, ...]

    def __post_init__(self) -> None:
        for name in (
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
            "defect_taxonomy_version",
        ):
            _nonempty(getattr(self, name), name)
        examples = tuple(self.examples)
        if not examples or any(not isinstance(item, M3Example) for item in examples):
            raise M3DataError("M3Dataset requires typed examples")
        if len({item.input.sample_id for item in examples}) != len(examples):
            raise M3DataError("sample IDs must be unique within a DatasetVersion")
        if len({item.input.simulation_time_unit for item in examples}) != 1:
            raise M3DataError(
                "simulation time units must be uniform within a DatasetVersion"
            )
        groups = {item.input.split_group_id for item in examples}
        if not groups.issubset(self.split_manifest.assignments):
            raise M3DataError(
                "serialized component is absent from the frozen SplitManifest"
            )
        feature_names = tuple(sorted(examples[0].input.features))
        if any(
            tuple(sorted(item.input.features)) != feature_names for item in examples[1:]
        ):
            raise M3DataError("feature schemas differ within a DatasetVersion")
        object.__setattr__(self, "examples", examples)

    def rows(self, partition: M3Partition) -> tuple[M3Example, ...]:
        partition = M3Partition(partition)
        if partition is M3Partition.FINAL:
            raise M3FinalPartitionDenied("FINAL partition is sealed")
        return tuple(
            item
            for item in self.examples
            if self.split_manifest.assignments[item.input.split_group_id] is partition
        )

    def labeled_rows(
        self, partition: M3Partition
    ) -> tuple[tuple[M3Example, bool], ...]:
        return tuple(
            (item, item.label.defect_present)
            for item in self.rows(partition)
            if item.label.defect_present is not None
        )

    def feature_names(self) -> tuple[str, ...]:
        return tuple(sorted(self.examples[0].input.features))

    def prevalence_profile(self, partition: M3Partition) -> M3PrevalenceProfile:
        return self.split_manifest.prevalence_profiles[M3Partition(partition)]


@dataclass(frozen=True, slots=True)
class M3TreeNode:
    """A deterministic regression-tree node used by the B3 booster."""

    value: float | None = None
    feature_name: str | None = None
    threshold: float | None = None
    left: M3TreeNode | None = None
    right: M3TreeNode | None = None

    def __post_init__(self) -> None:
        if self.value is not None:
            _finite(self.value, "tree leaf value")
            if any(
                item is not None
                for item in (self.feature_name, self.threshold, self.left, self.right)
            ):
                raise M3TrainingError("tree leaf cannot contain split fields")
            return
        if (
            not self.feature_name
            or self.threshold is None
            or self.left is None
            or self.right is None
        ):
            raise M3TrainingError(
                "tree split requires a feature, threshold and two branches"
            )
        _finite(self.threshold, "tree threshold")


@dataclass(frozen=True, slots=True)
class M3Estimator:
    algorithm: M3Algorithm
    dataset_version: str
    feature_set_version: str
    label_definition_version: str
    defect_taxonomy_version: str
    split_manifest_sha256: str
    simulation_time_unit: str
    training_cutoff_time: int
    feature_names: tuple[str, ...] = ()
    means: tuple[float, ...] = ()
    scales: tuple[float, ...] = ()
    coefficients: tuple[float, ...] = ()
    global_prior: float | None = None
    route_priors: Mapping[str, float] | None = None
    machine_recipe_priors: Mapping[tuple[str, str], float] | None = None
    base_logit: float | None = None
    trees: tuple[M3TreeNode, ...] = ()
    algorithm_config: Mapping[str, str | int | float | bool] | None = None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "algorithm", M3Algorithm(self.algorithm))
        except ValueError as exc:
            raise M3TrainingError(f"unknown M3 algorithm: {self.algorithm}") from exc
        for name in (
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
            "defect_taxonomy_version",
            "simulation_time_unit",
        ):
            _nonempty(getattr(self, name), name)
        _tick(self.training_cutoff_time, "training_cutoff_time")
        if len(self.split_manifest_sha256) != 64 or any(
            value not in "0123456789abcdef" for value in self.split_manifest_sha256
        ):
            raise M3TrainingError("estimator requires SplitManifest SHA-256 lineage")
        for name in (
            "feature_names",
            "means",
            "scales",
            "coefficients",
            "trees",
        ):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if any(not name.strip() for name in self.feature_names):
            raise M3TrainingError("estimator feature names must be non-empty")
        if any(
            not math.isfinite(value)
            for value in (*self.means, *self.scales, *self.coefficients)
        ):
            raise M3TrainingError("estimator parameters must be finite")
        if any(scale <= 0 for scale in self.scales):
            raise M3TrainingError("estimator feature scales must be positive")
        if self.global_prior is not None:
            _probability(self.global_prior, "global prior")
        if self.route_priors is not None:
            object.__setattr__(
                self, "route_priors", MappingProxyType(dict(self.route_priors))
            )
            for value in self.route_priors.values():
                _probability(value, "route prior")
        if self.machine_recipe_priors is not None:
            object.__setattr__(
                self,
                "machine_recipe_priors",
                MappingProxyType(dict(self.machine_recipe_priors)),
            )
            for value in self.machine_recipe_priors.values():
                _probability(value, "machine/recipe prior")
        if self.base_logit is not None:
            _finite(self.base_logit, "base logit")
        if self.algorithm_config is not None:
            config = dict(self.algorithm_config)
            for name, value in config.items():
                _nonempty(name, "algorithm config key")
                if not isinstance(value, str | int | float | bool):
                    raise M3TrainingError("algorithm config values must be scalar")
                if isinstance(value, float) and not math.isfinite(value):
                    raise M3TrainingError("algorithm config values must be finite")
            object.__setattr__(self, "algorithm_config", MappingProxyType(config))
        if self.algorithm is M3Algorithm.LOGISTIC_REGRESSION and (
            len(self.means) != len(self.feature_names)
            or len(self.scales) != len(self.feature_names)
            or len(self.coefficients) != len(self.feature_names) + 1
        ):
            raise M3TrainingError("B2 logistic parameter dimensions are inconsistent")
        if (
            self.algorithm is M3Algorithm.GRADIENT_BOOSTED_TREES
            and self.base_logit is None
        ):
            raise M3TrainingError("B3 gradient-boosted estimator requires a base logit")

    def raw_score(self, item: M3Input) -> float:
        if item.simulation_time_unit != self.simulation_time_unit:
            raise M3DataError("input simulation time unit differs from model time unit")
        if item.prediction_time <= self.training_cutoff_time:
            raise M3DataError(
                "prediction time must be later than the training label cutoff"
            )
        if tuple(sorted(item.features)) != tuple(sorted(self.feature_names)):
            raise M3DataError(
                "input feature schema differs from model FeatureSetVersion"
            )
        if self.algorithm is M3Algorithm.ROUTE_PRIOR:
            if self.global_prior is None or self.route_priors is None:
                raise M3TrainingError("B0 route prior is not fitted")
            score = self.route_priors.get(item.context.route_family, self.global_prior)
        elif self.algorithm is M3Algorithm.MACHINE_RECIPE_PRIOR:
            if self.global_prior is None or self.machine_recipe_priors is None:
                raise M3TrainingError("B1 machine/recipe prior is not fitted")
            score = self.machine_recipe_priors.get(
                (item.context.machine_id, item.context.recipe_version),
                self.global_prior,
            )
        elif self.algorithm is M3Algorithm.LOGISTIC_REGRESSION:
            linear = self.coefficients[0]
            for name, mean, scale, weight in zip(
                self.feature_names,
                self.means,
                self.scales,
                self.coefficients[1:],
                strict=True,
            ):
                linear += weight * ((item.features[name].value - mean) / scale)
            score = _sigmoid(linear)
        else:
            assert self.base_logit is not None
            logit = self.base_logit
            for tree in self.trees:
                logit += float(
                    (self.algorithm_config or {}).get("learning_rate", 0.1)
                ) * _tree_value(tree, item)
            score = _sigmoid(logit)
        return _probability(score, "raw M3 score")


def _lineage(dataset: M3Dataset) -> _M3Lineage:
    training_rows = _labeled_training_rows(dataset)
    training_times = [
        item.label.observed_at
        for item, _ in training_rows
        if item.label.observed_at is not None
    ]
    if not training_times:
        raise M3TrainingError("M3 training requires observed TRAIN labels")
    return {
        "dataset_version": dataset.dataset_version,
        "feature_set_version": dataset.feature_set_version,
        "label_definition_version": dataset.label_definition_version,
        "defect_taxonomy_version": dataset.defect_taxonomy_version,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
        "simulation_time_unit": dataset.examples[0].input.simulation_time_unit,
        "training_cutoff_time": max(training_times),
    }


def _labeled_training_rows(dataset: M3Dataset) -> tuple[tuple[M3Example, bool], ...]:
    rows = dataset.labeled_rows(M3Partition.TRAIN)
    if not rows:
        raise M3TrainingError("M3 training requires observed TRAIN labels")
    if len({label for _, label in rows}) < 2:
        raise M3TrainingError("M3 training requires positive and negative TRAIN labels")
    return rows


def fit_route_prior(dataset: M3Dataset) -> M3Estimator:
    """B0: global and process-route-family defect priors from TRAIN only."""

    rows = _labeled_training_rows(dataset)
    grouped: dict[str, list[bool]] = {}
    labels: list[bool] = []
    for item, label in rows:
        grouped.setdefault(item.input.context.route_family, []).append(label)
        labels.append(label)
    rates = {key: sum(values) / len(values) for key, values in grouped.items()}
    return M3Estimator(
        algorithm=M3Algorithm.ROUTE_PRIOR,
        **_lineage(dataset),
        feature_names=dataset.feature_names(),
        global_prior=sum(labels) / len(labels),
        route_priors=rates,
        algorithm_config={"fit_partition": M3Partition.TRAIN.value},
    )


def fit_machine_recipe_prior(dataset: M3Dataset) -> M3Estimator:
    """B1: historical machine/recipe defect rates, restricted to TRAIN labels."""

    rows = _labeled_training_rows(dataset)
    grouped: dict[tuple[str, str], list[bool]] = {}
    labels: list[bool] = []
    for item, label in rows:
        key = (item.input.context.machine_id, item.input.context.recipe_version)
        grouped.setdefault(key, []).append(label)
        labels.append(label)
    rates = {key: sum(values) / len(values) for key, values in grouped.items()}
    return M3Estimator(
        algorithm=M3Algorithm.MACHINE_RECIPE_PRIOR,
        **_lineage(dataset),
        feature_names=dataset.feature_names(),
        global_prior=sum(labels) / len(labels),
        machine_recipe_priors=rates,
        algorithm_config={"fit_partition": M3Partition.TRAIN.value},
    )


def _standardized_training(
    dataset: M3Dataset, names: tuple[str, ...]
) -> tuple[list[list[float]], list[float], list[float], list[bool]]:
    if not names or len(set(names)) != len(names):
        raise M3TrainingError("M3 feature list must be unique and non-empty")
    if any(name not in dataset.feature_names() for name in names):
        raise M3TrainingError(
            "M3 feature is absent from the declared FeatureSetVersion"
        )
    rows = _labeled_training_rows(dataset)
    vectors = [[item.input.features[name].value for name in names] for item, _ in rows]
    labels = [float(label) for _, label in rows]
    means = [
        sum(row[index] for row in vectors) / len(vectors) for index in range(len(names))
    ]
    scales = []
    for index, mean in enumerate(means):
        variance = sum((row[index] - mean) ** 2 for row in vectors) / len(vectors)
        scales.append(math.sqrt(variance) if variance > 1e-24 else 1.0)
    standardized = [
        [(row[index] - means[index]) / scales[index] for index in range(len(names))]
        for row in vectors
    ]
    return standardized, means, scales, [bool(value) for value in labels]


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-min(value, 709.0)))
    exp_value = math.exp(max(value, -709.0))
    return exp_value / (1.0 + exp_value)


def fit_logistic_regression(
    dataset: M3Dataset,
    feature_names: Sequence[str],
    *,
    l2_penalty: float = 1.0,
    iterations: int = 600,
    learning_rate: float = 0.1,
    class_weight: str = "balanced",
) -> M3Estimator:
    """B2: deterministic, class-weighted logistic baseline fitted on TRAIN."""

    if isinstance(l2_penalty, bool) or not math.isfinite(l2_penalty) or l2_penalty < 0:
        raise M3TrainingError("l2_penalty must be finite and non-negative")
    if type(iterations) is not int or not 1 <= iterations <= 10000:
        raise M3TrainingError("iterations must be in 1..10000")
    if not math.isfinite(learning_rate) or not 0 < learning_rate <= 1:
        raise M3TrainingError("learning_rate must be in (0, 1]")
    if class_weight not in {"balanced", "none"}:
        raise M3TrainingError("class_weight must be balanced or none")
    names = tuple(feature_names)
    vectors, means, scales, labels = _standardized_training(dataset, names)
    positives = sum(labels)
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        raise M3TrainingError("B2 logistic regression requires both classes")
    weights = [
        (len(labels) / (2 * positives) if label else len(labels) / (2 * negatives))
        if class_weight == "balanced"
        else 1.0
        for label in labels
    ]
    coefficients = [0.0] * (len(names) + 1)
    for _ in range(iterations):
        gradient = [0.0] * len(coefficients)
        for row, label, weight in zip(vectors, labels, weights, strict=True):
            probability = _sigmoid(
                coefficients[0]
                + sum(
                    coefficients[index + 1] * value for index, value in enumerate(row)
                )
            )
            error = (probability - float(label)) * weight
            gradient[0] += error
            for index, value in enumerate(row):
                gradient[index + 1] += error * value
        divisor = sum(weights)
        gradient[0] /= divisor
        for index in range(1, len(gradient)):
            gradient[index] = (
                gradient[index] / divisor + l2_penalty * coefficients[index] / divisor
            )
        coefficients = [
            value - learning_rate * update
            for value, update in zip(coefficients, gradient, strict=True)
        ]
    return M3Estimator(
        algorithm=M3Algorithm.LOGISTIC_REGRESSION,
        **_lineage(dataset),
        feature_names=names,
        means=tuple(means),
        scales=tuple(scales),
        coefficients=tuple(coefficients),
        algorithm_config={
            "fit_partition": M3Partition.TRAIN.value,
            "l2_penalty": float(l2_penalty),
            "iterations": iterations,
            "learning_rate": float(learning_rate),
            "class_weight": class_weight,
        },
    )


def _fit_tree(
    rows: list[tuple[M3Input, float]],
    names: tuple[str, ...],
    *,
    depth: int,
    max_depth: int,
    min_leaf: int,
) -> M3TreeNode:
    values = [residual for _, residual in rows]
    leaf_value = sum(values) / len(values)
    if depth >= max_depth or len(rows) < 2 * min_leaf:
        return M3TreeNode(value=leaf_value)
    parent_error = sum((value - leaf_value) ** 2 for value in values)
    best: (
        tuple[
            float, str, float, list[tuple[M3Input, float]], list[tuple[M3Input, float]]
        ]
        | None
    ) = None
    for name in names:
        ordered = sorted(
            ((item.features[name].value, residual, item) for item, residual in rows),
            key=lambda entry: (entry[0], entry[2].sample_id),
        )
        for split in range(min_leaf, len(ordered) - min_leaf + 1):
            left_value, right_value = ordered[split - 1][0], ordered[split][0]
            if left_value == right_value:
                continue
            threshold = left_value + (right_value - left_value) / 2
            left_rows = [(item, residual) for _, residual, item in ordered[:split]]
            right_rows = [(item, residual) for _, residual, item in ordered[split:]]
            left_mean = sum(value for _, value in left_rows) / len(left_rows)
            right_mean = sum(value for _, value in right_rows) / len(right_rows)
            error = sum((value - left_mean) ** 2 for _, value in left_rows)
            error += sum((value - right_mean) ** 2 for _, value in right_rows)
            candidate = (error, name, threshold, left_rows, right_rows)
            if best is None or candidate[:3] < best[:3]:
                best = candidate
    if best is None or best[0] >= parent_error - 1e-12:
        return M3TreeNode(value=leaf_value)
    _, name, threshold, left_rows, right_rows = best
    return M3TreeNode(
        feature_name=name,
        threshold=threshold,
        left=_fit_tree(
            left_rows, names, depth=depth + 1, max_depth=max_depth, min_leaf=min_leaf
        ),
        right=_fit_tree(
            right_rows, names, depth=depth + 1, max_depth=max_depth, min_leaf=min_leaf
        ),
    )


def _tree_value(tree: M3TreeNode, item: M3Input) -> float:
    if tree.value is not None:
        return tree.value
    assert tree.feature_name is not None and tree.threshold is not None
    assert tree.left is not None and tree.right is not None
    branch = (
        tree.left
        if item.features[tree.feature_name].value <= tree.threshold
        else tree.right
    )
    return _tree_value(branch, item)


def fit_gradient_boosted_trees(
    dataset: M3Dataset,
    feature_names: Sequence[str],
    *,
    estimators: int = 24,
    learning_rate: float = 0.1,
    max_depth: int = 2,
    min_leaf: int = 2,
    class_weight: str = "balanced",
) -> M3Estimator:
    """B3: deterministic shallow gradient-boosted trees, with TRAIN-only labels."""

    if type(estimators) is not int or not 1 <= estimators <= 500:
        raise M3TrainingError("estimators must be in 1..500")
    if not math.isfinite(learning_rate) or not 0 < learning_rate <= 1:
        raise M3TrainingError("learning_rate must be in (0, 1]")
    if type(max_depth) is not int or not 1 <= max_depth <= 5:
        raise M3TrainingError("max_depth must be in 1..5")
    if type(min_leaf) is not int or min_leaf < 1:
        raise M3TrainingError("min_leaf must be a positive integer")
    if class_weight not in {"balanced", "none"}:
        raise M3TrainingError("class_weight must be balanced or none")
    names = tuple(feature_names)
    if not names or len(set(names)) != len(names):
        raise M3TrainingError("B3 feature list must be unique and non-empty")
    if any(name not in dataset.feature_names() for name in names):
        raise M3TrainingError(
            "B3 feature is absent from the declared FeatureSetVersion"
        )
    rows = _labeled_training_rows(dataset)
    labels = [label for _, label in rows]
    positives = sum(labels)
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        raise M3TrainingError("B3 requires both positive and negative TRAIN labels")
    base_probability = positives / len(labels)
    base_logit = math.log(base_probability / (1.0 - base_probability))
    class_weights = [
        (len(labels) / (2 * positives) if label else len(labels) / (2 * negatives))
        if class_weight == "balanced"
        else 1.0
        for label in labels
    ]
    logits = [base_logit] * len(rows)
    trees: list[M3TreeNode] = []
    inputs = [item.input for item, _ in rows]
    for _ in range(estimators):
        residuals = [
            (float(label) - _sigmoid(logit)) * weight
            for label, logit, weight in zip(labels, logits, class_weights, strict=True)
        ]
        tree_rows = list(zip(inputs, residuals, strict=True))
        tree = _fit_tree(
            tree_rows, names, depth=0, max_depth=max_depth, min_leaf=min_leaf
        )
        trees.append(tree)
        logits = [
            logit + learning_rate * _tree_value(tree, item)
            for logit, item in zip(logits, inputs, strict=True)
        ]
    return M3Estimator(
        algorithm=M3Algorithm.GRADIENT_BOOSTED_TREES,
        **_lineage(dataset),
        feature_names=names,
        base_logit=base_logit,
        trees=tuple(trees),
        algorithm_config={
            "fit_partition": M3Partition.TRAIN.value,
            "estimators": estimators,
            "learning_rate": float(learning_rate),
            "max_depth": max_depth,
            "min_leaf": min_leaf,
            "class_weight": class_weight,
        },
    )


@dataclass(frozen=True, slots=True)
class M3CalibrationBin:
    lower_score: float
    upper_score: float
    probability: float


@dataclass(frozen=True, slots=True)
class M3Calibrator:
    version: str
    coverage_method: str
    bins: tuple[M3CalibrationBin, ...]
    validation_sample_count: int
    validation_cutoff_time: int
    dataset_version: str
    split_manifest_sha256: str
    prevalence_profile: M3PrevalenceProfile
    fit_partition: str = "VALIDATION"
    calibration_protocol_version: str = "legacy-validation-calibration-v1"
    calibration_partition_sha256: str = ""
    calibration_group_count: int = 0

    @classmethod
    def fit(
        cls,
        estimator: M3Estimator,
        dataset: M3Dataset,
        *,
        version: str,
    ) -> M3Calibrator:
        _nonempty(version, "calibration version")
        try:
            binding = calibration_binding(
                dataset.split_manifest.version, dataset.split_manifest.assignments
            )
        except ValueError as exc:
            raise M3TrainingError(str(exc)) from exc
        partition = M3Partition(binding.partition)
        profile = dataset.prevalence_profile(partition)
        if profile not in {
            M3PrevalenceProfile.REPRESENTATIVE,
            M3PrevalenceProfile.FIXTURE_ONLY,
        }:
            raise M3TrainingError(
                "M3 calibration requires declared representative or fixture validation prevalence"
            )
        if estimator.dataset_version != dataset.dataset_version or (
            estimator.split_manifest_sha256 != dataset.split_manifest.manifest_sha256
        ):
            raise M3TrainingError(
                "M3 estimator lineage does not match calibration dataset"
            )
        rows = dataset.labeled_rows(partition)
        if len(rows) < 2 or len({label for _, label in rows}) < 2:
            raise M3TrainingError(
                f"M3 calibration requires both {partition.value} classes"
            )
        validation_times = [
            item.label.observed_at
            for item, _ in rows
            if item.label.observed_at is not None
        ]
        if not validation_times:
            raise M3TrainingError(
                f"M3 calibration requires observed {partition.value} labels"
            )
        pairs = sorted(
            (estimator.raw_score(item.input), int(label), item.input.sample_id)
            for item, label in rows
        )
        blocks: list[list[float]] = []
        for score, label, _ in pairs:
            if blocks and score == blocks[-1][1]:
                blocks[-1][2] += label
                blocks[-1][3] += 1
            else:
                blocks.append([score, score, float(label), 1.0])
            while len(blocks) > 1:
                left, right = blocks[-2], blocks[-1]
                if left[2] / left[3] <= right[2] / right[3]:
                    break
                blocks[-2:] = [
                    [left[0], right[1], left[2] + right[2], left[3] + right[3]]
                ]
        bins = tuple(
            M3CalibrationBin(lower, upper, positives / count)
            for lower, upper, positives, count in blocks
        )
        return cls(
            version=version,
            coverage_method="isotonic_pooled_adjacent_violators",
            bins=bins,
            validation_sample_count=len(rows),
            validation_cutoff_time=max(validation_times),
            dataset_version=dataset.dataset_version,
            split_manifest_sha256=dataset.split_manifest.manifest_sha256,
            prevalence_profile=profile,
            fit_partition=binding.partition,
            calibration_protocol_version=binding.protocol_version,
            calibration_partition_sha256=binding.assignment_sha256,
            calibration_group_count=binding.group_count,
        )

    def apply(self, score: float) -> float:
        score = _probability(score, "raw model score")
        if not self.bins:
            raise M3TrainingError("M3 calibrator has no fitted bins")
        for item in self.bins:
            if score <= item.upper_score:
                return item.probability
        return self.bins[-1].probability


@dataclass(frozen=True, slots=True)
class M3Prediction:
    target: str
    component_id: str
    component_revision: str
    world_id: str
    input_revision: str
    simulation_run_id: str
    prediction_time: int
    horizon: str
    risk_probability: float
    raw_score: float
    model_version: str
    model_package_sha256: str
    feature_set_version: str
    calibration_version: str
    validation_sample_count: int
    authority: str = "INFORMATIONAL_ONLY"

    def __post_init__(self) -> None:
        if self.target != M3_TARGET:
            raise M3DataError("M3 prediction target is not canonical")
        for name in (
            "component_id",
            "component_revision",
            "world_id",
            "input_revision",
            "simulation_run_id",
        ):
            _nonempty(getattr(self, name), name)
        _tick(self.prediction_time, "prediction_time")
        if self.horizon != "next-inspection":
            raise M3DataError("M3 prediction horizon must be next-inspection")
        _probability(self.risk_probability, "risk_probability")
        _probability(self.raw_score, "raw_score")
        _nonempty(self.model_version, "model_version")
        _nonempty(self.model_package_sha256, "model_package_sha256")
        if len(self.model_package_sha256) != 64 or any(
            value not in "0123456789abcdef" for value in self.model_package_sha256
        ):
            raise M3DataError("model_package_sha256 must be a lowercase SHA-256")
        _nonempty(self.feature_set_version, "feature_set_version")
        _nonempty(self.calibration_version, "calibration_version")
        if self.authority != "INFORMATIONAL_ONLY":
            raise M3DataError(
                "M3 prediction cannot carry manufacturing action authority"
            )


@dataclass(frozen=True, slots=True)
class M3Predictor:
    estimator: M3Estimator
    calibrator: M3Calibrator

    def __post_init__(self) -> None:
        if self.estimator.dataset_version != self.calibrator.dataset_version or (
            self.estimator.split_manifest_sha256
            != self.calibrator.split_manifest_sha256
        ):
            raise M3TrainingError("M3 model and calibrator lineage do not match")

    def raw_score(self, item: M3Input) -> float:
        if item.prediction_time <= self.calibrator.validation_cutoff_time:
            raise M3DataError(
                "prediction time must be later than the calibration label cutoff"
            )
        return self.estimator.raw_score(item)

    def predict(
        self,
        item: M3Input,
        *,
        model_version: str,
        model_package_sha256: str,
    ) -> M3Prediction:
        raw = self.raw_score(item)
        return M3Prediction(
            target=M3_TARGET,
            component_id=item.component_id,
            component_revision=item.component_revision,
            world_id=item.world_id,
            input_revision=item.input_revision,
            simulation_run_id=item.simulation_run_id,
            prediction_time=item.prediction_time,
            horizon="next-inspection",
            risk_probability=self.calibrator.apply(raw),
            raw_score=raw,
            model_version=model_version,
            model_package_sha256=model_package_sha256,
            feature_set_version=self.estimator.feature_set_version,
            calibration_version=self.calibrator.version,
            validation_sample_count=self.calibrator.validation_sample_count,
        )


@dataclass(frozen=True, slots=True)
class M3Metrics:
    dataset_version: str
    split_manifest_sha256: str
    algorithm: M3Algorithm
    estimator_sha256: str
    calibrator_sha256: str
    sample_count: int
    positive_count: int
    censored_count: int
    prevalence: float | None
    pr_auc: float | None
    precision_at_budget: float | None
    recall_at_budget: float | None
    specificity_at_budget: float | None
    brier_score: float | None
    log_loss: float | None
    expected_calibration_error: float | None
    risk_lift_at_budget: float | None
    positive_mean_lead_time: float | None
    inspection_budget_fraction: float
    prevalence_profile: M3PrevalenceProfile
    benchmark_eligible: bool
    slices: Mapping[str, Mapping[str, float | int | None]]


def _average_precision(scores: Sequence[float], labels: Sequence[bool]) -> float | None:
    positives = sum(labels)
    if not scores or positives == 0:
        return None
    ordered = sorted(
        zip(scores, labels, strict=True), key=lambda pair: pair[0], reverse=True
    )
    true_positive = false_positive = 0
    previous_recall = area = 0.0
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end][0] == ordered[index][0]:
            end += 1
        group = ordered[index:end]
        true_positive += sum(label for _, label in group)
        false_positive += len(group) - sum(label for _, label in group)
        recall = true_positive / positives
        precision = true_positive / (true_positive + false_positive)
        area += (recall - previous_recall) * precision
        previous_recall = recall
        index = end
    return area


def _ece(
    scores: Sequence[float], labels: Sequence[bool], bins: int = 10
) -> float | None:
    if not scores:
        return None
    total = len(scores)
    error = 0.0
    for index in range(bins):
        lower, upper = index / bins, (index + 1) / bins
        selected = [
            (score, label)
            for score, label in zip(scores, labels, strict=True)
            if (
                lower <= score <= upper if index == bins - 1 else lower <= score < upper
            )
        ]
        if selected:
            confidence = sum(score for score, _ in selected) / len(selected)
            observed = sum(label for _, label in selected) / len(selected)
            error += len(selected) / total * abs(confidence - observed)
    return error


def _metrics_for_rows(
    rows: Sequence[tuple[M3Example, bool, float]], budget_fraction: float
) -> dict[str, float | int | None]:
    if not rows:
        return {
            "sample_count": 0,
            "positive_count": 0,
            "prevalence": None,
            "pr_auc": None,
            "brier_score": None,
            "recall_at_budget": None,
        }
    labels = [label for _, label, _ in rows]
    scores = [score for _, _, score in rows]
    positives = sum(labels)
    count_selected = min(len(rows), max(1, math.ceil(len(rows) * budget_fraction)))
    selected = sorted(
        rows,
        key=lambda row: (-row[2], row[0].input.sample_id),
    )[:count_selected]
    selected_positive = sum(label for _, label, _ in selected)
    selected_negative = len(selected) - selected_positive
    negatives = len(rows) - positives
    prevalence = positives / len(rows)
    precision = selected_positive / len(selected) if selected else None
    recall = selected_positive / positives if positives else None
    specificity = 1.0 - selected_negative / negatives if negatives else None
    brier = sum(
        (score - float(label)) ** 2 for label, score in zip(labels, scores, strict=True)
    ) / len(rows)
    log_loss = -sum(
        float(label) * math.log(max(score, 1e-15))
        + (1.0 - float(label)) * math.log(max(1.0 - score, 1e-15))
        for label, score in zip(labels, scores, strict=True)
    ) / len(rows)
    lead_times = [
        item.label.observed_at - item.input.prediction_time
        for item, label, _ in rows
        if label and item.label.observed_at is not None
    ]
    return {
        "sample_count": len(rows),
        "positive_count": positives,
        "prevalence": prevalence,
        "pr_auc": _average_precision(scores, labels),
        "precision_at_budget": precision,
        "recall_at_budget": recall,
        "specificity_at_budget": specificity,
        "brier_score": brier,
        "log_loss": log_loss,
        "expected_calibration_error": _ece(scores, labels),
        "risk_lift_at_budget": precision / prevalence
        if precision is not None and prevalence
        else None,
        "positive_mean_lead_time": sum(lead_times) / len(lead_times)
        if lead_times
        else None,
    }


def _identity_sha256(payload: dict[str, Any]) -> str:
    serialized = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(serialized.encode()).hexdigest()


def _calibrator_dict(calibrator: M3Calibrator) -> dict[str, Any]:
    result = {
        "version": calibrator.version,
        "method": calibrator.coverage_method,
        "validation_sample_count": calibrator.validation_sample_count,
        "validation_cutoff_time": calibrator.validation_cutoff_time,
        "dataset_version": calibrator.dataset_version,
        "split_manifest_sha256": calibrator.split_manifest_sha256,
        "prevalence_profile": calibrator.prevalence_profile.value,
        "bins": [
            {
                "lower_score": item.lower_score,
                "upper_score": item.upper_score,
                "probability": item.probability,
            }
            for item in calibrator.bins
        ],
    }
    if calibrator.calibration_protocol_version == "disjoint-calibration-v2":
        result.update(
            {
                "fit_partition": calibrator.fit_partition,
                "calibration_protocol_version": calibrator.calibration_protocol_version,
                "calibration_partition_sha256": calibrator.calibration_partition_sha256,
                "calibration_group_count": calibrator.calibration_group_count,
            }
        )
    return result


def evaluate_m3(
    predictor: M3Predictor,
    dataset: M3Dataset,
    *,
    inspection_budget_fraction: float,
) -> M3Metrics:
    """Evaluate calibrated M3 risk on TEST at a declared inspection budget."""

    budget = _probability(inspection_budget_fraction, "inspection_budget_fraction")
    if budget <= 0:
        raise M3TrainingError("inspection_budget_fraction must be in (0, 1]")
    estimator = predictor.estimator
    if estimator.dataset_version != dataset.dataset_version or (
        estimator.split_manifest_sha256 != dataset.split_manifest.manifest_sha256
    ):
        raise M3TrainingError("M3 estimator lineage does not match evaluation dataset")
    test_examples = dataset.rows(M3Partition.TEST)
    if any(
        item.input.prediction_time <= predictor.calibrator.validation_cutoff_time
        for item in test_examples
    ):
        raise M3TrainingError(
            "TEST prediction times must be later than the calibration label cutoff"
        )
    labeled = [item for item in test_examples if item.label.defect_present is not None]
    scored = [
        (
            item,
            bool(item.label.defect_present),
            predictor.calibrator.apply(predictor.raw_score(item.input)),
        )
        for item in labeled
    ]
    aggregate = _metrics_for_rows(scored, budget)
    slices: dict[str, dict[str, float | int | None]] = {}
    slice_dimensions: dict[str, dict[str, list[tuple[M3Example, bool, float]]]] = {
        "machine": {},
        "recipe": {},
        "process_family": {},
        "defect_family": {},
        "load_regime": {},
    }
    for row in scored:
        item, label, _ = row
        dimensions = {
            "machine": item.input.context.machine_id,
            "recipe": item.input.context.recipe_version,
            "process_family": item.input.context.process_family,
            "load_regime": item.input.context.load_regime,
        }
        if item.label.defect_family:
            dimensions["defect_family"] = item.label.defect_family
        for dimension, key in dimensions.items():
            slice_dimensions[dimension].setdefault(key, []).append(row)
    for dimension, groups in slice_dimensions.items():
        for key, values in sorted(groups.items()):
            slices[f"{dimension}:{key}"] = _metrics_for_rows(values, budget)
    profile = dataset.prevalence_profile(M3Partition.TEST)
    validation_profile = dataset.prevalence_profile(M3Partition.VALIDATION)
    benchmark_eligible = (
        profile is M3PrevalenceProfile.REPRESENTATIVE
        and validation_profile is M3PrevalenceProfile.REPRESENTATIVE
        and bool(scored)
    )
    return M3Metrics(
        dataset_version=dataset.dataset_version,
        split_manifest_sha256=dataset.split_manifest.manifest_sha256,
        algorithm=estimator.algorithm,
        estimator_sha256=_identity_sha256(_estimator_dict(estimator)),
        calibrator_sha256=_identity_sha256(_calibrator_dict(predictor.calibrator)),
        sample_count=int(aggregate["sample_count"] or 0),
        positive_count=int(aggregate["positive_count"] or 0),
        censored_count=len(test_examples) - len(labeled),
        prevalence=aggregate.get("prevalence"),
        pr_auc=aggregate.get("pr_auc"),
        precision_at_budget=aggregate.get("precision_at_budget"),
        recall_at_budget=aggregate.get("recall_at_budget"),
        specificity_at_budget=aggregate.get("specificity_at_budget"),
        brier_score=aggregate.get("brier_score"),
        log_loss=aggregate.get("log_loss"),
        expected_calibration_error=aggregate.get("expected_calibration_error"),
        risk_lift_at_budget=aggregate.get("risk_lift_at_budget"),
        positive_mean_lead_time=aggregate.get("positive_mean_lead_time"),
        inspection_budget_fraction=budget,
        prevalence_profile=profile,
        benchmark_eligible=benchmark_eligible,
        slices=MappingProxyType(
            {name: MappingProxyType(values) for name, values in slices.items()}
        ),
    )


def _tree_dict(node: M3TreeNode) -> dict[str, Any]:
    if node.value is not None:
        return {"value": node.value}
    assert node.feature_name is not None and node.threshold is not None
    assert node.left is not None and node.right is not None
    return {
        "feature_name": node.feature_name,
        "threshold": node.threshold,
        "left": _tree_dict(node.left),
        "right": _tree_dict(node.right),
    }


def _estimator_dict(estimator: M3Estimator) -> dict[str, Any]:
    return {
        "algorithm": estimator.algorithm.value,
        "dataset_version": estimator.dataset_version,
        "feature_set_version": estimator.feature_set_version,
        "label_definition_version": estimator.label_definition_version,
        "defect_taxonomy_version": estimator.defect_taxonomy_version,
        "split_manifest_sha256": estimator.split_manifest_sha256,
        "simulation_time_unit": estimator.simulation_time_unit,
        "training_cutoff_time": estimator.training_cutoff_time,
        "feature_names": list(estimator.feature_names),
        "means": list(estimator.means),
        "scales": list(estimator.scales),
        "coefficients": list(estimator.coefficients),
        "global_prior": estimator.global_prior,
        "route_priors": dict(estimator.route_priors or {}),
        "machine_recipe_priors": [
            {
                "machine_id": key[0],
                "recipe_version": key[1],
                "value": value,
            }
            for key, value in sorted((estimator.machine_recipe_priors or {}).items())
        ],
        "base_logit": estimator.base_logit,
        "trees": [_tree_dict(tree) for tree in estimator.trees],
        "algorithm_config": dict(estimator.algorithm_config or {}),
    }


def _estimator_sha256(estimator: M3Estimator) -> str:
    return _identity_sha256(_estimator_dict(estimator))


def _metrics_dict(metrics: M3Metrics) -> dict[str, Any]:
    return {
        "dataset_version": metrics.dataset_version,
        "split_manifest_sha256": metrics.split_manifest_sha256,
        "algorithm": metrics.algorithm.value,
        "estimator_sha256": metrics.estimator_sha256,
        "calibrator_sha256": metrics.calibrator_sha256,
        "sample_count": metrics.sample_count,
        "positive_count": metrics.positive_count,
        "censored_count": metrics.censored_count,
        "prevalence": metrics.prevalence,
        "pr_auc": metrics.pr_auc,
        "precision_at_budget": metrics.precision_at_budget,
        "recall_at_budget": metrics.recall_at_budget,
        "specificity_at_budget": metrics.specificity_at_budget,
        "brier_score": metrics.brier_score,
        "log_loss": metrics.log_loss,
        "expected_calibration_error": metrics.expected_calibration_error,
        "risk_lift_at_budget": metrics.risk_lift_at_budget,
        "positive_mean_lead_time": metrics.positive_mean_lead_time,
        "inspection_budget_fraction": metrics.inspection_budget_fraction,
        "prevalence_profile": metrics.prevalence_profile.value,
        "benchmark_eligible": metrics.benchmark_eligible,
        "slices": {
            name: dict(values) for name, values in sorted(metrics.slices.items())
        },
    }


@dataclass(frozen=True, slots=True)
class M3ModelPackage:
    """Deterministic, lineage-bound M3 ModelPackage; never auto-promoted."""

    model_version: str
    training_run_id: str
    source_revision: str
    runtime_environment: str
    estimator: M3Estimator
    calibrator: M3Calibrator
    evaluation: M3Metrics
    artifact_sha256: str
    _artifact_json: str

    @classmethod
    def build(
        cls,
        *,
        model_version: str,
        training_run_id: str,
        source_revision: str,
        runtime_environment: str,
        predictor: M3Predictor,
        evaluation: M3Metrics,
        dataset: M3Dataset,
    ) -> M3ModelPackage:
        for name, value in (
            ("model_version", model_version),
            ("training_run_id", training_run_id),
            ("runtime_environment", runtime_environment),
        ):
            _nonempty(value, name)
        if len(source_revision) != 40 or any(
            char not in "0123456789abcdef" for char in source_revision
        ):
            raise M3TrainingError("source_revision must be a full Git SHA")
        estimator = predictor.estimator
        calibrator = predictor.calibrator
        if estimator.dataset_version != dataset.dataset_version or (
            estimator.split_manifest_sha256 != dataset.split_manifest.manifest_sha256
        ):
            raise M3TrainingError("M3 ModelPackage dataset/split lineage mismatch")
        if estimator.defect_taxonomy_version != dataset.defect_taxonomy_version:
            raise M3TrainingError("M3 ModelPackage defect taxonomy lineage mismatch")
        if calibrator.dataset_version != dataset.dataset_version or (
            calibrator.split_manifest_sha256 != dataset.split_manifest.manifest_sha256
        ):
            raise M3TrainingError("M3 ModelPackage calibration lineage mismatch")
        if evaluation.dataset_version != dataset.dataset_version or (
            evaluation.split_manifest_sha256 != dataset.split_manifest.manifest_sha256
        ):
            raise M3TrainingError("M3 ModelPackage evaluation lineage mismatch")
        if evaluation.algorithm is not estimator.algorithm or (
            evaluation.estimator_sha256 != _estimator_sha256(estimator)
        ):
            raise M3TrainingError("M3 ModelPackage evaluation estimator mismatch")
        if evaluation.calibrator_sha256 != _identity_sha256(
            _calibrator_dict(calibrator)
        ):
            raise M3TrainingError("M3 ModelPackage evaluation calibrator mismatch")
        artifact = {
            "schema": (
                "m3-model-artifact/v2"
                if calibrator.calibration_protocol_version == "disjoint-calibration-v2"
                else "m3-model-artifact/v1"
            ),
            "target": M3_TARGET,
            "estimator": _estimator_dict(estimator),
            "calibration": _calibrator_dict(calibrator),
            "evaluation": _metrics_dict(evaluation),
            "lineage": {
                "dataset_version": dataset.dataset_version,
                "feature_set_version": dataset.feature_set_version,
                "label_definition_version": dataset.label_definition_version,
                "defect_taxonomy_version": dataset.defect_taxonomy_version,
                "split_id": dataset.split_manifest.split_id,
                "split_version": dataset.split_manifest.version,
                "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
                "source_revision": source_revision,
                "training_run_id": training_run_id,
                "runtime_environment": runtime_environment,
            },
            "promotion_decision": "NOT_MADE_BY_TRAINING_OR_EVALUATION",
            "evaluation_disposition": (
                "BENCHMARK_ELIGIBLE_FOR_REVIEW"
                if evaluation.benchmark_eligible
                else "FIXTURE_OR_NONREPRESENTATIVE_ONLY"
            ),
        }
        artifact_json = json.dumps(
            artifact, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        artifact_sha = hashlib.sha256(artifact_json.encode()).hexdigest()
        return cls(
            model_version=model_version,
            training_run_id=training_run_id,
            source_revision=source_revision,
            runtime_environment=runtime_environment,
            estimator=estimator,
            calibrator=calibrator,
            evaluation=evaluation,
            artifact_sha256=artifact_sha,
            _artifact_json=artifact_json,
        )

    def to_json(self) -> str:
        envelope = {
            "schema": (
                "m3-model-package/v2"
                if json.loads(self._artifact_json)["schema"] == "m3-model-artifact/v2"
                else "m3-model-package/v1"
            ),
            "model_version": self.model_version,
            "artifact_sha256": self.artifact_sha256,
            "artifact": json.loads(self._artifact_json),
        }
        return json.dumps(
            envelope, sort_keys=True, separators=(",", ":"), allow_nan=False
        )


def compare_m3_baselines(
    dataset: M3Dataset,
    *,
    feature_names: Sequence[str],
    calibration_version: str,
    inspection_budget_fraction: float,
) -> Mapping[M3Algorithm, M3Metrics]:
    """Compare B0–B3 without selecting a promoted model or operational threshold."""

    estimators = (
        fit_route_prior(dataset),
        fit_machine_recipe_prior(dataset),
        fit_logistic_regression(dataset, feature_names),
        fit_gradient_boosted_trees(dataset, feature_names),
    )
    results: dict[M3Algorithm, M3Metrics] = {}
    for estimator in estimators:
        calibrator = M3Calibrator.fit(
            estimator,
            dataset,
            version=f"{calibration_version}-{estimator.algorithm.value}",
        )
        results[estimator.algorithm] = evaluate_m3(
            M3Predictor(estimator, calibrator),
            dataset,
            inspection_budget_fraction=inspection_budget_fraction,
        )
    return MappingProxyType(results)
