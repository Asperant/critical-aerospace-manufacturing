"""Bounded common runtime for publishing typed M1/M2/M3 predictions.

Model adapters own loading and inference for their governed ModelPackage. This
module supplies one dispatch and publication boundary; it does not promote a
package, grant action authority, or turn transport acknowledgement into a
business effect.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Literal, Protocol
from uuid import uuid4

from cap_contracts import EventEnvelope

from ..prediction import PredictionEventPublisher
from .m2 import M2Example, M2Feature, M2Outcome
from .m2_model_package import LoadedM2ModelPackage
from .m3 import M3Input
from .m3_model_package import LoadedM3ModelPackage
from .model_package import LoadedM1ModelPackage


class PredictionType(StrEnum):
    """Canonical model families exposed by IC-AI-002."""

    M1 = "M1"
    M2 = "M2"
    M3 = "M3"


class PredictionAdapter(Protocol):
    """Inference port for one model family and its governed ModelPackage."""

    def predict(self, inputs: object) -> Mapping[str, object]: ...


class PredictionServingError(ValueError):
    """A request cannot be safely dispatched or published as a prediction."""


@dataclass(frozen=True, slots=True)
class M1PredictionInput:
    """Trusted, revision-bound input supplied by the application feature path."""

    target_key: str
    features: Mapping[str, float]
    entity_type: Literal["Machine", "Lot", "SerializedComponent"]
    entity_id: str
    entity_revision: str
    world_id: str
    input_revision: str
    prediction_time: Mapping[str, str | int | float]
    simulation_run_id: str | None
    inference_policy_version: str
    base_twin_revision: str | None = None
    valid_until: str | None = None
    preprocessing_version: str | None = None

    def __post_init__(self) -> None:
        for field in (
            "target_key",
            "entity_id",
            "entity_revision",
            "world_id",
            "input_revision",
            "inference_policy_version",
        ):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise PredictionServingError(f"{field} must be non-empty")
        if (
            not isinstance(self.features, Mapping)
            or not self.features
            or any(
                not isinstance(name, str)
                or not name.strip()
                or isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(float(value))
                for name, value in self.features.items()
            )
        ):
            raise PredictionServingError("features must be finite named numbers")
        if not isinstance(self.prediction_time, Mapping):
            raise PredictionServingError("prediction_time must be a typed clock value")
        object.__setattr__(self, "features", MappingProxyType(dict(self.features)))
        object.__setattr__(
            self, "prediction_time", MappingProxyType(dict(self.prediction_time))
        )
        if self.simulation_run_id is not None and not self.simulation_run_id.strip():
            raise PredictionServingError("simulation_run_id must be non-empty or None")


class M1PredictionAdapter:
    """Adapt a verified M1 ModelPackage to the common prediction payload."""

    def __init__(self, package: LoadedM1ModelPackage) -> None:
        self._package = package

    def predict(self, inputs: object) -> Mapping[str, object]:
        if not isinstance(inputs, M1PredictionInput):
            raise PredictionServingError(
                "M1 prediction input must be trusted and typed"
            )
        estimates = self._package.predictor.predict(inputs.features)
        matches = [
            item
            for item in estimates
            if f"{item.target_kind.value}@{item.horizon_id}" == inputs.target_key
        ]
        if len(matches) != 1:
            raise PredictionServingError(
                "M1 target key is not in the loaded ModelPackage"
            )
        estimate = matches[0]
        prediction_time = dict(inputs.prediction_time)
        if (
            prediction_time.get("clock") == "SIMULATION"
            and prediction_time.get("simulation_run_id") != inputs.simulation_run_id
        ):
            raise PredictionServingError(
                "prediction simulation run does not match input context"
            )
        return {
            "event_type": "PredictionGenerated",
            "schema_version": 1,
            "prediction_id": str(uuid4()),
            "prediction_type": PredictionType.M1.value,
            "target": estimate.target_kind.value,
            "target_entity": {
                "entity_type": inputs.entity_type,
                "entity_id": inputs.entity_id,
                "entity_revision": inputs.entity_revision,
            },
            "prediction_time": prediction_time,
            "horizon": estimate.horizon_id,
            "result_status": "PREDICTED",
            "value": {"kind": "PROBABILITY", "value": estimate.probability},
            "uncertainty": {
                "kind": "CALIBRATED_PROBABILITY",
                "probability": estimate.probability,
            },
            "model_identity": {
                "model_version": self._package.model_version,
                "model_package_sha256": self._package.package_sha256,
                "feature_set_version": self._package.feature_set_version,
                "calibration_version": estimate.calibration_version,
                "prediction_schema_version": self._package.prediction_schema_version,
            },
            "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "valid_until": inputs.valid_until,
            "input_context": {
                "world_id": inputs.world_id,
                "input_revision": inputs.input_revision,
                "base_twin_revision": inputs.base_twin_revision,
                "simulation_run_id": inputs.simulation_run_id,
            },
            "input_quality": "COMPLETE",
            "provenance": {
                "inference_policy_version": inputs.inference_policy_version,
                "preprocessing_version": inputs.preprocessing_version,
            },
        }


@dataclass(frozen=True, slots=True)
class M2PredictionInput:
    """Inference-only M2 input; it carries no completion outcome or label."""

    lot_id: str
    lot_revision: str
    world_id: str
    input_revision: str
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
    inference_policy_version: str | None = None
    base_twin_revision: str | None = None
    valid_until: str | None = None
    input_quality: Literal["COMPLETE", "DEGRADED"] = "COMPLETE"

    def __post_init__(self) -> None:
        for field in (
            "lot_id",
            "lot_revision",
            "world_id",
            "input_revision",
            "simulation_run_id",
            "simulation_time_unit",
            "route_position",
            "product_family",
        ):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise PredictionServingError(f"{field} must be non-empty")
        if isinstance(self.prediction_time, bool) or not isinstance(
            self.prediction_time, int
        ):
            raise PredictionServingError("prediction_time must be an integer tick")
        if isinstance(self.feature_cutoff_time, bool) or not isinstance(
            self.feature_cutoff_time, int
        ):
            raise PredictionServingError("feature_cutoff_time must be an integer tick")
        if self.feature_cutoff_time > self.prediction_time:
            raise PredictionServingError("feature cutoff cannot exceed prediction time")
        if not isinstance(self.nominal_remaining_work, M2Feature):
            raise PredictionServingError("nominal remaining work must be typed")
        if not isinstance(self.features, Mapping) or any(
            not isinstance(name, str) or not isinstance(value, M2Feature)
            for name, value in self.features.items()
        ):
            raise PredictionServingError("M2 features must be a typed mapping")
        if not self.features:
            raise PredictionServingError("M2 inference requires observed features")
        if self.input_quality not in {"COMPLETE", "DEGRADED"}:
            raise PredictionServingError("input_quality is invalid")
        object.__setattr__(self, "features", MappingProxyType(dict(self.features)))

    def to_example(self) -> M2Example:
        """Create the model's point-in-time shape with a censored, unused label."""
        return M2Example(
            sample_id=f"inference:{self.lot_id}:{self.simulation_run_id}:{self.input_revision}",
            lot_id=self.lot_id,
            simulation_run_id=self.simulation_run_id,
            prediction_time=self.prediction_time,
            feature_cutoff_time=self.feature_cutoff_time,
            simulation_time_unit=self.simulation_time_unit,
            route_position=self.route_position,
            product_family=self.product_family,
            nominal_remaining_work=self.nominal_remaining_work,
            due_date=self.due_date,
            due_date_known_at=self.due_date_known_at,
            features=self.features,
            outcome=M2Outcome(None),
        )


class M2PredictionAdapter:
    """Serve a digest-verified M2 package through PredictionGenerated v1."""

    def __init__(self, package: LoadedM2ModelPackage) -> None:
        self._package = package

    def predict(self, inputs: object) -> Mapping[str, object]:
        if not isinstance(inputs, M2PredictionInput):
            raise PredictionServingError("M2 prediction input must be typed")
        prediction = self._package.predictor.predict(inputs.to_example())
        return {
            "event_type": "PredictionGenerated",
            "schema_version": 1,
            "prediction_id": str(uuid4()),
            "prediction_type": PredictionType.M2.value,
            "target": "remaining-cycle-time",
            "target_entity": {
                "entity_type": "Lot",
                "entity_id": inputs.lot_id,
                "entity_revision": inputs.lot_revision,
            },
            "prediction_time": {
                "clock": "SIMULATION",
                "value": inputs.prediction_time,
                "unit": inputs.simulation_time_unit,
                "simulation_run_id": inputs.simulation_run_id,
            },
            "horizon": "until-completion",
            "result_status": "PREDICTED",
            "value": {
                "kind": "SCALAR",
                "value": prediction.remaining_cycle_time,
                "unit": inputs.simulation_time_unit,
            },
            "uncertainty": {
                "kind": "PREDICTION_INTERVAL",
                "lower": prediction.remaining_cycle_time_lower,
                "upper": prediction.remaining_cycle_time_upper,
                "coverage_level": prediction.coverage_level,
                "unit": inputs.simulation_time_unit,
            },
            "model_identity": {
                "model_version": self._package.model_version,
                "model_package_sha256": self._package.package_sha256,
                "feature_set_version": self._package.feature_set_version,
                "calibration_version": self._package.calibration_version,
                "prediction_schema_version": "ai.prediction.v1",
            },
            "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "valid_until": inputs.valid_until,
            "input_context": {
                "world_id": inputs.world_id,
                "input_revision": inputs.input_revision,
                "base_twin_revision": inputs.base_twin_revision,
                "simulation_run_id": inputs.simulation_run_id,
            },
            "input_quality": inputs.input_quality,
            "provenance": {
                "inference_policy_version": inputs.inference_policy_version,
                "preprocessing_version": None,
            },
        }


class M3PredictionAdapter:
    """Serve a digest-verified M3 package through PredictionGenerated v1."""

    def __init__(self, package: LoadedM3ModelPackage) -> None:
        self._package = package

    def predict(self, inputs: object) -> Mapping[str, object]:
        if not isinstance(inputs, M3Input):
            raise PredictionServingError("M3 prediction input must be typed")
        prediction = self._package.predictor.predict(
            inputs,
            model_version=self._package.model_version,
            model_package_sha256=self._package.package_sha256,
        )
        return {
            "event_type": "PredictionGenerated",
            "schema_version": 1,
            "prediction_id": str(uuid4()),
            "prediction_type": PredictionType.M3.value,
            "target": "pre-inspection-quality-risk",
            "target_entity": {
                "entity_type": "SerializedComponent",
                "entity_id": prediction.component_id,
                "entity_revision": prediction.component_revision,
            },
            "prediction_time": {
                "clock": "SIMULATION",
                "value": prediction.prediction_time,
                "unit": inputs.simulation_time_unit,
                "simulation_run_id": prediction.simulation_run_id,
            },
            "horizon": prediction.horizon,
            "result_status": "PREDICTED",
            "value": {
                "kind": "PROBABILITY",
                "value": prediction.risk_probability,
            },
            "uncertainty": {
                "kind": "CALIBRATED_PROBABILITY",
                "probability": prediction.risk_probability,
            },
            "model_identity": {
                "model_version": prediction.model_version,
                "model_package_sha256": prediction.model_package_sha256,
                "feature_set_version": prediction.feature_set_version,
                "calibration_version": prediction.calibration_version,
                "prediction_schema_version": "ai.prediction.v1",
            },
            "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "valid_until": None,
            "input_context": {
                "world_id": prediction.world_id,
                "input_revision": prediction.input_revision,
                "base_twin_revision": None,
                "simulation_run_id": prediction.simulation_run_id,
            },
            "input_quality": "COMPLETE",
            "provenance": {
                "inference_policy_version": None,
                "preprocessing_version": None,
            },
        }


class PredictionRuntime:
    """Route inference through the single versioned prediction event boundary."""

    def __init__(
        self,
        adapters: Mapping[PredictionType | str, PredictionAdapter],
        publisher: PredictionEventPublisher,
    ) -> None:
        normalized: dict[PredictionType, PredictionAdapter] = {}
        for raw_type, adapter in adapters.items():
            try:
                model_type = PredictionType(raw_type)
            except ValueError:
                raise PredictionServingError(
                    f"unsupported prediction type: {raw_type}"
                ) from None
            if model_type in normalized:
                raise PredictionServingError(
                    f"duplicate prediction adapter: {model_type.value}"
                )
            if not callable(getattr(adapter, "predict", None)):
                raise PredictionServingError(
                    f"prediction adapter is invalid: {model_type.value}"
                )
            normalized[model_type] = adapter
        self._adapters = normalized
        self._publisher = publisher

    async def predict_and_publish(
        self,
        model_type: PredictionType | str,
        inputs: object,
        envelope: EventEnvelope,
    ) -> Mapping[str, object]:
        """Run one adapter and publish only its matching, schema-valid output.

        The adapter must return the common IC-AI-002 payload, including exact
        ModelPackage identity and input context. The publisher validates the
        schema, event metadata, world, target revision, and simulation run.
        """
        try:
            selected = PredictionType(model_type)
        except ValueError:
            raise PredictionServingError(
                f"unsupported prediction type: {model_type}"
            ) from None
        adapter = self._adapters.get(selected)
        if adapter is None:
            raise PredictionServingError(
                f"no governed inference adapter registered for {selected.value}"
            )

        payload = adapter.predict(inputs)
        if not isinstance(payload, Mapping):
            raise PredictionServingError("adapter output must be a prediction object")
        if payload.get("prediction_type") != selected.value:
            raise PredictionServingError(
                "adapter output prediction_type does not match selected adapter"
            )

        # Copy at the boundary so a caller cannot mutate the object while the
        # async publisher serializes it. PredictionEventPublisher performs the
        # canonical schema and exact envelope/context checks before I/O.
        published_payload = dict(payload)
        await self._publisher.publish(envelope, published_payload)
        return published_payload
