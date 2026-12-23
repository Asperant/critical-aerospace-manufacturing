"""Point-in-time and split guards for the M1 training boundary."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType


class M1DataError(ValueError):
    """A dataset row or split manifest violates the M1 data contract."""


class FinalPartitionAccessDenied(M1DataError):
    """FINAL is sealed against training, tuning, and ordinary evaluation."""


class M1TargetKind(StrEnum):
    FAILURE_WITHIN_HORIZON = "failure_within_horizon"
    DEGRADATION_EVENT_WITHIN_HORIZON = "degradation_event_within_horizon"


class FeatureOrigin(StrEnum):
    OBSERVED = "OBSERVED"
    DERIVED_OBSERVED = "DERIVED_OBSERVED"
    ORACLE_ONLY = "ORACLE_ONLY"
    FUTURE_OUTCOME = "FUTURE_OUTCOME"


class Partition(StrEnum):
    TRAIN = "TRAIN"
    VALIDATION = "VALIDATION"
    CAL = "CAL"
    TEST = "TEST"
    FINAL = "FINAL"


def _nonempty(value: str, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise M1DataError(f"{field} must be non-empty")


def _aware(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise M1DataError(f"{field} must be timezone-aware")


@dataclass(frozen=True, slots=True)
class M1Target:
    """Versioned target and caller-defined horizon; durations stay source-bound."""

    kind: M1TargetKind
    horizon_id: str
    label_definition_version: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", M1TargetKind(self.kind))
        _nonempty(self.horizon_id, "horizon_id")
        _nonempty(self.label_definition_version, "label_definition_version")

    @property
    def key(self) -> str:
        return f"{self.kind.value}@{self.horizon_id}"


@dataclass(frozen=True, slots=True)
class FeatureValue:
    """A numeric feature with point-in-time and derivation provenance."""

    value: float
    observed_at: datetime
    origin: FeatureOrigin
    derivation_lineage: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "origin", FeatureOrigin(self.origin))
        object.__setattr__(self, "derivation_lineage", tuple(self.derivation_lineage))
        if isinstance(self.value, bool) or not isinstance(self.value, int | float):
            raise M1DataError("feature value must be numeric")
        if not math.isfinite(float(self.value)):
            raise M1DataError("feature value must be finite")
        _aware(self.observed_at, "feature observed_at")
        if self.origin in {FeatureOrigin.ORACLE_ONLY, FeatureOrigin.FUTURE_OUTCOME}:
            raise M1DataError(
                "runtime model features cannot contain Oracle or future outcomes"
            )
        if (
            self.origin is FeatureOrigin.DERIVED_OBSERVED
            and not self.derivation_lineage
        ):
            raise M1DataError("derived observed features require derivation lineage")
        if any(not item.strip() for item in self.derivation_lineage):
            raise M1DataError("derivation lineage entries must be non-empty")


@dataclass(frozen=True, slots=True)
class M1Outcome:
    """A future target; ``value=None`` is censored, never a negative label."""

    value: bool | None
    event_time: datetime | None = None

    def __post_init__(self) -> None:
        if self.value is not None and not isinstance(self.value, bool):
            raise M1DataError("outcome value must be bool or censored None")
        if self.value is None:
            if self.event_time is not None:
                raise M1DataError("censored outcomes cannot claim an event time")
            return
        if self.value:
            if self.event_time is None:
                raise M1DataError("positive outcomes require a future event time")
            _aware(self.event_time, "outcome event_time")
        elif self.event_time is not None:
            raise M1DataError("negative outcomes cannot carry an in-horizon event time")


@dataclass(frozen=True, slots=True)
class M1Example:
    sample_id: str
    machine_id: str
    split_group_id: str
    prediction_time: datetime
    feature_cutoff_time: datetime
    features: Mapping[str, FeatureValue]
    outcomes: Mapping[str, M1Outcome]
    operational_exposure: float
    exposure_unit: str

    def __post_init__(self) -> None:
        for field in ("sample_id", "machine_id", "split_group_id"):
            _nonempty(getattr(self, field), field)
        _aware(self.prediction_time, "prediction_time")
        _aware(self.feature_cutoff_time, "feature_cutoff_time")
        if self.feature_cutoff_time > self.prediction_time:
            raise M1DataError("feature_cutoff_time cannot be after prediction_time")
        _nonempty(self.exposure_unit, "exposure_unit")
        if isinstance(self.operational_exposure, bool) or not isinstance(
            self.operational_exposure, int | float
        ):
            raise M1DataError("operational exposure must be numeric")
        if (
            not math.isfinite(self.operational_exposure)
            or self.operational_exposure <= 0
        ):
            raise M1DataError("operational exposure must be a positive finite number")
        if not self.features:
            raise M1DataError("an example must contain at least one observed feature")
        copied_features = dict(self.features)
        copied_outcomes = dict(self.outcomes)
        for name, feature in copied_features.items():
            _nonempty(name, "feature name")
            if not isinstance(feature, FeatureValue):
                raise M1DataError(f"feature {name} must include typed provenance")
            if feature.observed_at > self.feature_cutoff_time:
                raise M1DataError(f"feature {name} is newer than the feature cutoff")
        for key, outcome in copied_outcomes.items():
            _nonempty(key, "outcome key")
            if not isinstance(outcome, M1Outcome):
                raise M1DataError(f"outcome {key} must be typed")
            if (
                outcome.value is True
                and outcome.event_time is not None
                and outcome.event_time <= self.prediction_time
            ):
                raise M1DataError("target event must occur after prediction_time")
        object.__setattr__(self, "features", MappingProxyType(copied_features))
        object.__setattr__(self, "outcomes", MappingProxyType(copied_outcomes))


def _split_digest(assignments: Mapping[str, Partition]) -> str:
    payload = {key: assignments[key].value for key in sorted(assignments)}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


@dataclass(frozen=True, slots=True)
class SplitManifest:
    split_id: str
    version: str
    assignments: Mapping[str, Partition]
    manifest_sha256: str
    frozen: bool

    @classmethod
    def build(
        cls, split_id: str, version: str, assignments: Mapping[str, Partition]
    ) -> SplitManifest:
        normalized = {key: Partition(value) for key, value in assignments.items()}
        return cls(split_id, version, normalized, _split_digest(normalized), True)

    def __post_init__(self) -> None:
        _nonempty(self.split_id, "split_id")
        _nonempty(self.version, "split version")
        if not self.frozen:
            raise M1DataError("M1 training requires a frozen split manifest")
        normalized = {key: Partition(value) for key, value in self.assignments.items()}
        if not normalized or any(not key.strip() for key in normalized):
            raise M1DataError("split manifest requires non-empty group assignments")
        if self.version == "2" and {"TRAIN", "VALIDATION", "CAL", "TEST"} - {
            p.value for p in normalized.values()
        }:
            raise M1DataError(
                "SplitManifest v2 requires disjoint TRAIN, VALIDATION, CAL, and TEST groups"
            )
        if self.manifest_sha256 != _split_digest(normalized):
            raise M1DataError("split manifest digest does not match its assignments")
        object.__setattr__(self, "assignments", MappingProxyType(normalized))


@dataclass(frozen=True, slots=True)
class M1SourceRun:
    """Exact producer provenance for one immutable operational-history run."""

    scenario_id: str
    scenario_version: str
    seed_set_id: str
    seed_set_version: str
    seed: int
    world_id: str
    simulator_version: str
    scenario_revision_sha256: str
    simulation_run_id: str
    event_history_sha256: str
    simulation_time_unit: str
    event_count: int
    provenance_class: str = "SYNTHETIC"
    oracle_data_included: bool = False

    def __post_init__(self) -> None:
        for field in (
            "scenario_id",
            "scenario_version",
            "seed_set_id",
            "seed_set_version",
            "world_id",
            "simulator_version",
            "simulation_run_id",
            "simulation_time_unit",
        ):
            _nonempty(getattr(self, field), field)
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise M1DataError("source seed must be an integer")
        if (
            isinstance(self.event_count, bool)
            or not isinstance(self.event_count, int)
            or self.event_count < 1
        ):
            raise M1DataError("source event count must be positive")
        revision = self.scenario_revision_sha256
        history = self.event_history_sha256
        if (
            len(revision) != 71
            or not revision.startswith("sha256:")
            or any(character not in "0123456789abcdef" for character in revision[7:])
            or len(history) != 64
            or any(character not in "0123456789abcdef" for character in history)
        ):
            raise M1DataError("source revision and history digests must be SHA-256")
        if (
            self.provenance_class != "SYNTHETIC"
            or self.oracle_data_included is not False
        ):
            raise M1DataError("M1 source runs must exclude Oracle data")


@dataclass(frozen=True, slots=True)
class M1Dataset:
    dataset_version: str
    feature_set_version: str
    label_definition_version: str
    targets: tuple[M1Target, ...]
    split_manifest: SplitManifest
    examples: tuple[M1Example, ...]
    source_runs: tuple[M1SourceRun, ...] = ()

    def __post_init__(self) -> None:
        targets = tuple(self.targets)
        examples = tuple(self.examples)
        source_runs = tuple(self.source_runs)
        for field in (
            "dataset_version",
            "feature_set_version",
            "label_definition_version",
        ):
            _nonempty(getattr(self, field), field)
        if not targets or not examples:
            raise M1DataError("M1 dataset requires target definitions and examples")
        if any(not isinstance(target, M1Target) for target in targets):
            raise M1DataError("target definitions must be typed M1Target values")
        if any(not isinstance(example, M1Example) for example in examples):
            raise M1DataError("examples must be typed M1Example values")
        if any(not isinstance(source, M1SourceRun) for source in source_runs):
            raise M1DataError("source lineage must contain typed M1SourceRun values")
        if len({source.simulation_run_id for source in source_runs}) != len(
            source_runs
        ):
            raise M1DataError("source run identities must be unique")
        target_keys = {target.key for target in targets}
        if len(target_keys) != len(targets):
            raise M1DataError("target definitions must be unique")
        if any(
            target.label_definition_version != self.label_definition_version
            for target in targets
        ):
            raise M1DataError("target and dataset label-definition versions must match")
        exposure_units = {example.exposure_unit for example in examples}
        if len(exposure_units) != 1:
            raise M1DataError(
                "operational exposure units must be uniform within a DatasetVersion"
            )
        sample_ids = [example.sample_id for example in examples]
        if len(sample_ids) != len(set(sample_ids)):
            raise M1DataError("sample IDs must be unique within a DatasetVersion")
        for example in examples:
            if example.split_group_id not in self.split_manifest.assignments:
                raise M1DataError(
                    "sample split group is absent from the frozen SplitManifest"
                )
            if not set(example.outcomes).issubset(target_keys):
                raise M1DataError(
                    "sample contains a target outside the LabelDefinitionVersion"
                )
        object.__setattr__(self, "targets", targets)
        object.__setattr__(self, "examples", examples)
        object.__setattr__(self, "source_runs", source_runs)

    def rows(self, partition: Partition) -> tuple[M1Example, ...]:
        partition = Partition(partition)
        if partition is Partition.FINAL:
            raise FinalPartitionAccessDenied("FINAL partition is sealed")
        return tuple(
            example
            for example in self.examples
            if self.split_manifest.assignments[example.split_group_id] is partition
        )

    def labeled_rows(
        self,
        target: M1Target,
        partition: Partition,
    ) -> tuple[tuple[M1Example, bool], ...]:
        if target not in self.targets:
            raise M1DataError("target is not declared by this DatasetVersion")
        result: list[tuple[M1Example, bool]] = []
        for example in self.rows(partition):
            outcome = example.outcomes.get(target.key)
            if outcome is not None and outcome.value is not None:
                result.append((example, outcome.value))
        return tuple(result)

    def feature_names(self) -> tuple[str, ...]:
        names = tuple(sorted(self.examples[0].features))
        if any(tuple(sorted(row.features)) != names for row in self.examples[1:]):
            raise M1DataError("feature schemas differ within a DatasetVersion")
        return names
