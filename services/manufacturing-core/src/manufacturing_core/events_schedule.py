"""Core-owned versioned schedule activation event envelope."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from manufacturing_core.events_v1 import EntityReference, _CoreEvent

Identity = Annotated[str, StringConstraints(strict=True, pattern=r"^\S+$")]
Digest = Annotated[
    str, StringConstraints(strict=True, pattern=r"^sha256:[0-9a-f]{64}$")
]
PositiveVersion = Annotated[int, Field(gt=0)]


class ScheduleActivatedPayloadV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_type: Literal["planning.schedule-activated"]
    schema_version: Literal[1]
    aggregate_type: Literal["Schedule"]
    aggregate_id: Identity
    aggregate_version: PositiveVersion
    world_id: Identity
    activation_id: Identity
    proposal_id: Identity
    schedule_id: Identity
    schedule_revision: Identity
    run_id: Identity
    branch_id: Identity
    source_revision: Identity
    source_digest: Digest
    validator_evidence_id: Identity
    validator_evidence_digest: Digest
    approval_id: Identity
    approver_id: Identity
    policy_revision: Identity

    @model_validator(mode="after")
    def schedule_is_aggregate(self) -> ScheduleActivatedPayloadV1:
        if self.aggregate_id != self.schedule_id:
            raise ValueError("schedule_id must equal aggregate_id")
        return self


class ScheduleActivatedEventV1(_CoreEvent):
    event_type: Literal["planning.schedule-activated"]
    schema_version: Literal[1]
    payload: ScheduleActivatedPayloadV1

    @model_validator(mode="after")
    def payload_is_bound(self) -> ScheduleActivatedEventV1:
        if self.entity_refs != (
            EntityReference(
                entity_type="Schedule",
                id=self.payload.schedule_id,
                revision=self.payload.schedule_revision,
            ),
        ):
            raise ValueError("entity reference is not bound to payload")
        if self.world_id != self.payload.world_id:
            raise ValueError("event world is not bound to payload")
        return self


class ScheduleInvalidatedPayloadV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_type: Literal["planning.schedule-invalidated"]
    schema_version: Literal[1]
    aggregate_type: Literal["Schedule"]
    aggregate_id: Identity
    aggregate_version: PositiveVersion
    world_id: Identity
    activation_id: Identity
    schedule_id: Identity
    schedule_revision: Identity
    activated_source_revision: Identity
    current_source_revision: Identity
    reason: Identity

    @model_validator(mode="after")
    def schedule_is_aggregate(self) -> ScheduleInvalidatedPayloadV1:
        if self.aggregate_id != self.schedule_id:
            raise ValueError("schedule_id must equal aggregate_id")
        return self


class ScheduleInvalidatedEventV1(_CoreEvent):
    event_type: Literal["planning.schedule-invalidated"]
    schema_version: Literal[1]
    payload: ScheduleInvalidatedPayloadV1

    @model_validator(mode="after")
    def payload_is_bound(self) -> ScheduleInvalidatedEventV1:
        if self.world_id != self.payload.world_id:
            raise ValueError("event world is not bound to payload")
        if self.entity_refs != (
            EntityReference(
                entity_type="Schedule",
                id=self.payload.schedule_id,
                revision=self.payload.schedule_revision,
            ),
        ):
            raise ValueError("entity reference is not bound to payload")
        return self
