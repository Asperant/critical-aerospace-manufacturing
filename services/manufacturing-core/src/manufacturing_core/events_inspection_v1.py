"""Core-owned ``InspectionRequested`` event model (CHG-153 / WP-VIS-001)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from manufacturing_core.events_v1 import (
    EntityReference,
    Identity,
    _CoreEvent,
)


class InspectionSubjectV1(BaseModel):
    """Exact subject shape required by Vision ``inspection.requested.v1``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    lot_id: Identity
    lot_revision: Identity
    serialized_component_id: Identity
    serialized_component_revision: Identity
    route_visit_id: Identity


class InspectionRequestedPayloadV1(BaseModel):
    """Canonical ``InspectionRequested`` payload matching ``vision_service.request.InspectionWork``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    inspection_request_id: Identity
    inspection_run_id: Identity
    world_id: Identity
    subject: InspectionSubjectV1
    artifact: dict[str, Any]

    @model_validator(mode="after")
    def validate_artifact_binding(self) -> InspectionRequestedPayloadV1:
        artifact = self.artifact
        if (
            artifact.get("schema") or artifact.get("schema_version")
        ) != "cap.artifact-ref/v1":
            raise ValueError("artifact must use cap.artifact-ref/v1 schema_version")
        if str(artifact.get("artifact_class", "")).upper() == "ORACLE":
            raise ValueError(
                "ORACLE artifacts cannot enter operational Vision inspection"
            )
        context = artifact.get("context")
        if not isinstance(context, Mapping) or context.get("world_id") != self.world_id:
            raise ValueError("artifact.context.world_id must match payload world_id")
        return self


class InspectionRequestedEventV1(_CoreEvent):
    """Core transactional outbox envelope for ``InspectionRequested``."""

    event_type: Literal["InspectionRequested"]
    schema_version: Literal[1]
    payload: InspectionRequestedPayloadV1

    @model_validator(mode="after")
    def payload_is_bound(self) -> InspectionRequestedEventV1:
        if self.world_id != self.payload.world_id:
            raise ValueError("envelope world_id must equal payload.world_id")
        sub = self.payload.subject
        expected_refs = (
            EntityReference(
                entity_type="SerializedComponent",
                id=sub.serialized_component_id,
                revision=sub.serialized_component_revision,
            ),
            EntityReference(
                entity_type="Lot",
                id=sub.lot_id,
                revision=sub.lot_revision,
            ),
        )
        if self.entity_refs != expected_refs:
            raise ValueError(
                "entity_refs must bind SerializedComponent and Lot revisions"
            )
        return self
