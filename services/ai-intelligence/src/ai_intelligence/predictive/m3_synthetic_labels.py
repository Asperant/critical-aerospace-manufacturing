"""Offline synthetic M3 defect taxonomy and traceable labeling (CHG-150 / WP-ML-004).

Implements Project Lead Decision D constraints:
- Controlled offline synthetic M3 labeling pipeline using a frozen, versioned defect taxonomy.
- Oracle-derived labels remain strictly offline and isolated from online inference inputs.
- Authenticated Vision observations stay separate from synthetic outcome labels.
- Predictions being evaluated may never act as outcome labels.
- Exact component, route visit, operation, revision, world, run, and branch identities are preserved.
- Protected FINAL evaluation and model promotion remain unauthorized.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from ai_intelligence.predictive.m3 import (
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
    M3Partition,
    M3PrevalenceProfile,
    M3SplitManifest,
)

M3_DEFECT_TAXONOMY_VERSION = "m3-defect-taxonomy-v1"
M3_LABEL_DEFINITION_VERSION = "synthetic-defect-present-at-next-inspection-v1"
M3_SYNTHETIC_NOTICE = (
    "SYNTHETIC_OFFLINE_LABELS_NOT_REAL_PRODUCTION_ACCURACY_OR_PROMOTION"
)

ALLOWED_SYNTHETIC_FEATURE_ORIGINS = frozenset(
    {
        M3FeatureOrigin.OBSERVED_OPERATIONAL,
        M3FeatureOrigin.DERIVED_OBSERVED,
        M3FeatureOrigin.HISTORICAL_INSPECTION,
        M3FeatureOrigin.UPSTREAM_M1_OOF,
        M3FeatureOrigin.UPSTREAM_M1_FROZEN,
    }
)

_FORBIDDEN_TEXT_MARKERS = (
    "oracle",
    "prediction:",
    "model-prediction",
    "model_prediction",
    "predicted_probability",
    "vision-observation:",
)


class M3SyntheticLabelError(M3DataError):
    """Raised when an offline synthetic M3 label or taxonomy contract is violated."""


def _require_nonempty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise M3SyntheticLabelError(f"{field_name} must be a non-empty string")
    return value


def _taxonomy_digest(
    taxonomy_version: str, entries: Mapping[str, M3DefectTaxonomyEntry]
) -> str:
    payload = {
        "taxonomy_version": taxonomy_version,
        "entries": {
            key: {
                "defect_family": entries[key].defect_family,
                "description": entries[key].description,
                "severity_tier": entries[key].severity_tier,
                "detection_modality": entries[key].detection_modality,
            }
            for key in sorted(entries)
        },
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class M3DefectTaxonomyEntry:
    """Single immutable defect family entry in the frozen M3 defect taxonomy."""

    defect_family: str
    description: str
    severity_tier: str
    detection_modality: str

    def __post_init__(self) -> None:
        _require_nonempty(self.defect_family, "defect_family")
        _require_nonempty(self.description, "description")
        _require_nonempty(self.severity_tier, "severity_tier")
        _require_nonempty(self.detection_modality, "detection_modality")


@dataclass(frozen=True, slots=True)
class M3DefectTaxonomy:
    """Frozen, versioned M3 defect taxonomy with SHA-256 provenance."""

    taxonomy_version: str
    entries: Mapping[str, M3DefectTaxonomyEntry]
    taxonomy_sha256: str
    frozen: bool = True

    @classmethod
    def build(
        cls,
        taxonomy_version: str,
        items: Sequence[M3DefectTaxonomyEntry],
    ) -> M3DefectTaxonomy:
        _require_nonempty(taxonomy_version, "taxonomy_version")
        if not items:
            raise M3SyntheticLabelError("defect taxonomy requires at least one entry")
        entries: dict[str, M3DefectTaxonomyEntry] = {}
        for item in items:
            if item.defect_family in entries:
                raise M3SyntheticLabelError(
                    f"duplicate defect_family in taxonomy: {item.defect_family}"
                )
            entries[item.defect_family] = item
        digest = _taxonomy_digest(taxonomy_version, entries)
        return cls(
            taxonomy_version=taxonomy_version,
            entries=entries,
            taxonomy_sha256=digest,
            frozen=True,
        )

    def __post_init__(self) -> None:
        _require_nonempty(self.taxonomy_version, "taxonomy_version")
        if not self.frozen:
            raise M3SyntheticLabelError("defect taxonomy must be frozen")
        entries = dict(self.entries)
        if not entries:
            raise M3SyntheticLabelError("defect taxonomy cannot be empty")
        expected = _taxonomy_digest(self.taxonomy_version, entries)
        if self.taxonomy_sha256 != expected:
            raise M3SyntheticLabelError(
                "defect taxonomy SHA-256 digest does not match entries"
            )
        object.__setattr__(self, "entries", MappingProxyType(entries))

    def require_family(self, defect_family: str) -> M3DefectTaxonomyEntry:
        entry = self.entries.get(defect_family)
        if entry is None:
            raise M3SyntheticLabelError(
                f"defect_family {defect_family!r} is not in frozen taxonomy {self.taxonomy_version}"
            )
        return entry


FROZEN_M3_DEFECT_TAXONOMY_V1 = M3DefectTaxonomy.build(
    M3_DEFECT_TAXONOMY_VERSION,
    (
        M3DefectTaxonomyEntry(
            defect_family="surface-defect",
            description="Visible surface discontinuity, scratch, or finish blemish at next inspection.",
            severity_tier="MAJOR",
            detection_modality="VISION_OR_SURFACE_NDT",
        ),
        M3DefectTaxonomyEntry(
            defect_family="dimensional-drift",
            description="Out-of-tolerance geometric feature beyond SPC control bounds.",
            severity_tier="CRITICAL",
            detection_modality="CMM_METROLOGY",
        ),
        M3DefectTaxonomyEntry(
            defect_family="tool-wear-damage",
            description="Chatter, burr, or tool-edge fracture damage caused by degraded tooling.",
            severity_tier="MAJOR",
            detection_modality="SURFACE_AND_PROFILE_INSPECTION",
        ),
        M3DefectTaxonomyEntry(
            defect_family="thermal-distortion",
            description="Thermal warp or fixture stress distortion detected post-operation.",
            severity_tier="CRITICAL",
            detection_modality="LASER_OR_CMM_INSPECTION",
        ),
        M3DefectTaxonomyEntry(
            defect_family="foreign-material",
            description="Contamination or embedded debris identified on part surfaces.",
            severity_tier="MINOR",
            detection_modality="VISUAL_INSPECTION",
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class M3SyntheticSampleSpec:
    """Offline feature/identity specification prior to Oracle outcome pairing."""

    sample_id: str
    world_id: str
    simulation_run_id: str
    branch_id: str
    serialized_component_id: str
    serialized_component_revision: str
    route_visit_id: str
    operation_id: str
    operation_revision: str
    input_revision: str
    prediction_time: int
    feature_cutoff_time: int
    simulation_time_unit: str
    context: M3Context
    features: Mapping[str, M3Feature]
    partition: M3Partition
    vision_observation_id: str | None = None

    def __post_init__(self) -> None:
        for field_name in (
            "sample_id",
            "world_id",
            "simulation_run_id",
            "branch_id",
            "serialized_component_id",
            "serialized_component_revision",
            "route_visit_id",
            "operation_id",
            "operation_revision",
            "input_revision",
            "simulation_time_unit",
        ):
            _require_nonempty(getattr(self, field_name), field_name)
        partition = M3Partition(self.partition)
        if partition is M3Partition.FINAL:
            raise M3FinalPartitionDenied(
                "FINAL partition cannot be synthesized or unlocked by synthetic labeling"
            )
        object.__setattr__(self, "partition", partition)
        if self.vision_observation_id is not None:
            _require_nonempty(self.vision_observation_id, "vision_observation_id")
        features = dict(self.features)
        if not features:
            raise M3SyntheticLabelError(
                "synthetic sample requires operational features"
            )
        for name, feature in features.items():
            _validate_operational_feature(name, feature)
        object.__setattr__(self, "features", MappingProxyType(features))


@dataclass(frozen=True, slots=True)
class M3OracleOutcomeRecord:
    """Isolated offline Oracle or censored outcome record for one bound execution identity."""

    world_id: str
    simulation_run_id: str
    branch_id: str
    serialized_component_id: str
    serialized_component_revision: str
    route_visit_id: str
    operation_id: str
    operation_revision: str
    source: M3LabelSource
    defect_present: bool | None
    defect_family: str | None
    observed_at: int | None
    source_reference: str | None
    derived_from_model_prediction: bool = False

    def __post_init__(self) -> None:
        for field_name in (
            "world_id",
            "simulation_run_id",
            "branch_id",
            "serialized_component_id",
            "serialized_component_revision",
            "route_visit_id",
            "operation_id",
            "operation_revision",
        ):
            _require_nonempty(getattr(self, field_name), field_name)
        source = M3LabelSource(self.source)
        object.__setattr__(self, "source", source)
        if self.derived_from_model_prediction:
            raise M3SyntheticLabelError(
                "outcome labels must never be derived from model predictions"
            )
        if self.source_reference is not None:
            lowered = self.source_reference.strip().lower()
            if (
                lowered.startswith("prediction:")
                or lowered.startswith("model-prediction")
                or lowered.startswith("vision-observation:")
            ):
                raise M3SyntheticLabelError(
                    "label source_reference cannot point to model predictions or Vision observations"
                )


def _validate_operational_feature(name: str, feature: M3Feature) -> None:
    if not isinstance(feature, M3Feature):
        raise M3SyntheticLabelError(f"feature {name!r} must be an M3Feature")
    if feature.origin not in ALLOWED_SYNTHETIC_FEATURE_ORIGINS:
        raise M3SyntheticLabelError(
            f"feature {name!r} uses non-operational origin {feature.origin.value}"
        )
    text = f"{name} {feature.source_reference} {' '.join(feature.derivation_lineage)}".lower()
    for marker in _FORBIDDEN_TEXT_MARKERS:
        if marker in text:
            raise M3SyntheticLabelError(
                f"feature {name!r} contains forbidden Oracle/prediction/Vision marker {marker!r}"
            )


def assert_no_oracle_in_online_input(sample_input: M3Input) -> None:
    """Fail closed if an online inference M3Input leaks Oracle or future fields."""
    if hasattr(sample_input, "label") or hasattr(sample_input, "defect_present"):
        raise M3SyntheticLabelError("online M3Input must never carry outcome labels")
    for name, feature in sample_input.features.items():
        _validate_operational_feature(name, feature)


@dataclass(frozen=True, slots=True)
class M3SyntheticLabelProvenance:
    """Traceable per-sample provenance keeping synthetic labels separate from Vision reads."""

    sample_id: str
    world_id: str
    simulation_run_id: str
    branch_id: str
    serialized_component_id: str
    serialized_component_revision: str
    route_visit_id: str
    operation_id: str
    operation_revision: str
    partition: M3Partition
    label_source: M3LabelSource
    label_source_reference: str | None
    defect_present: bool | None
    defect_family: str | None
    observed_at: int | None
    defect_taxonomy_version: str
    taxonomy_sha256: str
    vision_observation_id: str | None
    vision_kept_separate_from_label: bool = True
    is_synthetic: bool = True
    synthetic_notice: str = M3_SYNTHETIC_NOTICE


@dataclass(frozen=True, slots=True)
class M3SyntheticLabeledBundle:
    """Complete offline synthetic M3 dataset plus governance safety flags."""

    dataset: M3Dataset
    provenance: tuple[M3SyntheticLabelProvenance, ...]
    taxonomy: M3DefectTaxonomy
    is_synthetic: bool = True
    final_evaluation_authorized: bool = False
    model_promotion_authorized: bool = False
    real_world_accuracy_claim_authorized: bool = False
    synthetic_notice: str = M3_SYNTHETIC_NOTICE
    manifest_sha256: str = ""

    def to_manifest_dict(self) -> dict[str, Any]:
        partition_counts: dict[str, int] = {}
        defect_family_counts: dict[str, int] = {}
        for item in self.provenance:
            p_key = item.partition.value
            partition_counts[p_key] = partition_counts.get(p_key, 0) + 1
            if item.defect_family is not None:
                defect_family_counts[item.defect_family] = (
                    defect_family_counts.get(item.defect_family, 0) + 1
                )
        return {
            "contract": "ai.m3-synthetic-label-bundle.v1",
            "dataset_version": self.dataset.dataset_version,
            "feature_set_version": self.dataset.feature_set_version,
            "label_definition_version": self.dataset.label_definition_version,
            "defect_taxonomy_version": self.taxonomy.taxonomy_version,
            "taxonomy_sha256": self.taxonomy.taxonomy_sha256,
            "split_manifest_sha256": self.dataset.split_manifest.manifest_sha256,
            "is_synthetic": self.is_synthetic,
            "synthetic_notice": self.synthetic_notice,
            "final_evaluation_authorized": self.final_evaluation_authorized,
            "model_promotion_authorized": self.model_promotion_authorized,
            "real_world_accuracy_claim_authorized": self.real_world_accuracy_claim_authorized,
            "partition_counts": partition_counts,
            "defect_family_counts": defect_family_counts,
            "manifest_sha256": self.manifest_sha256,
            "provenance": [
                {
                    "sample_id": item.sample_id,
                    "world_id": item.world_id,
                    "simulation_run_id": item.simulation_run_id,
                    "branch_id": item.branch_id,
                    "serialized_component_id": item.serialized_component_id,
                    "serialized_component_revision": item.serialized_component_revision,
                    "route_visit_id": item.route_visit_id,
                    "operation_id": item.operation_id,
                    "operation_revision": item.operation_revision,
                    "partition": item.partition.value,
                    "label_source": item.label_source.value,
                    "label_source_reference": item.label_source_reference,
                    "defect_present": item.defect_present,
                    "defect_family": item.defect_family,
                    "observed_at": item.observed_at,
                    "vision_observation_id": item.vision_observation_id,
                    "vision_kept_separate_from_label": item.vision_kept_separate_from_label,
                }
                for item in self.provenance
            ],
        }


def _bundle_digest(
    dataset: M3Dataset,
    provenance: Sequence[M3SyntheticLabelProvenance],
    taxonomy: M3DefectTaxonomy,
) -> str:
    payload = {
        "dataset_version": dataset.dataset_version,
        "feature_set_version": dataset.feature_set_version,
        "label_definition_version": dataset.label_definition_version,
        "taxonomy_sha256": taxonomy.taxonomy_sha256,
        "split_manifest_sha256": dataset.split_manifest.manifest_sha256,
        "provenance": [
            {
                "sample_id": item.sample_id,
                "component_id": item.serialized_component_id,
                "component_revision": item.serialized_component_revision,
                "route_visit_id": item.route_visit_id,
                "operation_id": item.operation_id,
                "operation_revision": item.operation_revision,
                "world_id": item.world_id,
                "simulation_run_id": item.simulation_run_id,
                "branch_id": item.branch_id,
                "partition": item.partition.value,
                "label_source": item.label_source.value,
                "label_source_reference": item.label_source_reference,
                "defect_present": item.defect_present,
                "defect_family": item.defect_family,
                "observed_at": item.observed_at,
                "vision_observation_id": item.vision_observation_id,
            }
            for item in provenance
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _assert_matching_identity(
    sample: M3SyntheticSampleSpec, outcome: M3OracleOutcomeRecord
) -> None:
    checks = (
        ("world_id", sample.world_id, outcome.world_id),
        ("simulation_run_id", sample.simulation_run_id, outcome.simulation_run_id),
        ("branch_id", sample.branch_id, outcome.branch_id),
        (
            "serialized_component_id",
            sample.serialized_component_id,
            outcome.serialized_component_id,
        ),
        (
            "serialized_component_revision",
            sample.serialized_component_revision,
            outcome.serialized_component_revision,
        ),
        ("route_visit_id", sample.route_visit_id, outcome.route_visit_id),
        ("operation_id", sample.operation_id, outcome.operation_id),
        ("operation_revision", sample.operation_revision, outcome.operation_revision),
    )
    for field_name, left, right in checks:
        if left != right:
            raise M3SyntheticLabelError(
                f"identity binding mismatch between sample and oracle outcome for {field_name}: "
                f"{left!r} != {right!r}"
            )
    if (
        sample.vision_observation_id is not None
        and outcome.source_reference == sample.vision_observation_id
    ):
        raise M3SyntheticLabelError(
            "authenticated Vision observation reference must remain distinct from synthetic outcome label"
        )


def build_synthetic_m3_dataset(
    *,
    dataset_version: str,
    feature_set_version: str,
    split_id: str,
    split_version: str = "2",
    samples: Sequence[tuple[M3SyntheticSampleSpec, M3OracleOutcomeRecord]],
    prevalence_profiles: Mapping[M3Partition, M3PrevalenceProfile],
    taxonomy: M3DefectTaxonomy = FROZEN_M3_DEFECT_TAXONOMY_V1,
    label_definition_version: str = M3_LABEL_DEFINITION_VERSION,
) -> M3SyntheticLabeledBundle:
    """Build an immutable offline synthetic M3 dataset with traceable provenance."""
    if not samples:
        raise M3SyntheticLabelError("at least one sample-outcome pair is required")
    _require_nonempty(label_definition_version, "label_definition_version")
    assignments: dict[str, M3Partition] = {}
    examples: list[M3Example] = []
    provenance_rows: list[M3SyntheticLabelProvenance] = []

    for sample, outcome in samples:
        _assert_matching_identity(sample, outcome)
        existing_partition = assignments.get(sample.serialized_component_id)
        if (
            existing_partition is not None
            and existing_partition is not sample.partition
        ):
            raise M3SyntheticLabelError(
                "component cannot span multiple partitions in one synthetic SplitManifest"
            )
        assignments[sample.serialized_component_id] = sample.partition

        if outcome.defect_present is True:
            if outcome.defect_family is None:
                raise M3SyntheticLabelError(
                    "positive synthetic outcome requires a frozen taxonomy defect_family"
                )
            taxonomy.require_family(outcome.defect_family)
        elif outcome.defect_family is not None:
            raise M3SyntheticLabelError(
                "negative or censored synthetic outcome cannot assert a defect_family"
            )

        m3_input = M3Input(
            sample_id=sample.sample_id,
            component_id=sample.serialized_component_id,
            component_revision=sample.serialized_component_revision,
            simulation_run_id=sample.simulation_run_id,
            world_id=sample.world_id,
            input_revision=sample.input_revision,
            prediction_time=sample.prediction_time,
            feature_cutoff_time=sample.feature_cutoff_time,
            simulation_time_unit=sample.simulation_time_unit,
            context=sample.context,
            features=sample.features,
        )
        assert_no_oracle_in_online_input(m3_input)
        m3_label = M3Label(
            defect_present=outcome.defect_present,
            source=outcome.source,
            observed_at=outcome.observed_at,
            source_reference=outcome.source_reference,
            defect_family=outcome.defect_family,
        )
        examples.append(M3Example(input=m3_input, label=m3_label))
        provenance_rows.append(
            M3SyntheticLabelProvenance(
                sample_id=sample.sample_id,
                world_id=sample.world_id,
                simulation_run_id=sample.simulation_run_id,
                branch_id=sample.branch_id,
                serialized_component_id=sample.serialized_component_id,
                serialized_component_revision=sample.serialized_component_revision,
                route_visit_id=sample.route_visit_id,
                operation_id=sample.operation_id,
                operation_revision=sample.operation_revision,
                partition=sample.partition,
                label_source=outcome.source,
                label_source_reference=outcome.source_reference,
                defect_present=outcome.defect_present,
                defect_family=outcome.defect_family,
                observed_at=outcome.observed_at,
                defect_taxonomy_version=taxonomy.taxonomy_version,
                taxonomy_sha256=taxonomy.taxonomy_sha256,
                vision_observation_id=sample.vision_observation_id,
            )
        )

    manifest = M3SplitManifest.build(
        split_id=split_id,
        version=split_version,
        assignments=assignments,
        prevalence_profiles=prevalence_profiles,
    )
    dataset = M3Dataset(
        dataset_version=dataset_version,
        feature_set_version=feature_set_version,
        label_definition_version=label_definition_version,
        defect_taxonomy_version=taxonomy.taxonomy_version,
        split_manifest=manifest,
        examples=tuple(examples),
    )
    prov_tuple = tuple(provenance_rows)
    return M3SyntheticLabeledBundle(
        dataset=dataset,
        provenance=prov_tuple,
        taxonomy=taxonomy,
        manifest_sha256=_bundle_digest(dataset, prov_tuple, taxonomy),
    )
