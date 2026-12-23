"""Exact Core lifecycle and committed dispatch facts for Simulator history.

This query is read-only. Simulator run and branch values are echoed as request
context only; Core does not claim those values prove a physical run. The
independent correspondence is the exact committed dispatch ID and Core lot,
route, world, and revision tuple returned here.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from manufacturing_core.domain import Identity, Revision
from manufacturing_core.events_v1 import LotDispatchAuthorizedEvent

CONTRACT_VERSION = "core.simulator-history-facts.v1"
READ_SCOPE = "core:simulator-history-lifecycle:read"
READER_CLIENT_ID = "cap-simulator-history-core-lifecycle-reader"
ROUTE_PATH = "/internal/v1/simulator-history/lifecycle-dispatch-facts"
OPERATION_ID = "coreSimulatorHistoryLifecycleDispatchFactsV1"
Digest = Annotated[
    str, StringConstraints(strict=True, pattern=r"^sha256:[0-9a-f]{64}$")
]
RunIdentity = Annotated[
    str, StringConstraints(strict=True, pattern=r"^simrun-sha256:[0-9a-f]{64}$")
]


class SimulatorHistoryFactsRequestV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.simulator-history-facts.v1"]
    order_id: Identity
    order_revision: Revision
    lot_id: Identity
    lot_revision: Revision
    route_id: Identity
    route_revision: Revision
    dispatch_id: Identity
    world_id: Identity
    simulation_run_id: RunIdentity
    branch_id: Identity


class SimulatorHistoryFactsResponseV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.simulator-history-facts.v1"]
    query_binding: SimulatorHistoryFactsRequestV1
    captured_at: datetime
    core_snapshot_digest: Digest
    facts: dict[str, Any]

    @model_validator(mode="after")
    def captured_at_is_utc(self) -> Self:
        if self.captured_at.utcoffset() != UTC.utcoffset(self.captured_at):
            raise ValueError("captured_at must be UTC")
        return self


class SimulatorHistoryFactsUnavailable(RuntimeError):
    """Core cannot establish the exact requested lifecycle/dispatch cut."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def query_simulator_history_facts_v1(
    connection: Any,
    request: SimulatorHistoryFactsRequestV1,
    *,
    expected_world_id: str,
    now: datetime | None = None,
) -> SimulatorHistoryFactsResponseV1:
    """Return current Core lifecycle state and one exact committed dispatch.

    The query requires the current Core lot revision to equal the dispatch
    revision. A later Core transition therefore invalidates this binding. It
    never derives operation identity or any Simulator-local revision.
    """
    if request.world_id != expected_world_id:
        raise SimulatorHistoryFactsUnavailable("WORLD_BINDING_MISMATCH")
    captured = now or datetime.now(UTC)
    if captured.tzinfo is None or captured.utcoffset() != UTC.utcoffset(captured):
        raise SimulatorHistoryFactsUnavailable("UTC_CLOCK_REQUIRED")
    try:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        row = connection.execute(
            "SELECT o.id AS order_id, o.revision AS order_revision, "
            "r.id AS route_id, r.revision AS route_revision, "
            "l.id AS lot_id, l.revision AS lot_revision, "
            "s.revision AS state_revision, "
            "s.lifecycle_state, s.execution_state, "
            "EXISTS (SELECT 1 FROM core.material_hold h "
            "WHERE h.lot_id=l.id AND h.status='ACTIVE') AS held "
            "FROM core.production_order o "
            "JOIN core.manufacturing_route r ON r.id=o.route_id "
            "JOIN core.lot l ON l.order_id=o.id "
            "JOIN core.lot_state s ON s.id=l.id "
            "WHERE o.id=%s AND l.id=%s",
            (request.order_id, request.lot_id),
        ).fetchone()
        events = connection.execute(
            "SELECT event_id, event, world_id FROM core.outbox "
            "WHERE event_type='production.lot-dispatch-authorized' "
            "AND aggregate_id=%s AND world_id=%s "
            "AND payload->>'lot_revision'=%s "
            "AND payload->>'dispatch_id'=%s "
            "ORDER BY created_at, event_id",
            (
                request.lot_id,
                request.world_id,
                request.lot_revision,
                request.dispatch_id,
            ),
        ).fetchall()
    except Exception as exc:
        raise SimulatorHistoryFactsUnavailable("CORE_READ_FAILED") from exc
    if row is None:
        raise SimulatorHistoryFactsUnavailable("ORDER_LOT_FACTS_UNAVAILABLE")
    actual = (
        row["order_id"],
        row["order_revision"],
        row["lot_id"],
        row["lot_revision"],
        row["route_id"],
        row["route_revision"],
    )
    expected = (
        request.order_id,
        request.order_revision,
        request.lot_id,
        request.lot_revision,
        request.route_id,
        request.route_revision,
    )
    if actual != expected:
        raise SimulatorHistoryFactsUnavailable("CORE_REVISION_OR_ROUTE_MISMATCH")
    if row["state_revision"] != request.lot_revision:
        raise SimulatorHistoryFactsUnavailable("CORE_REVISION_OR_ROUTE_MISMATCH")
    if len(events) != 1:
        raise SimulatorHistoryFactsUnavailable("DISPATCH_EVENT_MISSING_OR_AMBIGUOUS")
    event_row = events[0]
    event = event_row["event"]
    if not isinstance(event, dict):
        raise SimulatorHistoryFactsUnavailable("DISPATCH_EVENT_INVALID")
    try:
        valid_event = LotDispatchAuthorizedEvent.model_validate(event)
    except Exception as exc:
        raise SimulatorHistoryFactsUnavailable("DISPATCH_EVENT_INVALID") from exc
    if (
        event_row["event_id"] != valid_event.event_id
        or event_row["world_id"] != request.world_id
        or valid_event.world_id != request.world_id
        or valid_event.payload.lot_id != request.lot_id
        or valid_event.payload.lot_revision != request.lot_revision
        or valid_event.payload.dispatch_id != request.dispatch_id
    ):
        raise SimulatorHistoryFactsUnavailable("DISPATCH_EVENT_BINDING_MISMATCH")
    facts = {
        "order": {"id": row["order_id"], "revision": row["order_revision"]},
        "lot": {
            "id": row["lot_id"],
            "revision": row["lot_revision"],
            "lifecycle_state": row["lifecycle_state"],
            "execution_state": row["execution_state"],
            "held": row["held"],
        },
        "route": {"id": row["route_id"], "revision": row["route_revision"]},
        "dispatch": {
            "event_id": valid_event.event_id,
            "event_type": valid_event.event_type,
            "schema_version": valid_event.schema_version,
            "aggregate_version": valid_event.payload.aggregate_version,
            "lot_id": valid_event.payload.lot_id,
            "lot_revision": valid_event.payload.lot_revision,
            "dispatch_id": valid_event.payload.dispatch_id,
            "occurred_at": valid_event.occurred_at.model_dump(mode="json"),
        },
    }
    digest_content = {
        "world_id": request.world_id,
        "query_binding": request.model_dump(mode="json"),
        "facts": facts,
    }
    digest = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                digest_content,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
    )
    return SimulatorHistoryFactsResponseV1(
        contract_version=CONTRACT_VERSION,
        query_binding=request,
        captured_at=captured,
        core_snapshot_digest=digest,
        facts=facts,
    )
