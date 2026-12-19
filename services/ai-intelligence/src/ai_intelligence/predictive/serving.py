"""Bounded common runtime for publishing typed M1/M2/M3 predictions.

Model adapters own loading and inference for their governed ModelPackage. This
module supplies one dispatch and publication boundary; it does not promote a
package, grant action authority, or turn transport acknowledgement into a
business effect.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Protocol

from cap_contracts import EventEnvelope

from ..prediction import PredictionEventPublisher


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
