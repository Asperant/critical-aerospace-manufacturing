"""Validated publication boundary for the common PredictionGenerated contract."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from cap_contracts import BoundaryValidator, EventEnvelope, SimulationTime

PREDICTION_CONTRACT_ID = "ai.prediction.v1"
PREDICTION_EVENT_TYPE = "PredictionGenerated"
PREDICTION_SUBJECT = "ai.prediction.v1"
PREDICTION_PRODUCER = "ai-intelligence"


class PredictionPublicationError(ValueError):
    """A prediction cannot be safely bound to its event metadata and published."""


class EventPublisher(Protocol):
    """Transport port compatible with the platform's async publisher adapters."""

    async def publish(self, subject: str, data: bytes, *, message_id: str) -> Any: ...


class JetStreamContext(Protocol):
    """Small subset of NATS JetStreamContext used by the adapter."""

    async def publish(
        self, subject: str, payload: bytes, *, headers: Mapping[str, str]
    ) -> Any: ...


class JetStreamEventPublisher:
    """Adapt a connected JetStream context and preserve event-ID deduplication."""

    def __init__(self, jetstream: JetStreamContext) -> None:
        self._jetstream = jetstream

    async def publish(self, subject: str, data: bytes, *, message_id: str) -> Any:
        return await self._jetstream.publish(
            subject, data, headers={"Nats-Msg-Id": message_id}
        )


def _utc_instant(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise PredictionPublicationError(f"{field}: UTC instant required")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise PredictionPublicationError(f"{field}: invalid UTC instant") from None
    if parsed.utcoffset() != UTC.utcoffset(parsed):
        raise PredictionPublicationError(f"{field}: UTC instant required")
    return parsed


def validate_prediction_semantics(payload: Mapping[str, object]) -> None:
    """Check cross-field rules that are clearer than JSON Schema constraints."""
    prediction_time = payload.get("prediction_time")
    if not isinstance(prediction_time, Mapping):
        raise PredictionPublicationError("prediction_time: object required")
    if prediction_time.get("clock") == "UTC":
        _utc_instant(prediction_time.get("value"), "prediction_time.value")
    elif prediction_time.get("clock") == "SIMULATION":
        value = prediction_time.get("value")
        if (
            not isinstance(value, int | float)
            or isinstance(value, bool)
            or not math.isfinite(value)
        ):
            raise PredictionPublicationError(
                "prediction_time: finite simulation value required"
            )

    uncertainty = payload.get("uncertainty")
    if not isinstance(uncertainty, Mapping):
        raise PredictionPublicationError("uncertainty: object required")
    kind = uncertainty.get("kind")
    if kind == "PREDICTION_INTERVAL":
        lower = uncertainty.get("lower")
        upper = uncertainty.get("upper")
        if (
            not isinstance(lower, int | float)
            or isinstance(lower, bool)
            or not isinstance(upper, int | float)
            or isinstance(upper, bool)
        ):
            raise PredictionPublicationError("uncertainty: numeric bounds required")
        if lower > upper:
            raise PredictionPublicationError("uncertainty: lower exceeds upper")
    if kind == "CALIBRATED_PROBABILITY":
        value = payload.get("value")
        probability = uncertainty.get("probability")
        if not isinstance(value, Mapping) or value.get("kind") != "PROBABILITY":
            raise PredictionPublicationError(
                "uncertainty: calibrated probability requires probability value"
            )
        if value.get("value") != probability:
            raise PredictionPublicationError(
                "uncertainty: calibrated probability does not match value"
            )
    if kind == "QUANTILE_DISTRIBUTION":
        quantiles = uncertainty.get("quantiles")
        if not isinstance(quantiles, list) or not quantiles:
            raise PredictionPublicationError("uncertainty: quantile list required")
        prior_probability: float | None = None
        prior_value: float | None = None
        for item in quantiles:
            if not isinstance(item, Mapping):
                raise PredictionPublicationError(
                    "uncertainty: quantile object required"
                )
            probability = item.get("quantile")
            value = item.get("value")
            if not isinstance(probability, int | float) or isinstance(
                probability, bool
            ):
                raise PredictionPublicationError(
                    "uncertainty: numeric quantile required"
                )
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise PredictionPublicationError("uncertainty: numeric value required")
            if prior_probability is not None and probability <= prior_probability:
                raise PredictionPublicationError(
                    "uncertainty: quantile probabilities must increase"
                )
            if prior_value is not None and value < prior_value:
                raise PredictionPublicationError(
                    "uncertainty: quantile values must not decrease"
                )
            prior_probability = float(probability)
            prior_value = float(value)

    generated = _utc_instant(payload.get("generated_at"), "generated_at")
    valid_until = payload.get("valid_until")
    if (
        valid_until is not None
        and _utc_instant(valid_until, "valid_until") <= generated
    ):
        raise PredictionPublicationError("valid_until: must be after generated_at")


class PredictionEventPublisher:
    """Validate payload and exact event bindings before calling an injected port.

    This class does not create durable outbox state or claim a transport ACK is
    business-effect evidence. The deployment composition supplies the publisher.
    """

    def __init__(self, publisher: EventPublisher, validator: BoundaryValidator) -> None:
        if validator.contract_id != PREDICTION_CONTRACT_ID:
            raise ValueError("validator must use ai.prediction.v1")
        self._publisher = publisher
        self._validator = validator

    async def publish(
        self, envelope: EventEnvelope, prediction: Mapping[str, object]
    ) -> None:
        """Publish one schema-valid PredictionGenerated event through the port."""
        if not isinstance(envelope, EventEnvelope):
            raise PredictionPublicationError("envelope: typed EventEnvelope required")
        if not isinstance(prediction, Mapping):
            raise PredictionPublicationError("payload: object required")
        payload = dict(prediction)
        if (
            envelope.event_type != PREDICTION_EVENT_TYPE
            or envelope.schema_version != 1
            or envelope.producer != PREDICTION_PRODUCER
        ):
            raise PredictionPublicationError(
                "envelope: prediction event binding mismatch"
            )

        self._validator.validate(payload, role="producer")
        validate_prediction_semantics(payload)
        self._validate_context_binding(envelope, payload)

        try:
            data = json.dumps(
                {"envelope": envelope.to_mapping(), "payload": payload},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError):
            raise PredictionPublicationError("payload: strict JSON required") from None
        await self._publisher.publish(
            PREDICTION_SUBJECT, data, message_id=str(envelope.event_id)
        )

    @staticmethod
    def _validate_context_binding(
        envelope: EventEnvelope, payload: Mapping[str, object]
    ) -> None:
        context = payload["input_context"]
        target = payload["target_entity"]
        if not isinstance(context, Mapping) or not isinstance(target, Mapping):
            raise PredictionPublicationError(
                "payload: input context and target required"
            )
        if context["world_id"] != envelope.world_id:
            raise PredictionPublicationError(
                "input_context: world does not match envelope"
            )

        target_ref = (
            target["entity_type"],
            target["entity_id"],
            target["entity_revision"],
        )
        refs = tuple(
            (ref.entity_type, ref.id, ref.revision) for ref in envelope.entity_refs
        )
        if refs.count(target_ref) != 1:
            raise PredictionPublicationError(
                "target_entity: reference does not match envelope"
            )

        prediction_time = payload["prediction_time"]
        if not isinstance(prediction_time, Mapping):
            raise PredictionPublicationError("prediction_time: object required")
        if prediction_time["clock"] == "SIMULATION":
            if prediction_time["simulation_run_id"] != context["simulation_run_id"]:
                raise PredictionPublicationError(
                    "prediction_time: simulation run does not match input context"
                )
        elif (
            isinstance(envelope.occurred_at, SimulationTime)
            and envelope.occurred_at.simulation_run_id != context["simulation_run_id"]
        ):
            raise PredictionPublicationError(
                "envelope: simulation run does not match input context"
            )
