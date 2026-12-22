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
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict

from manufacturing_core.facility_state_http_v1 import (
    BoundFacilityStateQueryV1,
    FacilityStateQueryError,
    FacilityStateQueryRequestV1,
)

FACILITY_SNAPSHOT_VALIDITY = timedelta(minutes=5)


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
            "o.id AS order_id, o.revision AS order_revision, o.route_id, "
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
        simulator_snapshot_table = connection.execute(  # type: ignore[attr-defined]
            "SELECT to_regclass('simulator.physical_state_snapshot') AS relation"
        ).fetchone()
        # Core and Simulator migrations are independently owned. A Core-only
        # database has no Simulator relation yet; represent that source as
        # unknown, while still allowing actual query/permission failures on an
        # installed relation to fail the facility query.
        has_simulator_snapshot_table = (
            simulator_snapshot_table is not None
            and simulator_snapshot_table["relation"] is not None
        )
        if request.branch_id is None or not has_simulator_snapshot_table:
            physical_row = None
        elif request.simulation_run_id is not None:
            physical_row = connection.execute(  # type: ignore[attr-defined]
                "SELECT payload, payload_sha256 FROM simulator.physical_state_snapshot "
                "WHERE world_id=%s AND simulation_run_id=%s AND branch_id=%s "
                "ORDER BY captured_at DESC, simulation_time DESC LIMIT 1",
                (request.world_id, request.simulation_run_id, request.branch_id),
            ).fetchone()
        else:
            physical_row = connection.execute(  # type: ignore[attr-defined]
                "SELECT payload, payload_sha256 FROM simulator.physical_state_snapshot "
                "WHERE world_id=%s AND branch_id=%s "
                "ORDER BY captured_at DESC, simulation_time DESC LIMIT 1",
                (request.world_id, request.branch_id),
            ).fetchone()
        route_rows = connection.execute(  # type: ignore[attr-defined]
            "SELECT r.id AS route_id, r.revision AS route_revision, "
            "v.id AS visit_id, v.revision AS visit_revision, v.position, "
            "v.operation_class_id, v.equipment_id FROM core.manufacturing_route r "
            "LEFT JOIN core.route_visit v ON v.route_id=r.id "
            "ORDER BY r.id, v.position"
        ).fetchall()
        component_rows = connection.execute(  # type: ignore[attr-defined]
            "SELECT c.id AS component_id, c.revision AS core_revision, c.lot_id "
            "FROM core.serialized_component c ORDER BY c.lot_id, c.id"
        ).fetchall()
    except Exception as exc:
        raise FacilitySnapshotQueryError("CORE_SNAPSHOT_READ_FAILED") from exc

    if physical_row is not None and request.simulation_run_id is None:
        try:
            payload = physical_row["payload"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            if not isinstance(payload, dict):
                physical_row = None
            else:
                run_id = payload.get("simulation_run_id")
                if not isinstance(run_id, str) or not run_id.strip():
                    physical_row = None
                else:
                    request = request.model_copy(update={"simulation_run_id": run_id})
        except (KeyError, TypeError, ValueError):
            physical_row = None

    if physical_row is not None:
        complete = _assemble_bound_physical_snapshot_v1(
            request=request,
            sampled_at=sampled_at,
            lot_rows=lot_rows,
            equipment_rows=equipment_rows,
            route_rows=route_rows,
            component_rows=component_rows,
            physical_row=physical_row,
        )
        if complete is not None:
            return complete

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


def _assemble_bound_physical_snapshot_v1(
    *,
    request: FacilityStateQueryRequestV1,
    sampled_at: datetime,
    lot_rows: list[dict[str, Any]],
    equipment_rows: list[dict[str, Any]],
    route_rows: list[dict[str, Any]],
    component_rows: list[dict[str, Any]],
    physical_row: dict[str, Any],
) -> FacilitySnapshotV1 | None:
    """Join only an exact Simulator run whose captured Core references still match."""
    try:
        payload = physical_row["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        if not isinstance(payload, dict):
            return None
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if (
            hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            != physical_row["payload_sha256"]
        ):
            return None
        if (
            payload.get("contract_version") != "simulator.physical-facility-state.v1"
            or payload.get("world_id") != request.world_id
            or payload.get("simulation_run_id") != request.simulation_run_id
            or payload.get("branch_id") != request.branch_id
            or not isinstance(payload.get("state_revision"), str)
        ):
            return None
        bindings = payload.get("canonical_bindings")
        if not isinstance(bindings, dict) or any(
            bindings.get(key) != expected
            for key, expected in (
                ("world_id", request.world_id),
                ("simulation_run_id", request.simulation_run_id),
                ("branch_id", request.branch_id),
            )
        ):
            return None
        physical_lots = payload.get("lots")
        physical_equipment = payload.get("equipment")
        binding_lots = bindings.get("lots")
        binding_routes = bindings.get("routes")
        binding_equipment = bindings.get("equipment")
        binding_components = bindings.get("components")
        if not all(
            isinstance(value, list)
            for value in (
                physical_lots,
                physical_equipment,
                binding_lots,
                binding_routes,
                binding_equipment,
                binding_components,
            )
        ):
            return None
        physical_lots = cast(list[dict[str, Any]], physical_lots)
        physical_equipment = cast(list[dict[str, Any]], physical_equipment)
        binding_lots = cast(list[dict[str, Any]], binding_lots)
        binding_routes = cast(list[dict[str, Any]], binding_routes)
        binding_equipment = cast(list[dict[str, Any]], binding_equipment)
        binding_components = cast(list[dict[str, Any]], binding_components)
        if not all(
            isinstance(item, dict)
            for collection in (
                physical_lots,
                physical_equipment,
                binding_lots,
                binding_routes,
                binding_equipment,
                binding_components,
            )
            for item in collection
        ):
            return None

        core_lots = {str(item["lot_id"]): item for item in lot_rows}
        core_equipment = {str(item["equipment_id"]): item for item in equipment_rows}
        sim_lots = {item["lot_id"]: item for item in physical_lots}
        sim_equipment = {item["equipment_id"]: item for item in physical_equipment}
        captured_lots = {item["lot_id"]: item for item in binding_lots}
        captured_equipment = {item["equipment_id"]: item for item in binding_equipment}
        captured_routes = {item["route_id"]: item for item in binding_routes}
        captured_components = {
            item["component_id"]: item for item in binding_components
        }
        expected_route_ids = {str(item["route_id"]) for item in core_lots.values()}
        if (
            len(sim_lots) != len(physical_lots)
            or len(sim_equipment) != len(physical_equipment)
            or len(captured_lots) != len(binding_lots)
            or len(captured_equipment) != len(binding_equipment)
            or len(captured_routes) != len(binding_routes)
            or len(captured_components) != len(binding_components)
            or set(sim_lots) != set(core_lots)
            or set(sim_equipment) != set(core_equipment)
            or set(captured_lots) != set(core_lots)
            or set(captured_equipment) != set(core_equipment)
            or set(captured_routes) != expected_route_ids
        ):
            return None

        core_routes: dict[str, list[dict[str, Any]]] = {}
        for item in route_rows:
            route_id = str(item["route_id"])
            core_routes.setdefault(route_id, []).append(item)
        core_components = {str(item["component_id"]): item for item in component_rows}
        if set(captured_components) != set(core_components):
            return None
        for component_id, captured in captured_components.items():
            current = core_components[component_id]
            if (
                captured.get("core_revision") != current["core_revision"]
                or captured.get("lot_id") != current["lot_id"]
            ):
                return None

        sources: list[FacilitySourceV1] = []
        component_sources: dict[str, list[str]] = {}
        for component_id, item in core_components.items():
            lot_id = str(item["lot_id"])
            source_id = f"core:component/{component_id}"
            component_sources.setdefault(lot_id, []).append(source_id)

        for lot_id, current in core_lots.items():
            captured = captured_lots[lot_id]
            simulator_lot = sim_lots[lot_id]
            if any(
                captured.get(key) != current[current_key]
                for key, current_key in (
                    ("core_revision", "core_revision"),
                    ("order_id", "order_id"),
                    ("order_revision", "order_revision"),
                    ("route_id", "route_id"),
                )
            ):
                return None
            if simulator_lot.get("order_id") != current["order_id"]:
                return None
            if sorted(captured.get("active_hold_ids", [])) != sorted(
                current["active_hold_ids"]
            ):
                return None
            canonical_component_ids = sorted(
                component_id
                for component_id, item in core_components.items()
                if item["lot_id"] == lot_id
            )
            if sorted(captured.get("component_ids", [])) != canonical_component_ids:
                return None

        for route_id, captured in captured_routes.items():
            current_rows = core_routes.get(route_id)
            if not current_rows:
                return None
            first = current_rows[0]
            if captured.get("core_revision") != first["route_revision"]:
                return None
            captured_visits = {
                item["visit_id"]: item for item in captured.get("visits", [])
            }
            current_visits = {
                str(item["visit_id"]): item
                for item in current_rows
                if item["visit_id"] is not None
            }
            if set(captured_visits) != set(current_visits):
                return None
            for visit_id, current in current_visits.items():
                captured_visit = captured_visits[visit_id]
                if any(
                    captured_visit.get(key) != current[current_key]
                    for key, current_key in (
                        ("core_revision", "visit_revision"),
                        ("position", "position"),
                        ("operation_class_id", "operation_class_id"),
                        ("equipment_id", "equipment_id"),
                    )
                ):
                    return None

        for equipment_id, current in core_equipment.items():
            if (
                captured_equipment[equipment_id].get("core_revision")
                != current["core_revision"]
            ):
                return None

        correspondence_payload = {
            "world_id": request.world_id,
            "simulation_run_id": request.simulation_run_id,
            "branch_id": request.branch_id,
            "simulator_state_revision": payload["state_revision"],
            "canonical_bindings": bindings,
            "physical_revisions": [
                (item["lot_id"], item["local_revision"]) for item in physical_lots
            ],
        }
        correspondence_id = hashlib.sha256(
            json.dumps(
                correspondence_payload, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        captured_at = datetime.fromisoformat(
            str(payload["captured_at"]).replace("Z", "+00:00")
        )
        if captured_at.tzinfo is None:
            return None
        if (
            captured_at > sampled_at
            or sampled_at - captured_at > FACILITY_SNAPSHOT_VALIDITY
        ):
            return None
        sources.extend(
            FacilitySourceV1(
                source_id=f"core:component/{component_id}",
                authority="CORE_CANONICAL",
                revision=str(item["core_revision"]),
                effective_at=sampled_at,
                epistemic_class="ACTUAL",
                correspondence_id=correspondence_id,
            )
            for component_id, item in core_components.items()
        )

        lot_results: list[FacilityLotV1] = []
        for lot_id, current in core_lots.items():
            sim = sim_lots[lot_id]
            route_position = sim.get("route_position")
            if not isinstance(route_position, dict):
                return None
            route = captured_routes.get(route_position.get("route_id"))
            if route is None:
                return None
            visit = next(
                (
                    item
                    for item in route.get("visits", [])
                    if item.get("visit_id") == route_position.get("visit_id")
                ),
                None,
            )
            if (
                visit is None
                or visit.get("position") != route_position.get("position")
                or visit.get("operation_class_id")
                != route_position.get("operation_class")
            ):
                return None
            holds = tuple(current["active_hold_ids"])  # type: ignore[index]
            if bool(holds) != sim.get("held"):
                return None
            core_source = f"core:lot/{lot_id}"
            state_source = f"core:lot-state/{lot_id}"
            sim_source = f"simulator:lot/{lot_id}"
            sources.extend(
                (
                    FacilitySourceV1(
                        source_id=core_source,
                        authority="CORE_CANONICAL",
                        revision=str(current["core_revision"]),  # type: ignore[index]
                        effective_at=sampled_at,
                        epistemic_class="ACTUAL",
                        correspondence_id=correspondence_id,
                    ),
                    FacilitySourceV1(
                        source_id=state_source,
                        authority="CORE_CANONICAL",
                        revision=str(current["state_revision"]),  # type: ignore[index]
                        effective_at=sampled_at,
                        epistemic_class="ACTUAL",
                        correspondence_id=correspondence_id,
                    ),
                    FacilitySourceV1(
                        source_id=sim_source,
                        authority="SIMULATOR_PHYSICAL",
                        revision=str(sim["local_revision"]),
                        effective_at=captured_at,
                        epistemic_class="OBSERVED",
                        correspondence_id=correspondence_id,
                    ),
                )
            )
            sources.extend(
                FacilitySourceV1(
                    source_id=f"core:route/{route_id}",
                    authority="CORE_CANONICAL",
                    revision=str(route["core_revision"]),
                    effective_at=sampled_at,
                    epistemic_class="ACTUAL",
                    correspondence_id=correspondence_id,
                )
                for route_id, route in captured_routes.items()
                if route_id == current["route_id"]  # type: ignore[index]
            )
            sources.extend(
                FacilitySourceV1(
                    source_id=f"core:route/{route['route_id']}/visit/{item['visit_id']}",
                    authority="CORE_CANONICAL",
                    revision=str(item["core_revision"]),
                    effective_at=sampled_at,
                    epistemic_class="ACTUAL",
                    correspondence_id=correspondence_id,
                )
                for item in route["visits"]
            )
            provenance = [core_source, state_source, sim_source]
            provenance.extend(component_sources.get(lot_id, []))
            lot_results.append(
                FacilityLotV1(
                    lot_id=lot_id,
                    core_revision=str(current["core_revision"]),  # type: ignore[index]
                    simulator_revision=str(sim["local_revision"]),
                    lifecycle_state=current["lifecycle_state"],  # type: ignore[index]
                    execution_state=current["execution_state"],  # type: ignore[index]
                    active_hold_ids=holds,
                    route_position=FacilityRoutePositionV1(
                        route_id=str(route_position["route_id"]),
                        visit_id=str(route_position["visit_id"]),
                        position=int(route_position["position"]),
                        operation_class_id=str(route_position["operation_class"]),
                    ),
                    provenance=tuple(provenance),
                )
            )

        equipment_results: list[FacilityEquipmentV1] = []
        for equipment_id, current in core_equipment.items():
            sim = sim_equipment[equipment_id]
            operational = sim["operational_state"]
            maintenance = sim["maintenance_activity"]
            maintenance_mapping: dict[
                str,
                Literal[
                    "AVAILABLE", "PLANNED_MAINTENANCE", "IN_MAINTENANCE", "UNAVAILABLE"
                ],
            ] = {
                "NONE": "AVAILABLE",
                "PLANNED": "PLANNED_MAINTENANCE",
                "CORRECTIVE": "IN_MAINTENANCE",
            }
            maintenance_state = maintenance_mapping.get(str(maintenance))
            if maintenance_state is None:
                return None
            if operational in {"DOWN", "MAINTENANCE", "QUALIFICATION"}:
                maintenance_state = (
                    "IN_MAINTENANCE" if maintenance == "CORRECTIVE" else "UNAVAILABLE"
                )
            source_id = f"core:equipment/{equipment_id}"
            sim_source = f"simulator:equipment/{equipment_id}"
            sources.extend(
                (
                    FacilitySourceV1(
                        source_id=source_id,
                        authority="CORE_CANONICAL",
                        revision=str(current["core_revision"]),  # type: ignore[index]
                        effective_at=sampled_at,
                        epistemic_class="ACTUAL",
                        correspondence_id=correspondence_id,
                    ),
                    FacilitySourceV1(
                        source_id=sim_source,
                        authority="SIMULATOR_PHYSICAL",
                        revision=str(payload["state_revision"]),
                        effective_at=captured_at,
                        epistemic_class="OBSERVED",
                        correspondence_id=correspondence_id,
                    ),
                )
            )
            equipment_results.append(
                FacilityEquipmentV1(
                    equipment_id=equipment_id,
                    core_revision=str(current["core_revision"]),  # type: ignore[index]
                    simulator_revision=str(payload["state_revision"]),
                    equipment_state=operational,
                    maintenance_state=maintenance_state,
                    provenance=(source_id, sim_source),
                )
            )

        sources = list({item.source_id: item for item in sources}.values())
        revision_payload = {
            "world_id": request.world_id,
            "simulation_run_id": request.simulation_run_id,
            "branch_id": request.branch_id,
            "correspondence_id": correspondence_id,
            "sources": [(item.source_id, item.revision) for item in sources],
        }
        snapshot_revision = hashlib.sha256(
            json.dumps(revision_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return FacilitySnapshotV1(
            contract_version="core.facility-state-snapshot.v1",
            world_id=request.world_id,
            simulation_context={
                "run_id": request.simulation_run_id,
                "branch_id": request.branch_id,
            },
            snapshot_revision=snapshot_revision,
            snapshot_time=sampled_at,
            as_of=sampled_at,
            freshness={
                "status": "FRESH",
                "valid_until": (captured_at + FACILITY_SNAPSHOT_VALIDITY).isoformat(),
            },
            completeness={"status": "COMPLETE", "missing_facts": []},
            sources=tuple(sources),
            equipment=tuple(equipment_results),
            lots=tuple(lot_results),
        )
    except Exception:
        return None
