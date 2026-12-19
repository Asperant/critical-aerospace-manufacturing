"""Core-owned, read-only source facts for SchedulingSnapshot v1."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "core.scheduling-facts.v1"
OPERATION_ID = "getCoreSchedulingFactsV1"
OPERATION_VERSION = 1
READ_SCOPE = "core:scheduling-facts:read"
ROUTE_PATH = "/internal/v1/worlds/{world_id}/scheduling-facts"
VALIDITY = timedelta(seconds=30)


class SchedulingFactsError(ValueError):
    """Stable failure when a complete canonical scheduling cut is unavailable."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class SchedulingFactsRequestV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.scheduling-facts.v1"]
    world_id: str = Field(min_length=1, pattern=r"^\S+$")
    branch_id: str = Field(min_length=1, pattern=r"^\S+$")
    simulation_run_id: str = Field(min_length=1, pattern=r"^\S+$")
    lot_visit_ids: dict[str, str]
    equipment_ids: tuple[str, ...]

    @model_validator(mode="after")
    def exact_nonempty_scope(self) -> Self:
        if not self.lot_visit_ids or not self.equipment_ids:
            raise ValueError("lot and equipment scope must be nonempty")
        if any(
            not key.strip() or not value.strip()
            for key, value in self.lot_visit_ids.items()
        ):
            raise ValueError("lot and route visit identities must be nonblank")
        if any(not value.strip() for value in self.equipment_ids):
            raise ValueError("equipment identities must be nonblank")
        if len(set(self.equipment_ids)) != len(self.equipment_ids):
            raise ValueError("equipment identities must be unique")
        if tuple(sorted(self.equipment_ids)) != self.equipment_ids:
            raise ValueError("equipment identities must be sorted")
        return self


class SchedulingFactsQueryV1:
    """Read one complete, transactionally consistent canonical facts cut."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def read(self, request: SchedulingFactsRequestV1) -> dict[str, Any]:
        lots: list[dict[str, Any]] = []
        source_rows: list[tuple[str, str]] = []
        for lot_id, visit_id in sorted(request.lot_visit_ids.items()):
            row = self._connection.execute(
                "SELECT l.id AS lot_id, l.revision AS lot_revision, "
                "o.id AS order_id, o.revision AS order_revision, "
                "o.priority, o.due_at, o.route_id, "
                "rv.id AS visit_id, rv.revision AS visit_revision, rv.position, "
                "rv.operation_class_id, rv.equipment_id "
                "FROM core.lot l "
                "JOIN core.production_order o ON o.id = l.order_id "
                "JOIN core.route_visit rv ON rv.route_id = o.route_id AND rv.id = %s "
                "WHERE l.id = %s",
                (visit_id, lot_id),
            ).fetchone()
            if row is None:
                raise SchedulingFactsError("LOT_ROUTE_VISIT_NOT_FOUND")
            if row["priority"] is None or row["due_at"] is None:
                raise SchedulingFactsError("ORDER_SCHEDULING_FACTS_INCOMPLETE")
            due_at = row["due_at"]
            if due_at.tzinfo is None or due_at.utcoffset() is None:
                raise SchedulingFactsError("ORDER_DUE_DATE_INVALID")
            lot = {
                "id": row["lot_id"],
                "revision": row["lot_revision"],
                "route_position": {
                    "route_id": row["route_id"],
                    "visit_id": row["visit_id"],
                    "position": row["position"],
                    "operation_class_id": row["operation_class_id"],
                },
                "priority": row["priority"],
                "due_at": due_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                # Project owner approved route_visit.equipment_id as the
                # complete eligible set for this visit (2026-12-19).
                "eligible_equipment_ids": [row["equipment_id"]],
            }
            lots.append(lot)
            source_rows.extend(
                (
                    (f"lot:{lot_id}", row["lot_revision"]),
                    (f"order:{row['order_id']}", row["order_revision"]),
                    (f"route-visit:{visit_id}", row["visit_revision"]),
                )
            )

        equipment: list[dict[str, str]] = []
        for equipment_id in request.equipment_ids:
            row = self._connection.execute(
                "SELECT id, revision FROM core.equipment WHERE id = %s",
                (equipment_id,),
            ).fetchone()
            if row is None:
                raise SchedulingFactsError("EQUIPMENT_NOT_FOUND")
            equipment.append({"id": row["id"], "revision": row["revision"]})
            source_rows.append((f"equipment:{equipment_id}", row["revision"]))

        generated_at = datetime.now(UTC)
        revision = (
            "sha256:"
            + hashlib.sha256(
                json.dumps(
                    {
                        "contract_version": CONTRACT_VERSION,
                        "world_id": request.world_id,
                        "branch_id": request.branch_id,
                        "simulation_run_id": request.simulation_run_id,
                        "source_revisions": sorted(source_rows),
                        "source_facts": {"lots": lots, "equipment": equipment},
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
        )
        return {
            "contract_version": CONTRACT_VERSION,
            "world_id": request.world_id,
            "branch_id": request.branch_id,
            "run_id": request.simulation_run_id,
            "snapshot_revision": revision,
            "generated_at": generated_at.isoformat().replace("+00:00", "Z"),
            "freshness": {"status": "FRESH"},
            "valid_until": (generated_at + VALIDITY).isoformat().replace("+00:00", "Z"),
            "lots": lots,
            "equipment": equipment,
        }


def validate_scheduling_facts_context(
    request: SchedulingFactsRequestV1,
    *,
    operation_id: str,
    operation_version: int,
    path_world_id: str,
    expected_world_id: str,
    service_identity: str,
    authorized_scopes: frozenset[str],
) -> None:
    """Bind request to exact operation and authenticated caller capability."""
    if operation_id != OPERATION_ID or operation_version != OPERATION_VERSION:
        raise SchedulingFactsError("OPERATION_VERSION_MISMATCH")
    if service_identity != "cap-twin":
        raise SchedulingFactsError("AUTHENTICATED_SERVICE_REQUIRED")
    if authorized_scopes != frozenset({READ_SCOPE}):
        raise SchedulingFactsError("EXACT_READ_SCOPE_REQUIRED")
    if path_world_id != request.world_id or request.world_id != expected_world_id:
        raise SchedulingFactsError("WORLD_SCOPE_MISMATCH")
