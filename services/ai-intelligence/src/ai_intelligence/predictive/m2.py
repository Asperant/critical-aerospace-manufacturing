"""M2 remaining-cycle-time and tardiness prediction on simulation time."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TypedDict

from .partition_protocol import calibration_binding


class M2DataError(ValueError):
    """An M2 sample, split, or point-in-time contract is invalid."""


class M2TrainingError(ValueError):
    """An M2 baseline cannot be fitted or evaluated from its declared partition."""


class M2FinalPartitionDenied(M2DataError):
    """FINAL is sealed from this training/evaluation API."""


class M2Partition(StrEnum):
    TRAIN = "TRAIN"
    VALIDATION = "VALIDATION"
    CAL = "CAL"
    TEST = "TEST"
    FINAL = "FINAL"


class M2FeatureOrigin(StrEnum):
    OBSERVED_OPERATIONAL = "OBSERVED_OPERATIONAL"
    DERIVED_OBSERVED = "DERIVED_OBSERVED"
    ACTIVE_SCHEDULE = "ACTIVE_SCHEDULE"
    ORACLE_ONLY = "ORACLE_ONLY"
    FUTURE_OUTCOME = "FUTURE_OUTCOME"
    FUTURE_QUEUE_STATE = "FUTURE_QUEUE_STATE"
    FUTURE_MACHINE_FAILURE = "FUTURE_MACHINE_FAILURE"
    FUTURE_DISPATCH = "FUTURE_DISPATCH"
    FUTURE_REWORK = "FUTURE_REWORK"
    FUTURE_PROCESSING_DURATION = "FUTURE_PROCESSING_DURATION"
    FUTURE_SCHEDULE_OUTCOME = "FUTURE_SCHEDULE_OUTCOME"


class M2Algorithm(StrEnum):
    NOMINAL_REMAINING_WORK = "B0_NOMINAL_REMAINING_WORK"
    HISTORICAL_ROUTE_FAMILY_MEAN = "B1_HISTORICAL_ROUTE_FAMILY_MEAN"
    RIDGE_REGRESSION = "B2_RIDGE_REGRESSION"


class _EstimatorLineage(TypedDict):
    dataset_version: str
    feature_set_version: str
    split_manifest_sha256: str
    simulation_time_unit: str


_FORBIDDEN_ORIGINS = {
    M2FeatureOrigin.ORACLE_ONLY,
    M2FeatureOrigin.FUTURE_OUTCOME,
    M2FeatureOrigin.FUTURE_QUEUE_STATE,
    M2FeatureOrigin.FUTURE_MACHINE_FAILURE,
    M2FeatureOrigin.FUTURE_DISPATCH,
    M2FeatureOrigin.FUTURE_REWORK,
    M2FeatureOrigin.FUTURE_PROCESSING_DURATION,
    M2FeatureOrigin.FUTURE_SCHEDULE_OUTCOME,
}


def _text(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise M2DataError(f"{name} must be non-empty")


def _finite(value: float, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(float(value))
    ):
        raise M2DataError(f"{name} must be a finite number")
    return float(value)


def _finite_nonnegative(value: float, name: str) -> float:
    numeric = _finite(value, name)
    if numeric < 0:
        raise M2DataError(f"{name} must be non-negative")
    return numeric


def _aware_sim_time(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise M2DataError(f"{name} must be a non-negative simulation tick")


@dataclass(frozen=True, slots=True)
class M2Target:
    """Versioned completion-time and due-date-miss labels."""

    label_definition_version: str

    def __post_init__(self) -> None:
        _text(self.label_definition_version, "label_definition_version")


@dataclass(frozen=True, slots=True)
class M2Feature:
    """Numeric feature with simulation-time and source provenance."""

    value: float
    observed_at: int
    origin: M2FeatureOrigin
    derivation_lineage: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "origin", M2FeatureOrigin(self.origin))
        except ValueError as exc:
            raise M2DataError(f"unknown M2 feature origin: {self.origin}") from exc
        object.__setattr__(self, "derivation_lineage", tuple(self.derivation_lineage))
        _finite(self.value, "feature value")
        _aware_sim_time(self.observed_at, "feature observed_at")
        if self.origin in _FORBIDDEN_ORIGINS:
            raise M2DataError("future, outcome, and Oracle data cannot be M2 features")
        if (
            self.origin is M2FeatureOrigin.DERIVED_OBSERVED
            and not self.derivation_lineage
        ):
            raise M2DataError("derived M2 features require derivation lineage")
        if any(
            not isinstance(item, str) or not item.strip()
            for item in self.derivation_lineage
        ):
            raise M2DataError("derivation lineage entries must be non-empty strings")


@dataclass(frozen=True, slots=True)
class M2Outcome:
    """Completed lots carry actual completion simulation time; None is censored."""

    actual_completion_time: int | None

    def __post_init__(self) -> None:
        if self.actual_completion_time is not None:
            _aware_sim_time(self.actual_completion_time, "actual_completion_time")


@dataclass(frozen=True, slots=True)
class M2Example:
    sample_id: str
    lot_id: str
    simulation_run_id: str
    prediction_time: int
    feature_cutoff_time: int
    simulation_time_unit: str
    route_position: str
    product_family: str
    nominal_remaining_work: M2Feature
    due_date: int | None
    due_date_known_at: int | None
    features: Mapping[str, M2Feature]
    outcome: M2Outcome
    lineage_group_id: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "sample_id",
            "lot_id",
            "simulation_run_id",
            "simulation_time_unit",
            "route_position",
            "product_family",
        ):
            _text(getattr(self, name), name)
        _aware_sim_time(self.prediction_time, "prediction_time")
        _aware_sim_time(self.feature_cutoff_time, "feature_cutoff_time")
        if self.feature_cutoff_time > self.prediction_time:
            raise M2DataError("feature cutoff cannot be after prediction time")
        if not isinstance(self.nominal_remaining_work, M2Feature):
            raise M2DataError(
                "nominal_remaining_work must carry point-in-time provenance"
            )
        if self.nominal_remaining_work.value < 0:
            raise M2DataError("nominal_remaining_work must be non-negative")
        if self.nominal_remaining_work.observed_at > self.feature_cutoff_time:
            raise M2DataError("nominal remaining work is newer than the feature cutoff")
        if self.due_date is not None:
            _aware_sim_time(self.due_date, "due_date")
            if self.due_date_known_at is None:
                raise M2DataError(
                    "due_date requires its point-in-time availability timestamp"
                )
            _aware_sim_time(self.due_date_known_at, "due_date_known_at")
            if self.due_date_known_at > self.feature_cutoff_time:
                raise M2DataError("due date was not known by the feature cutoff")
        elif self.due_date_known_at is not None:
            raise M2DataError("due_date_known_at cannot exist without a due_date")
        if not isinstance(self.outcome, M2Outcome):
            raise M2DataError("outcome must be a typed M2Outcome")
        if self.lineage_group_id is not None:
            _text(self.lineage_group_id, "lineage_group_id")
        if (
            self.outcome.actual_completion_time is not None
            and self.outcome.actual_completion_time <= self.prediction_time
        ):
            raise M2DataError("completed-lot target must occur after prediction time")
        copied = dict(self.features)
        if not copied:
            raise M2DataError("M2 example requires at least one observed feature")
        for name, feature in copied.items():
            _text(name, "feature name")
            if not isinstance(feature, M2Feature):
                raise M2DataError(f"feature {name} must be a typed M2Feature")
            if feature.observed_at > self.feature_cutoff_time:
                raise M2DataError(f"feature {name} is newer than the feature cutoff")
        object.__setattr__(self, "features", MappingProxyType(copied))

    @property
    def split_group_id(self) -> str:
        """Return the cross-run canonical lineage group when a v2 dataset binds one."""
        if self.lineage_group_id is not None:
            return self.lineage_group_id
        return json.dumps([self.simulation_run_id, self.lot_id], separators=(",", ":"))

    @property
    def remaining_cycle_time(self) -> float | None:
        if self.outcome.actual_completion_time is None:
            return None
        return float(self.outcome.actual_completion_time - self.prediction_time)

    @property
    def tardy(self) -> bool | None:
        if self.due_date is None or self.outcome.actual_completion_time is None:
            return None
        return self.outcome.actual_completion_time > self.due_date


def _split_digest(
    assignments: Mapping[str, M2Partition],
    version: str = "1",
    grouping_policy_version: str = "m2-run-lot-v1",
) -> str:
    payload = {key: assignments[key].value for key in sorted(assignments)}
    if version == "2":
        payload = {
            "assignments": payload,
            "grouping_policy_version": grouping_policy_version,
            "version": version,
        }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class M2SplitManifest:
    split_id: str
    version: str
    assignments: Mapping[str, M2Partition]
    manifest_sha256: str
    frozen: bool
    grouping_policy_version: str = "m2-run-lot-v1"

    @classmethod
    def build(
        cls,
        split_id: str,
        version: str,
        assignments: Mapping[str, M2Partition],
        *,
        grouping_policy_version: str = "m2-run-lot-v1",
    ) -> M2SplitManifest:
        normalized = {key: M2Partition(value) for key, value in assignments.items()}
        return cls(
            split_id,
            version,
            normalized,
            _split_digest(normalized, version, grouping_policy_version),
            True,
            grouping_policy_version,
        )

    def __post_init__(self) -> None:
        _text(self.split_id, "split_id")
        _text(self.version, "split version")
        _text(self.grouping_policy_version, "grouping_policy_version")
        if not self.frozen:
            raise M2DataError("M2 requires a frozen SplitManifest")
        normalized = {
            key: M2Partition(value) for key, value in self.assignments.items()
        }
        if not normalized or any(not key.strip() for key in normalized):
            raise M2DataError("SplitManifest requires non-empty group assignments")
        if M2Partition.FINAL in normalized.values():
            raise M2DataError(
                "FINAL groups cannot be assigned to a development manifest"
            )
        if self.version == "2" and {"TRAIN", "VALIDATION", "CAL", "TEST"} - {
            p.value for p in normalized.values()
        }:
            raise M2DataError(
                "SplitManifest v2 requires disjoint TRAIN, VALIDATION, CAL, and TEST groups"
            )
        if (
            self.version == "2"
            and self.grouping_policy_version != "m2-canonical-lot-component-lineage-v1"
        ):
            raise M2DataError(
                "SplitManifest v2 requires canonical lot/component lineage grouping"
            )
        if self.manifest_sha256 != _split_digest(
            normalized, self.version, self.grouping_policy_version
        ):
            raise M2DataError("SplitManifest digest does not match assignments")
        object.__setattr__(self, "assignments", MappingProxyType(normalized))


@dataclass(frozen=True, slots=True)
class M2Dataset:
    dataset_version: str
    feature_set_version: str
    target: M2Target
    split_manifest: M2SplitManifest
    examples: tuple[M2Example, ...]
    source_export_hashes: tuple[tuple[str, str], ...] = ()
    grouping_policy_version: str = "m2-run-lot-v1"

    def __post_init__(self) -> None:
        _text(self.dataset_version, "dataset_version")
        _text(self.feature_set_version, "feature_set_version")
        examples = tuple(self.examples)
        if not isinstance(self.target, M2Target) or not examples:
            raise M2DataError("M2Dataset requires a target and examples")
        _text(self.grouping_policy_version, "grouping_policy_version")
        source_hashes = tuple(tuple(pair) for pair in self.source_export_hashes)
        if any(
            len(pair) != 2
            or any(
                len(digest) != 64
                or any(character not in "0123456789abcdef" for character in digest)
                for digest in pair
            )
            for pair in source_hashes
        ):
            raise M2DataError("source export hashes must be SHA-256 pairs")
        if any(not isinstance(example, M2Example) for example in examples):
            raise M2DataError("M2Dataset examples must be typed M2Example values")
        if len({example.sample_id for example in examples}) != len(examples):
            raise M2DataError("sample IDs must be unique within a DatasetVersion")
        if len({example.simulation_time_unit for example in examples}) != 1:
            raise M2DataError(
                "simulation time units must be uniform within a DatasetVersion"
            )
        groups = {example.split_group_id for example in examples}
        if groups != set(self.split_manifest.assignments):
            raise M2DataError(
                "SplitManifest assignments must exactly match DatasetVersion groups"
            )
        if self.grouping_policy_version != self.split_manifest.grouping_policy_version:
            raise M2DataError(
                "DatasetVersion and SplitManifest grouping policies differ"
            )
        object.__setattr__(self, "examples", examples)
        object.__setattr__(self, "source_export_hashes", source_hashes)

    def rows(self, partition: M2Partition) -> tuple[M2Example, ...]:
        partition = M2Partition(partition)
        if partition is M2Partition.FINAL:
            raise M2FinalPartitionDenied("FINAL partition is sealed")
        return tuple(
            row
            for row in self.examples
            if self.split_manifest.assignments[row.split_group_id] is partition
        )

    def labeled_rows(
        self, partition: M2Partition
    ) -> tuple[tuple[M2Example, float], ...]:
        return tuple(
            (row, row.remaining_cycle_time)
            for row in self.rows(partition)
            if row.remaining_cycle_time is not None
        )

    def feature_names(self) -> tuple[str, ...]:
        names = tuple(sorted(self.examples[0].features))
        if any(tuple(sorted(row.features)) != names for row in self.examples[1:]):
            raise M2DataError("feature schemas differ within a DatasetVersion")
        return names


@dataclass(frozen=True, slots=True)
class M2Estimator:
    algorithm: M2Algorithm
    dataset_version: str
    feature_set_version: str
    split_manifest_sha256: str
    simulation_time_unit: str
    feature_names: tuple[str, ...] = ()
    means: tuple[float, ...] = ()
    scales: tuple[float, ...] = ()
    coefficients: tuple[float, ...] = ()
    global_route_family_mean: float | None = None
    route_family_means: Mapping[tuple[str, str], float] | None = None
    algorithm_config: Mapping[str, str | int | float | bool] | None = None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "algorithm", M2Algorithm(self.algorithm))
        except ValueError as exc:
            raise M2TrainingError(f"unknown M2 algorithm: {self.algorithm}") from exc
        for name in ("dataset_version", "feature_set_version", "simulation_time_unit"):
            _text(getattr(self, name), name)
        if len(self.split_manifest_sha256) != 64 or any(
            character not in "0123456789abcdef"
            for character in self.split_manifest_sha256
        ):
            raise M2TrainingError("estimator requires SplitManifest SHA-256 lineage")
        for name in ("feature_names", "means", "scales", "coefficients"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if any(
            not math.isfinite(value)
            for value in (*self.means, *self.scales, *self.coefficients)
        ):
            raise M2TrainingError("estimator parameters must be finite")
        if any(scale <= 0 for scale in self.scales):
            raise M2TrainingError("estimator feature scales must be positive")
        if self.algorithm is M2Algorithm.RIDGE_REGRESSION and (
            len(set(self.feature_names)) != len(self.feature_names)
            or len(self.means) != len(self.feature_names)
            or len(self.scales) != len(self.feature_names)
            or len(self.coefficients) != len(self.feature_names) + 1
        ):
            raise M2TrainingError("B2 estimator parameter dimensions are inconsistent")
        if self.route_family_means is not None:
            route_means = dict(self.route_family_means)
            for (route_position, product_family), mean in route_means.items():
                _text(route_position, "route position")
                _text(product_family, "product family")
                _finite_nonnegative(mean, "route-family remaining-time mean")
            object.__setattr__(
                self,
                "route_family_means",
                MappingProxyType(route_means),
            )
        if self.global_route_family_mean is not None:
            _finite_nonnegative(
                self.global_route_family_mean, "global remaining-time mean"
            )
        if self.algorithm_config is not None:
            config = dict(self.algorithm_config)
            for name, value in config.items():
                _text(name, "algorithm config key")
                if not isinstance(value, str | int | float | bool):
                    raise M2TrainingError("algorithm config values must be scalar")
                if isinstance(value, str):
                    _text(value, "algorithm config value")
                if isinstance(value, float) and not math.isfinite(value):
                    raise M2TrainingError("algorithm config values must be finite")
            object.__setattr__(self, "algorithm_config", MappingProxyType(config))

    def predict_remaining(self, example: M2Example) -> float:
        if example.simulation_time_unit != self.simulation_time_unit:
            raise M2DataError(
                "example simulation time unit differs from model time unit"
            )
        if self.algorithm is M2Algorithm.NOMINAL_REMAINING_WORK:
            estimate = example.nominal_remaining_work.value
        elif self.algorithm is M2Algorithm.HISTORICAL_ROUTE_FAMILY_MEAN:
            if self.global_route_family_mean is None or self.route_family_means is None:
                raise M2TrainingError("B1 historical baseline is not fitted")
            estimate = self.route_family_means.get(
                (example.route_position, example.product_family),
                self.global_route_family_mean,
            )
        else:
            if len(self.coefficients) != len(self.feature_names) + 1:
                raise M2TrainingError("B2 ridge estimator is not fitted")
            linear = self.coefficients[0]
            for name, mean, scale, weight in zip(
                self.feature_names,
                self.means,
                self.scales,
                self.coefficients[1:],
                strict=True,
            ):
                feature = example.features.get(name)
                if feature is None:
                    raise M2DataError(f"missing M2 feature {name}")
                linear += weight * ((feature.value - mean) / scale)
            estimate = linear
        if not math.isfinite(estimate):
            raise M2TrainingError(
                "M2 estimator produced a non-finite remaining-time estimate"
            )
        return max(0.0, estimate)


def _estimator_lineage(dataset: M2Dataset) -> _EstimatorLineage:
    return {
        "dataset_version": dataset.dataset_version,
        "feature_set_version": dataset.feature_set_version,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
        "simulation_time_unit": dataset.examples[0].simulation_time_unit,
    }


def fit_nominal_remaining_work(dataset: M2Dataset) -> M2Estimator:
    if not dataset.rows(M2Partition.TRAIN):
        raise M2TrainingError("B0 requires TRAIN rows")
    return M2Estimator(
        algorithm=M2Algorithm.NOMINAL_REMAINING_WORK, **_estimator_lineage(dataset)
    )


def fit_historical_route_family_mean(dataset: M2Dataset) -> M2Estimator:
    rows = dataset.labeled_rows(M2Partition.TRAIN)
    if not rows:
        raise M2TrainingError("B1 requires completed TRAIN rows")
    grouped: dict[tuple[str, str], list[float]] = {}
    values: list[float] = []
    for row, remaining in rows:
        key = (row.route_position, row.product_family)
        grouped.setdefault(key, []).append(remaining)
        values.append(remaining)
    means = {key: sum(samples) / len(samples) for key, samples in grouped.items()}
    return M2Estimator(
        algorithm=M2Algorithm.HISTORICAL_ROUTE_FAMILY_MEAN,
        **_estimator_lineage(dataset),
        global_route_family_mean=sum(values) / len(values),
        route_family_means=means,
    )


def fit_ridge_regression(
    dataset: M2Dataset,
    feature_names: Sequence[str],
    *,
    l2_penalty: float = 1.0,
) -> M2Estimator:
    names = tuple(feature_names)
    if not names or len(set(names)) != len(names):
        raise M2TrainingError("B2 requires a unique, non-empty feature list")
    if isinstance(l2_penalty, bool) or not math.isfinite(l2_penalty) or l2_penalty < 0:
        raise M2TrainingError("ridge penalty must be finite and non-negative")
    if any(name not in dataset.feature_names() for name in names):
        raise M2TrainingError("B2 feature is absent from the FeatureSetVersion")
    rows = sorted(
        dataset.labeled_rows(M2Partition.TRAIN), key=lambda pair: pair[0].sample_id
    )
    if len(rows) < 2:
        raise M2TrainingError("B2 requires at least two completed TRAIN rows")
    vectors = [[row.features[name].value for name in names] for row, _ in rows]
    labels = [label for _, label in rows]
    count = len(vectors)
    means = [sum(row[index] for row in vectors) / count for index in range(len(names))]
    scales = []
    for index, mean in enumerate(means):
        variance = sum((row[index] - mean) ** 2 for row in vectors) / count
        scales.append(math.sqrt(variance) if variance > 1e-24 else 1.0)
    design = [
        [
            1.0,
            *(
                (row[index] - means[index]) / scales[index]
                for index in range(len(names))
            ),
        ]
        for row in vectors
    ]
    dimension = len(names) + 1
    matrix = [[0.0] * dimension for _ in range(dimension)]
    vector = [0.0] * dimension
    for features, label in zip(design, labels, strict=True):
        for left in range(dimension):
            vector[left] += features[left] * label
            for right in range(dimension):
                matrix[left][right] += features[left] * features[right]
    for index in range(1, dimension):
        matrix[index][index] += l2_penalty
    coefficients = _solve(matrix, vector)
    return M2Estimator(
        algorithm=M2Algorithm.RIDGE_REGRESSION,
        **_estimator_lineage(dataset),
        feature_names=names,
        means=tuple(means),
        scales=tuple(scales),
        coefficients=tuple(coefficients),
        algorithm_config={"l2_penalty": float(l2_penalty)},
    )


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Deterministic Gauss-Jordan solve with partial pivoting."""
    size = len(vector)
    augmented = [matrix[row][:] + [vector[row]] for row in range(size)]
    for pivot in range(size):
        best = max(range(pivot, size), key=lambda row: abs(augmented[row][pivot]))
        if abs(augmented[best][pivot]) < 1e-14:
            raise M2TrainingError("ridge normal equation is singular")
        augmented[pivot], augmented[best] = augmented[best], augmented[pivot]
        divisor = augmented[pivot][pivot]
        augmented[pivot] = [value / divisor for value in augmented[pivot]]
        for row in range(size):
            if row == pivot:
                continue
            factor = augmented[row][pivot]
            augmented[row] = [
                value - factor * pivot_value
                for value, pivot_value in zip(
                    augmented[row], augmented[pivot], strict=True
                )
            ]
    return [augmented[row][-1] for row in range(size)]


@dataclass(frozen=True, slots=True)
class M2IntervalCalibrator:
    version: str
    coverage_level: float
    lower_residual: float
    upper_residual: float
    residual_distribution: tuple[float, ...]
    validation_sample_count: int
    dataset_version: str
    split_manifest_sha256: str
    simulation_time_unit: str
    fit_partition: str = "VALIDATION"
    calibration_protocol_version: str = "legacy-validation-calibration-v1"
    calibration_partition_sha256: str = ""
    calibration_group_count: int = 0

    def __post_init__(self) -> None:
        _text(self.version, "calibration version")
        if (
            isinstance(self.coverage_level, bool)
            or not isinstance(self.coverage_level, int | float)
            or not math.isfinite(float(self.coverage_level))
            or not 0 < self.coverage_level < 1
        ):
            raise M2TrainingError("interval coverage level must be in (0, 1)")
        _finite(self.lower_residual, "lower calibration residual")
        _finite(self.upper_residual, "upper calibration residual")
        if self.lower_residual > self.upper_residual:
            raise M2TrainingError("lower calibration residual exceeds upper residual")
        residuals = tuple(self.residual_distribution)
        if (
            isinstance(self.validation_sample_count, bool)
            or not isinstance(self.validation_sample_count, int)
            or self.validation_sample_count != len(residuals)
            or not residuals
        ):
            raise M2TrainingError(
                "calibrator residual count does not match validation samples"
            )
        for residual in residuals:
            _finite(residual, "calibration residual")
        _text(self.dataset_version, "calibration dataset version")
        _text(self.simulation_time_unit, "calibration simulation time unit")
        if len(self.split_manifest_sha256) != 64 or any(
            character not in "0123456789abcdef"
            for character in self.split_manifest_sha256
        ):
            raise M2TrainingError("calibrator requires SplitManifest SHA-256 lineage")
        object.__setattr__(self, "residual_distribution", tuple(sorted(residuals)))

    @classmethod
    def fit(
        cls,
        estimator: M2Estimator,
        dataset: M2Dataset,
        *,
        coverage_level: float,
        version: str,
    ) -> M2IntervalCalibrator:
        _check_estimator_dataset(estimator, dataset)
        if isinstance(coverage_level, bool) or not isinstance(
            coverage_level, int | float
        ):
            raise M2TrainingError("interval coverage level must be numeric")
        if not math.isfinite(float(coverage_level)) or not 0 < coverage_level < 1:
            raise M2TrainingError(
                "interval coverage level must be finite and in (0, 1)"
            )
        try:
            binding = calibration_binding(
                dataset.split_manifest.version, dataset.split_manifest.assignments
            )
        except ValueError as exc:
            raise M2TrainingError(str(exc)) from exc
        partition = M2Partition(binding.partition)
        rows = dataset.labeled_rows(partition)
        if len(rows) < 2:
            raise M2TrainingError(
                f"interval calibration requires two completed {partition.value} rows"
            )
        residuals = tuple(
            actual - estimator.predict_remaining(row) for row, actual in rows
        )
        ordered = sorted(residuals)
        tail = (1 - coverage_level) / 2
        lower = _quantile(ordered, tail)
        upper = _quantile(ordered, 1 - tail)
        return cls(
            version=version,
            coverage_level=coverage_level,
            lower_residual=lower,
            upper_residual=upper,
            residual_distribution=tuple(ordered),
            validation_sample_count=len(rows),
            dataset_version=dataset.dataset_version,
            split_manifest_sha256=dataset.split_manifest.manifest_sha256,
            simulation_time_unit=dataset.examples[0].simulation_time_unit,
            fit_partition=binding.partition,
            calibration_protocol_version=binding.protocol_version,
            calibration_partition_sha256=binding.assignment_sha256,
            calibration_group_count=binding.group_count,
        )


def _quantile(ordered: Sequence[float], probability: float) -> float:
    index = max(0, min(len(ordered) - 1, math.ceil(probability * len(ordered)) - 1))
    return float(ordered[index])


@dataclass(frozen=True, slots=True)
class M2Prediction:
    lot_id: str
    simulation_run_id: str
    prediction_time: int
    simulation_time_unit: str
    remaining_cycle_time: float
    remaining_cycle_time_lower: float
    remaining_cycle_time_upper: float
    estimated_completion_time: float
    completion_time_lower: float
    completion_time_upper: float
    tardiness_risk: float | None
    coverage_level: float
    calibration_version: str


@dataclass(frozen=True, slots=True)
class M2Predictor:
    estimator: M2Estimator
    interval_calibrator: M2IntervalCalibrator

    def __post_init__(self) -> None:
        if (
            self.estimator.dataset_version != self.interval_calibrator.dataset_version
            or self.estimator.split_manifest_sha256
            != self.interval_calibrator.split_manifest_sha256
            or self.estimator.simulation_time_unit
            != self.interval_calibrator.simulation_time_unit
        ):
            raise M2TrainingError("estimator and interval calibration lineage differ")

    def predict(self, example: M2Example) -> M2Prediction:
        point = self.estimator.predict_remaining(example)
        low = max(0.0, point + self.interval_calibrator.lower_residual)
        high = max(low, point + self.interval_calibrator.upper_residual)
        tardiness_risk = None
        if example.due_date is not None:
            available_slack = example.due_date - example.prediction_time
            distribution = self.interval_calibrator.residual_distribution
            tardiness_risk = sum(
                point + residual > available_slack for residual in distribution
            ) / len(distribution)
        return M2Prediction(
            lot_id=example.lot_id,
            simulation_run_id=example.simulation_run_id,
            prediction_time=example.prediction_time,
            simulation_time_unit=example.simulation_time_unit,
            remaining_cycle_time=point,
            remaining_cycle_time_lower=low,
            remaining_cycle_time_upper=high,
            estimated_completion_time=example.prediction_time + point,
            completion_time_lower=example.prediction_time + low,
            completion_time_upper=example.prediction_time + high,
            tardiness_risk=tardiness_risk,
            coverage_level=self.interval_calibrator.coverage_level,
            calibration_version=self.interval_calibrator.version,
        )


@dataclass(frozen=True, slots=True)
class M2Evaluation:
    algorithm: M2Algorithm
    dataset_version: str
    feature_set_version: str
    label_definition_version: str
    split_manifest_id: str
    split_manifest_sha256: str
    simulation_time_unit: str
    calibration_version: str
    sample_count: int
    censored_count: int
    mae: float
    rmse: float
    interval_coverage: float
    mean_interval_width: float
    lower_quantile_loss: float
    upper_quantile_loss: float
    tardiness_sample_count: int
    tardy_count: int
    tardiness_pr_auc: float | None
    tardiness_precision: float | None
    tardiness_recall: float | None
    tardiness_brier_score: float | None
    tardiness_calibration_error: float | None


@dataclass(frozen=True, slots=True)
class M2BaselineComparison:
    reference: M2Evaluation
    candidate: M2Evaluation
    mae_delta: float
    rmse_delta: float
    promotion_decision: str = "NOT_MADE_BY_TRAINING_OR_EVALUATION"


@dataclass(frozen=True, slots=True)
class M2ModelPackage:
    """Deterministic artifact binding estimator, calibration, and training lineage."""

    model_version: str
    training_run_id: str
    source_revision: str
    runtime_environment: str
    random_seed: int | None
    predictor: M2Predictor
    label_definition_version: str
    evaluation: M2Evaluation
    artifact_format_version: str = "m2-model-package-v1"

    def __post_init__(self) -> None:
        for name in (
            "model_version",
            "training_run_id",
            "source_revision",
            "runtime_environment",
            "label_definition_version",
            "artifact_format_version",
        ):
            _text(getattr(self, name), name)
        if self.random_seed is not None and (
            isinstance(self.random_seed, bool)
            or not isinstance(self.random_seed, int)
            or self.random_seed < 0
        ):
            raise M2TrainingError("random_seed must be a non-negative integer or None")
        estimator = self.predictor.estimator
        calibrator = self.predictor.interval_calibrator
        expected_format = (
            "m2-model-package-v2"
            if calibrator.calibration_protocol_version == "disjoint-calibration-v2"
            else "m2-model-package-v1"
        )
        if self.artifact_format_version != expected_format:
            raise M2TrainingError(
                "ModelPackage format must match the versioned calibration protocol"
            )
        if calibrator.calibration_protocol_version == "disjoint-calibration-v2" and (
            calibrator.fit_partition != "CAL"
            or len(calibrator.calibration_partition_sha256) != 64
            or any(
                c not in "0123456789abcdef"
                for c in calibrator.calibration_partition_sha256
            )
            or calibrator.calibration_group_count < 1
        ):
            raise M2TrainingError("v2 ModelPackage requires an exact CAL binding")
        if (
            self.evaluation.dataset_version != estimator.dataset_version
            or self.evaluation.feature_set_version != estimator.feature_set_version
            or self.evaluation.label_definition_version != self.label_definition_version
            or self.evaluation.algorithm is not estimator.algorithm
            or self.evaluation.split_manifest_sha256 != estimator.split_manifest_sha256
            or self.evaluation.simulation_time_unit != estimator.simulation_time_unit
            or self.evaluation.calibration_version != calibrator.version
            or calibrator.dataset_version != estimator.dataset_version
        ):
            raise M2TrainingError(
                "package model, calibration, and evaluation lineage differ"
            )
        _text(self.evaluation.split_manifest_id, "evaluation split manifest ID")
        if self.evaluation.sample_count <= 0:
            raise M2TrainingError(
                "ModelPackage requires completed TEST evaluation rows"
            )

    def artifact_payload(self) -> dict[str, object]:
        estimator = self.predictor.estimator
        calibrator = self.predictor.interval_calibrator
        route_means = estimator.route_family_means or {}
        calibration_payload = {
            "calibration_version": calibrator.version,
            "coverage_level": calibrator.coverage_level,
            "lower_residual": calibrator.lower_residual,
            "upper_residual": calibrator.upper_residual,
            "residual_distribution": list(calibrator.residual_distribution),
            "validation_sample_count": calibrator.validation_sample_count,
        }
        if calibrator.calibration_protocol_version == "disjoint-calibration-v2":
            calibration_payload.update(
                {
                    "fit_partition": calibrator.fit_partition,
                    "calibration_protocol_version": calibrator.calibration_protocol_version,
                    "calibration_partition_sha256": calibrator.calibration_partition_sha256,
                    "calibration_group_count": calibrator.calibration_group_count,
                }
            )
        return {
            "artifact_format_version": self.artifact_format_version,
            "model_version": self.model_version,
            "training_run": {
                "training_run_id": self.training_run_id,
                "source_revision": self.source_revision,
                "runtime_environment": self.runtime_environment,
                "random_seed": self.random_seed,
            },
            "lineage": {
                "dataset_version": estimator.dataset_version,
                "feature_set_version": estimator.feature_set_version,
                "label_definition_version": self.label_definition_version,
                "split_manifest_sha256": estimator.split_manifest_sha256,
                "split_manifest_id": self.evaluation.split_manifest_id,
                "simulation_time_unit": estimator.simulation_time_unit,
            },
            "estimator": {
                "algorithm": estimator.algorithm.value,
                "algorithm_config": dict(estimator.algorithm_config or {}),
                "feature_names": list(estimator.feature_names),
                "means": list(estimator.means),
                "scales": list(estimator.scales),
                "coefficients": list(estimator.coefficients),
                "global_route_family_mean": estimator.global_route_family_mean,
                "route_family_means": [
                    {"route_position": key[0], "product_family": key[1], "mean": value}
                    for key, value in sorted(route_means.items())
                ],
            },
            "calibration": calibration_payload,
            "evaluation": {
                name: (value.value if isinstance(value, StrEnum) else value)
                for name, value in (
                    (field, getattr(self.evaluation, field))
                    for field in self.evaluation.__dataclass_fields__
                )
            },
        }

    @property
    def artifact_sha256(self) -> str:
        payload = json.dumps(
            self.artifact_payload(),
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
        return hashlib.sha256(payload).hexdigest()

    def to_json(self) -> str:
        envelope = {
            "artifact": self.artifact_payload(),
            "artifact_sha256": self.artifact_sha256,
        }
        return json.dumps(
            envelope, sort_keys=True, separators=(",", ":"), allow_nan=False
        )


def evaluate_m2(
    predictor: M2Predictor,
    dataset: M2Dataset,
    *,
    tardiness_decision_threshold: float = 0.5,
) -> M2Evaluation:
    _check_estimator_dataset(predictor.estimator, dataset)
    if not 0 <= tardiness_decision_threshold <= 1:
        raise M2TrainingError("tardiness decision threshold must be in [0, 1]")
    test_rows = dataset.rows(M2Partition.TEST)
    completed = [
        (row, row.remaining_cycle_time)
        for row in test_rows
        if row.remaining_cycle_time is not None
    ]
    if not completed:
        raise M2TrainingError("M2 evaluation requires completed TEST rows")
    scored = [(row, actual, predictor.predict(row)) for row, actual in completed]
    errors = [
        actual - prediction.remaining_cycle_time for _, actual, prediction in scored
    ]
    mae = sum(abs(error) for error in errors) / len(errors)
    rmse = math.sqrt(sum(error * error for error in errors) / len(errors))
    covered = [
        prediction.remaining_cycle_time_lower
        <= actual
        <= prediction.remaining_cycle_time_upper
        for _, actual, prediction in scored
    ]
    widths = [
        prediction.remaining_cycle_time_upper - prediction.remaining_cycle_time_lower
        for _, _, prediction in scored
    ]
    alpha = (1 - predictor.interval_calibrator.coverage_level) / 2
    lower_losses = [
        _pinball(actual - prediction.remaining_cycle_time_lower, alpha)
        for _, actual, prediction in scored
    ]
    upper_losses = [
        _pinball(actual - prediction.remaining_cycle_time_upper, 1 - alpha)
        for _, actual, prediction in scored
    ]
    risk_rows = [
        (row.tardy, prediction.tardiness_risk)
        for row, _, prediction in scored
        if row.tardy is not None and prediction.tardiness_risk is not None
    ]
    if risk_rows:
        labels = [label for label, _ in risk_rows]
        true_positive = sum(
            label and risk >= tardiness_decision_threshold for label, risk in risk_rows
        )
        false_positive = sum(
            (not label) and risk >= tardiness_decision_threshold
            for label, risk in risk_rows
        )
        positives = sum(labels)
        precision = (
            true_positive / (true_positive + false_positive)
            if true_positive + false_positive
            else 0.0
        )
        recall = true_positive / positives if positives else 0.0
        brier = sum((risk - float(label)) ** 2 for label, risk in risk_rows) / len(
            risk_rows
        )
        calibration_error = _expected_calibration_error(risk_rows)
        pr_auc = _average_precision(risk_rows)
    else:
        labels = []
        positives = 0
        precision = recall = brier = calibration_error = pr_auc = None
    return M2Evaluation(
        algorithm=predictor.estimator.algorithm,
        dataset_version=dataset.dataset_version,
        feature_set_version=dataset.feature_set_version,
        label_definition_version=dataset.target.label_definition_version,
        split_manifest_id=dataset.split_manifest.split_id,
        split_manifest_sha256=dataset.split_manifest.manifest_sha256,
        simulation_time_unit=dataset.examples[0].simulation_time_unit,
        calibration_version=predictor.interval_calibrator.version,
        sample_count=len(scored),
        censored_count=len(test_rows) - len(scored),
        mae=mae,
        rmse=rmse,
        interval_coverage=sum(covered) / len(covered),
        mean_interval_width=sum(widths) / len(widths),
        lower_quantile_loss=sum(lower_losses) / len(lower_losses),
        upper_quantile_loss=sum(upper_losses) / len(upper_losses),
        tardiness_sample_count=len(labels),
        tardy_count=positives,
        tardiness_pr_auc=pr_auc,
        tardiness_precision=precision,
        tardiness_recall=recall,
        tardiness_brier_score=brier,
        tardiness_calibration_error=calibration_error,
    )


def compare_m2_baselines(
    reference: M2Predictor,
    candidate: M2Predictor,
    dataset: M2Dataset,
    *,
    tardiness_decision_threshold: float = 0.5,
) -> M2BaselineComparison:
    if reference.estimator.dataset_version != candidate.estimator.dataset_version:
        raise M2TrainingError("baseline comparison requires the same DatasetVersion")
    if (
        reference.estimator.split_manifest_sha256
        != candidate.estimator.split_manifest_sha256
    ):
        raise M2TrainingError("baseline comparison requires the same SplitManifest")
    reference_result = evaluate_m2(
        reference, dataset, tardiness_decision_threshold=tardiness_decision_threshold
    )
    candidate_result = evaluate_m2(
        candidate, dataset, tardiness_decision_threshold=tardiness_decision_threshold
    )
    return M2BaselineComparison(
        reference=reference_result,
        candidate=candidate_result,
        mae_delta=candidate_result.mae - reference_result.mae,
        rmse_delta=candidate_result.rmse - reference_result.rmse,
    )


def _check_estimator_dataset(estimator: M2Estimator, dataset: M2Dataset) -> None:
    if estimator.dataset_version != dataset.dataset_version:
        raise M2TrainingError("estimator DatasetVersion does not match M2Dataset")
    if estimator.feature_set_version != dataset.feature_set_version:
        raise M2TrainingError("estimator FeatureSetVersion does not match M2Dataset")
    if estimator.split_manifest_sha256 != dataset.split_manifest.manifest_sha256:
        raise M2TrainingError("estimator SplitManifest does not match M2Dataset")


def _pinball(residual: float, quantile: float) -> float:
    return quantile * residual if residual >= 0 else (quantile - 1) * residual


def _expected_calibration_error(rows: Sequence[tuple[bool, float]]) -> float:
    groups: dict[float, list[bool]] = {}
    for label, risk in rows:
        groups.setdefault(risk, []).append(label)
    return sum(
        len(labels) / len(rows) * abs(risk - sum(labels) / len(labels))
        for risk, labels in groups.items()
    )


def _average_precision(rows: Sequence[tuple[bool, float]]) -> float | None:
    positives = sum(int(label) for label, _ in rows)
    if not positives:
        return None
    ranked = sorted(rows, key=lambda item: item[1], reverse=True)
    true_positive = false_positive = 0
    previous_recall = area = 0.0
    index = 0
    while index < len(ranked):
        score = ranked[index][1]
        end = index
        while end < len(ranked) and ranked[end][1] == score:
            if ranked[end][0]:
                true_positive += 1
            else:
                false_positive += 1
            end += 1
        recall = true_positive / positives
        precision = true_positive / (true_positive + false_positive)
        area += (recall - previous_recall) * precision
        previous_recall = recall
        index = end
    return area
