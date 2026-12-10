"""Core-owned canonical portion of the facility-state snapshot query.

Core supplies canonical lifecycle, execution, hold and identity/revision facts.
Physical equipment observations and the currently executing route visit remain
Simulator facts and are intentionally unresolved here.  This query therefore
returns a PARTIAL/UNKNOWN cut until a trusted Simulator producer and revision
correspondence are available.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from manufacturing_core.facility_state_http_v1 import (
    BoundFacilityStateQueryV1,
    FacilityStateQueryError,
)


class FacilitySnapshotQueryError(ValueError):
    """A Core facility query cannot be satisfied from current canonical data."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class FacilitySourceV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str
    authority: Literal["CORE_CANONICAL", "SIMULATOR_PHYSICAL"]
    revision: str
    effective_at: datetime
    epistemic_class: Literal[
        "ACTUAL", "OBSERVED", "INFERRED", "PREDICTED", "PLANNED", "COUNTERFACTUAL"
    ]
    correspondence_id: str | None


class FacilityEquipmentV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    equipment_id: str
    core_revision: str | None
    simulator_revision: str | None
    equipment_state: (
        Literal["AVAILABLE", "BUSY", "DOWN", "MAINTENANCE", "QUALIFICATION"] | None
    )
    maintenance_state: (
        Literal["AVAILABLE", "PLANNED_MAINTENANCE", "IN_MAINTENANCE", "UNAVAILABLE"]
        | None
    )
    provenance: tuple[str, ...]


class FacilityRoutePositionV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    route_id: str
    visit_id: str
    position: int
    operation_class_id: str


class FacilityLotV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    lot_id: str
    core_revision: str | None
    simulator_revision: str | None
    lifecycle_state: (
        Literal[
            "CREATED", "RELEASED", "IN_PRODUCTION", "COMPLETED", "SCRAPPED", "CANCELLED"
        ]
        | None
    )
    execution_state: (
        Literal[
            "READY", "QUEUED", "RESERVED", "DISPATCHED", "PROCESSING", "STEP_COMPLETED"
        ]
        | None
    )
    active_hold_ids: tuple[str, ...] | None
    route_position: FacilityRoutePositionV1 | None
    provenance: tuple[str, ...]


class FacilitySnapshotV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.facility-state-snapshot.v1"]
    world_id: str
    simulation_context: dict[str, str | None]
    snapshot_revision: str
    snapshot_time: datetime
    as_of: datetime
    freshness: dict[str, str | datetime | None]
    completeness: dict[str, str | list[str]]
    sources: tuple[FacilitySourceV1, ...]
    equipment: tuple[FacilityEquipmentV1, ...]
    lots: tuple[FacilityLotV1, ...]

    def as_contract(self) -> dict[str, object]:
        return self.model_dump(mode="json")


def query_core_facility_state_v1(
    bound: BoundFacilityStateQueryV1,
    connection: object,
) -> FacilitySnapshotV1:
    """Read a consistent Core cut; never invent Simulator-owned values.

    ``connection`` is intentionally duck-typed so the Core domain package does
    not require PostgreSQL for contract/unit use. Production callers pass one
    read-only PostgreSQL transaction at REPEATABLE READ.
    """
    if not isinstance(bound, BoundFacilityStateQueryV1):
        raise FacilityStateQueryError("BOUND_QUERY_REQUIRED")
    request = bound.request
    if request.as_of_mode != "CURRENT":
        raise FacilitySnapshotQueryError("HISTORICAL_SNAPSHOT_UNAVAILABLE")
    if not hasattr(connection, "execute"):
        raise FacilitySnapshotQueryError("CORE_READ_CONNECTION_REQUIRED")

    sampled_at = datetime.now(UTC)
    try:
        connection.execute(  # type: ignore[attr-defined]
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
        )
        lot_rows = connection.execute(  # type: ignore[attr-defined]
            "SELECT l.id AS lot_id, l.revision AS core_revision, "
            "s.revision AS state_revision, s.lifecycle_state, s.execution_state, "
            "o.route_id, "
            "COALESCE((SELECT array_agg(h.id ORDER BY h.placed_at, h.id) "
            "FROM core.material_hold h WHERE h.lot_id=l.id AND h.status='ACTIVE'), "
            "ARRAY[]::text[]) AS active_hold_ids "
            "FROM core.lot l JOIN core.lot_state s ON s.id=l.id "
            "JOIN core.production_order o ON o.id=l.order_id ORDER BY l.id"
        ).fetchall()
        equipment_rows = connection.execute(  # type: ignore[attr-defined]
            "SELECT DISTINCT e.id AS equipment_id, e.revision AS core_revision "
            "FROM core.equipment e JOIN core.route_visit v ON v.equipment_id=e.id "
            "JOIN core.manufacturing_route r ON r.id=v.route_id "
            "JOIN core.production_order o ON o.route_id=r.id "
            "JOIN core.lot l ON l.order_id=o.id ORDER BY e.id"
        ).fetchall()
    except Exception as exc:
        raise FacilitySnapshotQueryError("CORE_SNAPSHOT_READ_FAILED") from exc

    lots: list[FacilityLotV1] = []
    sources: list[FacilitySourceV1] = []
    missing: set[str] = set()
    if request.simulation_run_id is None:
        missing.add("simulation_context.run_id")
    if request.branch_id is None:
        missing.add("simulation_context.branch_id")
    for row in lot_rows:
        lot_id = str(row["lot_id"])
        lot_source = f"core:lot/{lot_id}"
        state_source = f"core:lot-state/{lot_id}"
        core_revision = str(row["core_revision"])
        state_revision = str(row["state_revision"])
        sources.extend(
            (
                FacilitySourceV1(
                    source_id=lot_source,
                    authority="CORE_CANONICAL",
                    revision=core_revision,
                    effective_at=sampled_at,
                    epistemic_class="ACTUAL",
                    correspondence_id=None,
                ),
                FacilitySourceV1(
                    source_id=state_source,
                    authority="CORE_CANONICAL",
                    revision=state_revision,
                    effective_at=sampled_at,
                    epistemic_class="ACTUAL",
                    correspondence_id=None,
                ),
            )
        )
        missing.update(
            {
                f"lots.{lot_id}.simulator_revision",
                f"lots.{lot_id}.route_position",
                f"sources.{lot_source}.correspondence_id",
                f"sources.{state_source}.correspondence_id",
            }
        )
        lots.append(
            FacilityLotV1(
                lot_id=lot_id,
                core_revision=core_revision,
                simulator_revision=None,
                lifecycle_state=row["lifecycle_state"],
                execution_state=row["execution_state"],
                active_hold_ids=tuple(row["active_hold_ids"]),
                route_position=None,
                provenance=(lot_source, state_source),
            )
        )

    equipment: list[FacilityEquipmentV1] = []
    for row in equipment_rows:
        equipment_id = str(row["equipment_id"])
        source_id = f"core:equipment/{equipment_id}"
        sources.append(
            FacilitySourceV1(
                source_id=source_id,
                authority="CORE_CANONICAL",
                revision=str(row["core_revision"]),
                effective_at=sampled_at,
                epistemic_class="ACTUAL",
                correspondence_id=None,
            )
        )
        equipment.append(
            FacilityEquipmentV1(
                equipment_id=equipment_id,
                core_revision=str(row["core_revision"]),
                simulator_revision=None,
                equipment_state=None,
                maintenance_state=None,
                provenance=(source_id,),
            )
        )
        missing.update(
            {
                f"equipment.{equipment_id}.simulator_revision",
                f"equipment.{equipment_id}.equipment_state",
                f"equipment.{equipment_id}.maintenance_state",
                f"sources.{source_id}.correspondence_id",
            }
        )

    snapshot_time = sampled_at
    revision_payload = {
        "world_id": request.world_id,
        "simulation_run_id": request.simulation_run_id,
        "branch_id": request.branch_id,
        "sources": [(item.source_id, item.revision) for item in sources],
        "sampled_at": snapshot_time.isoformat(),
    }
    snapshot_revision = hashlib.sha256(
        json.dumps(revision_payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if not sources:
        source_id = "core:facility-state-query"
        sources.append(
            FacilitySourceV1(
                source_id=source_id,
                authority="CORE_CANONICAL",
                revision=snapshot_revision,
                effective_at=sampled_at,
                epistemic_class="ACTUAL",
                correspondence_id=None,
            )
        )
        missing.add(f"sources.{source_id}.correspondence_id")
    return FacilitySnapshotV1(
        contract_version="core.facility-state-snapshot.v1",
        world_id=request.world_id,
        simulation_context={
            "run_id": request.simulation_run_id,
            "branch_id": request.branch_id,
        },
        snapshot_revision=snapshot_revision,
        snapshot_time=snapshot_time,
        as_of=snapshot_time,
        freshness={"status": "UNKNOWN", "valid_until": None},
        completeness={"status": "PARTIAL", "missing_facts": sorted(missing)},
        sources=tuple(sources),
        equipment=tuple(equipment),
        lots=tuple(lots),
    )
