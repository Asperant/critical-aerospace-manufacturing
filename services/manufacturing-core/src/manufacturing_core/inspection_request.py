"""Core-owned canonical producer for Vision ``InspectionRequested`` outbox events (CHG-153)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import DictRow

from manufacturing_core.domain import Lot, SerializedComponent
from manufacturing_core.events_inspection_v1 import (
    InspectionRequestedEventV1,
    InspectionRequestedPayloadV1,
    InspectionSubjectV1,
)
from manufacturing_core.events_v1 import (
    EntityReference,
    UtcOccurrence,
    new_trace_id,
)
from manufacturing_core.outbox import OutboxRecord, OutboxRepository
from manufacturing_core.repository import CoreRepository


class InspectionRequestError(ValueError):
    """Raised when a Vision inspection request fails canonical Core or artifact invariants."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


@dataclass(frozen=True, slots=True)
class CoreInspectionRequestCommand:
    """Validated producer input bound to world/run/branch and canonical Core revisions."""

    idempotency_key: str
    world_id: str
    simulation_run_id: str
    branch_id: str
    inspection_request_id: str
    inspection_run_id: str
    lot_id: str
    lot_revision: str
    serialized_component_id: str
    serialized_component_revision: str
    route_visit_id: str
    artifact: Mapping[str, Any]
    correlation_id: str
    causation_id: str | None = None
    trace_id: str | None = None


def deterministic_inspection_outbox_id(world_id: str, idempotency_key: str) -> str:
    """Return an immutable UUID5 outbox identity for idempotent inspection request delivery."""
    return str(
        uuid5(
            NAMESPACE_URL,
            f"cap-core/inspection-request/{world_id.strip()}/{idempotency_key.strip()}",
        )
    )


def _validate_artifact_binding(
    artifact: Mapping[str, Any],
    *,
    world_id: str,
    simulation_run_id: str,
    branch_id: str,
) -> dict[str, Any]:
    copied = dict(artifact)
    context = copied.get("context")
    if not isinstance(context, Mapping):
        raise InspectionRequestError(
            "ARTIFACT_CONTEXT_MISSING", "artifact.context object required"
        )
    if context.get("world_id") != world_id:
        raise InspectionRequestError(
            "ARTIFACT_WORLD_MISMATCH", "artifact world mismatch"
        )
    if context.get("simulation_run_id") not in (None, simulation_run_id):
        raise InspectionRequestError(
            "ARTIFACT_RUN_MISMATCH", "artifact simulation_run_id mismatch"
        )
    if context.get("branch_id") not in (None, branch_id):
        raise InspectionRequestError(
            "ARTIFACT_BRANCH_MISMATCH", "artifact branch_id mismatch"
        )
    if str(copied.get("artifact_class", "")).upper() == "ORACLE":
        raise InspectionRequestError(
            "ORACLE_ARTIFACT_FORBIDDEN", "Oracle artifact rejected"
        )
    return copied


class CoreInspectionRequestProducer:
    """Enqueues canonical Vision ``InspectionRequested`` events from verified Core entities."""

    def __init__(self, connection: psycopg.Connection[DictRow]) -> None:
        self._conn = connection
        self._repo = CoreRepository(connection)
        self._outbox = OutboxRepository(connection)

    def request_inspection(
        self,
        command: CoreInspectionRequestCommand,
        *,
        occurred_at: datetime,
    ) -> OutboxRecord:
        """Verify canonical Core identity/revision/hold state and insert outbox event."""
        if self._conn.info.transaction_status != TransactionStatus.INTRANS:
            raise InspectionRequestError(
                "TRANSACTION_REQUIRED",
                "active caller transaction required for durable outbox insert",
            )
        if not command.idempotency_key.strip():
            raise InspectionRequestError(
                "IDEMPOTENCY_KEY_REQUIRED", "non-empty key required"
            )
        if not command.simulation_run_id.strip() or not command.branch_id.strip():
            raise InspectionRequestError(
                "RUN_BRANCH_REQUIRED",
                "explicit simulation_run_id and branch_id are required",
            )

        outbox_id = deterministic_inspection_outbox_id(
            command.world_id, command.idempotency_key
        )
        lot = self._repo.get(Lot, command.lot_id)
        if lot is None:
            raise InspectionRequestError("LOT_NOT_FOUND", command.lot_id)
        if lot.revision != command.lot_revision:
            raise InspectionRequestError(
                "LOT_REVISION_MISMATCH",
                f"{command.lot_revision!r} != {lot.revision!r}",
            )
        held = self._conn.execute(
            "SELECT 1 FROM core.material_hold WHERE lot_id = %s AND status = 'ACTIVE' LIMIT 1",
            (command.lot_id,),
        ).fetchone()
        if held is not None:
            raise InspectionRequestError(
                "HOLD_ACTIVE", f"lot {command.lot_id} has active hold"
            )

        component = self._repo.get(SerializedComponent, command.serialized_component_id)
        if component is None:
            raise InspectionRequestError(
                "COMPONENT_NOT_FOUND", command.serialized_component_id
            )
        if component.lot_id != command.lot_id:
            raise InspectionRequestError(
                "COMPONENT_LOT_MISMATCH",
                f"component {command.serialized_component_id} belongs to lot {component.lot_id}",
            )
        if component.revision != command.serialized_component_revision:
            raise InspectionRequestError(
                "COMPONENT_REVISION_MISMATCH",
                f"{command.serialized_component_revision!r} != {component.revision!r}",
            )

        visit_row = self._conn.execute(
            "SELECT v.id FROM core.route_visit v "
            "JOIN core.production_order o ON o.route_id = v.route_id "
            "WHERE o.id = %s AND v.id = %s LIMIT 1",
            (lot.order_id, command.route_visit_id),
        ).fetchone()
        if visit_row is None:
            raise InspectionRequestError(
                "ROUTE_VISIT_NOT_ON_LOT_ROUTE",
                f"visit {command.route_visit_id} not on lot {command.lot_id} route",
            )

        artifact = _validate_artifact_binding(
            command.artifact,
            world_id=command.world_id,
            simulation_run_id=command.simulation_run_id,
            branch_id=command.branch_id,
        )
        normalized_ts = occurred_at.astimezone(UTC)
        payload = InspectionRequestedPayloadV1(
            inspection_request_id=command.inspection_request_id,
            inspection_run_id=command.inspection_run_id,
            world_id=command.world_id,
            subject=InspectionSubjectV1(
                lot_id=lot.id,
                lot_revision=lot.revision,
                serialized_component_id=component.id,
                serialized_component_revision=component.revision,
                route_visit_id=command.route_visit_id,
            ),
            artifact=artifact,
        )
        existing = self._outbox.get(outbox_id)
        if existing is not None:
            if (
                not isinstance(existing.event, InspectionRequestedEventV1)
                or existing.event.payload != payload
            ):
                raise InspectionRequestError(
                    "IDEMPOTENCY_CONFLICT",
                    f"outbox_id {outbox_id} already exists with different inspection payload",
                )
            return existing

        event = InspectionRequestedEventV1(
            event_id=outbox_id,
            event_type="InspectionRequested",
            schema_version=1,
            producer="manufacturing-core",
            world_id=command.world_id,
            correlation_id=command.correlation_id,
            causation_id=command.causation_id,
            trace_id=command.trace_id or new_trace_id(),
            occurred_at=UtcOccurrence(clock="UTC", value=normalized_ts),
            observed_at=normalized_ts,
            entity_refs=(
                EntityReference(
                    entity_type="SerializedComponent",
                    id=component.id,
                    revision=component.revision,
                ),
                EntityReference(
                    entity_type="Lot",
                    id=lot.id,
                    revision=lot.revision,
                ),
            ),
            payload=payload,
        )
        record = OutboxRecord(
            outbox_id=outbox_id,
            event=event,
            created_at=normalized_ts,
        )
        self._outbox.insert(record)
        return record
