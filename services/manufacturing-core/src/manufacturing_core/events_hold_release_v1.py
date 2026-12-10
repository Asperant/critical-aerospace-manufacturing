"""Core-owned committed material-hold release event, version 1."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from manufacturing_core.events_v1 import (
    EntityReference,
    _CoreEvent,
)

Identity = Annotated[str, StringConstraints(strict=True, pattern=r"^\S+$")]
PositiveVersion = Annotated[int, Field(gt=0)]


class MaterialHoldReleasedPayloadV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_type: Literal["production.material-hold-released"]
    schema_version: Literal[1]
    aggregate_type: Literal["Lot"]
    aggregate_id: Identity
    aggregate_version: PositiveVersion
    lot_id: Identity
    lot_revision: Identity
    hold_id: Identity
    target_material_scope: Literal["LOT"]
    release_reason: Annotated[str, StringConstraints(strict=True, min_length=1)]
    released_by_command_id: Identity
    actor_id: Identity | None

    @model_validator(mode="after")
    def identity_matches_aggregate(self) -> MaterialHoldReleasedPayloadV1:
        if self.aggregate_id != self.lot_id:
            raise ValueError("lot_id must equal aggregate_id")
        return self


class MaterialHoldReleasedEventV1(_CoreEvent):
    event_type: Literal["production.material-hold-released"]
    schema_version: Literal[1]
    payload: MaterialHoldReleasedPayloadV1

    @model_validator(mode="after")
    def payload_is_bound(self) -> MaterialHoldReleasedEventV1:
        if self.entity_refs != (
            EntityReference(
                entity_type="Lot",
                id=self.payload.aggregate_id,
                revision=self.payload.lot_revision,
            ),
        ):
            raise ValueError("entity reference is not bound to payload")
        if self.causation_id != self.payload.released_by_command_id:
            raise ValueError("release command causality is not bound to payload")
        return self
