"""Versioned, durable transport for Simulator-owned physical observations.

The store persists only allow-listed operational facts plus deterministic replay
inputs and digests. It carries no Core state, credentials, or Oracle labels.
Callers own the database transaction and role; this module never commits.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from manufacturing_simulator.isolation import find_evaluator_field
from manufacturing_simulator.operations.physical import PhysicalFacilityView

CONTRACT_VERSION = "simulator.physical-facility-state.v1"


class PhysicalStateStoreError(ValueError):
    """Stable error raised when a snapshot cannot be safely persisted/read."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ReplayCheckpointV1:
    """Inputs sufficient to replay the Simulator to this physical state cut."""

    scenario: Mapping[str, Any]
    seed: int
    processed_events: int
    event_sequence_digest: str
    final_state_digest: str


@dataclass(frozen=True)
class CoreVisitBindingV1:
    visit_id: str
    core_revision: str
    position: int
    operation_class_id: str
    equipment_id: str


@dataclass(frozen=True)
class CoreRouteBindingV1:
    route_id: str
    core_revision: str
    visits: tuple[CoreVisitBindingV1, ...]


@dataclass(frozen=True)
class CoreLotBindingV1:
    lot_id: str
    core_revision: str
    order_id: str
    order_revision: str
    route_id: str
    component_ids: tuple[str, ...]
    active_hold_ids: tuple[str, ...]


@dataclass(frozen=True)
class CoreEquipmentBindingV1:
    equipment_id: str
    core_revision: str


@dataclass(frozen=True)
class CoreComponentBindingV1:
    component_id: str
    core_revision: str
    lot_id: str


@dataclass(frozen=True)
class CoreFacilityBindingsV1:
    """Read-only canonical references captured at the same run boundary."""

    world_id: str
    simulation_run_id: str
    branch_id: str
    lots: tuple[CoreLotBindingV1, ...]
    routes: tuple[CoreRouteBindingV1, ...]
    equipment: tuple[CoreEquipmentBindingV1, ...]
    components: tuple[CoreComponentBindingV1, ...]


def _normalize_excluded_lot_ids(
    exclude_lot_ids: Collection[str],
) -> tuple[str, ...]:
    normalized: list[str] = []
    for item in exclude_lot_ids:
        if not isinstance(item, str) or not item.strip():
            raise PhysicalStateStoreError("CORE_BINDING_FILTER_INVALID")
        normalized.append(item.strip())
    return tuple(sorted(set(normalized)))


def capture_core_facility_bindings_v1(
    connection: object,
    *,
    world_id: str,
    simulation_run_id: str,
    branch_id: str,
    exclude_lot_ids: Collection[str] = (),
) -> CoreFacilityBindingsV1:
    """Capture exact read-only Core identities/revisions for one configured world.

    The caller must use the restricted Simulator database principal, whose Core
    grants are SELECT-only, and run this inside the same repeatable-read
    transaction used to append the Simulator snapshot.
    """
    if not all(
        isinstance(value, str) and value.strip()
        for value in (world_id, simulation_run_id, branch_id)
    ):
        raise PhysicalStateStoreError("CORE_BINDING_CONTEXT_INCOMPLETE")
    if not hasattr(connection, "execute"):
        raise PhysicalStateStoreError("DATABASE_CONNECTION_REQUIRED")
    excluded = _normalize_excluded_lot_ids(exclude_lot_ids)
    try:
        if excluded:
            excluded_param = (list(excluded),)
            lot_rows = connection.execute(  # type: ignore[attr-defined]
                "SELECT l.id AS lot_id, l.revision AS core_revision, o.id AS order_id, "
                "o.revision AS order_revision, o.route_id, "
                "COALESCE((SELECT array_agg(h.id ORDER BY h.placed_at, h.id) "
                "FROM core.material_hold h WHERE h.lot_id=l.id AND h.status='ACTIVE'), "
                "ARRAY[]::text[]) AS active_hold_ids "
                "FROM core.lot l JOIN core.production_order o ON o.id=l.order_id "
                "WHERE NOT (l.id = ANY(%s)) "
                "ORDER BY l.id",
                excluded_param,
            ).fetchall()
            route_rows = connection.execute(  # type: ignore[attr-defined]
                "SELECT DISTINCT r.id AS route_id, r.revision AS route_revision, "
                "v.id AS visit_id, v.revision AS visit_revision, v.position, "
                "v.operation_class_id, v.equipment_id "
                "FROM core.manufacturing_route r "
                "LEFT JOIN core.route_visit v ON v.route_id=r.id "
                "WHERE EXISTS (SELECT 1 FROM core.production_order o "
                "JOIN core.lot l ON l.order_id=o.id "
                "WHERE o.route_id=r.id AND NOT (l.id = ANY(%s))) "
                "ORDER BY r.id, v.position",
                excluded_param,
            ).fetchall()
            equipment_rows = connection.execute(  # type: ignore[attr-defined]
                "SELECT DISTINCT e.id AS equipment_id, e.revision AS core_revision "
                "FROM core.equipment e JOIN core.route_visit v ON v.equipment_id=e.id "
                "WHERE EXISTS (SELECT 1 FROM core.production_order o "
                "JOIN core.lot l ON l.order_id=o.id "
                "WHERE o.route_id=v.route_id AND NOT (l.id = ANY(%s))) "
                "ORDER BY e.id",
                excluded_param,
            ).fetchall()
            component_rows = connection.execute(  # type: ignore[attr-defined]
                "SELECT c.id AS component_id, c.revision AS core_revision, c.lot_id "
                "FROM core.serialized_component c WHERE NOT (c.lot_id = ANY(%s)) "
                "ORDER BY c.lot_id, c.id",
                excluded_param,
            ).fetchall()
        else:
            lot_rows = connection.execute(  # type: ignore[attr-defined]
                "SELECT l.id AS lot_id, l.revision AS core_revision, o.id AS order_id, "
                "o.revision AS order_revision, o.route_id, "
                "COALESCE((SELECT array_agg(h.id ORDER BY h.placed_at, h.id) "
                "FROM core.material_hold h WHERE h.lot_id=l.id AND h.status='ACTIVE'), "
                "ARRAY[]::text[]) AS active_hold_ids "
                "FROM core.lot l JOIN core.production_order o ON o.id=l.order_id "
                "ORDER BY l.id"
            ).fetchall()
            route_rows = connection.execute(  # type: ignore[attr-defined]
                "SELECT DISTINCT r.id AS route_id, r.revision AS route_revision, "
                "v.id AS visit_id, v.revision AS visit_revision, v.position, "
                "v.operation_class_id, v.equipment_id "
                "FROM core.manufacturing_route r "
                "LEFT JOIN core.route_visit v ON v.route_id=r.id "
                "WHERE EXISTS (SELECT 1 FROM core.production_order o "
                "JOIN core.lot l ON l.order_id=o.id WHERE o.route_id=r.id) "
                "ORDER BY r.id, v.position"
            ).fetchall()
            equipment_rows = connection.execute(  # type: ignore[attr-defined]
                "SELECT DISTINCT e.id AS equipment_id, e.revision AS core_revision "
                "FROM core.equipment e JOIN core.route_visit v ON v.equipment_id=e.id "
                "WHERE EXISTS (SELECT 1 FROM core.production_order o "
                "JOIN core.lot l ON l.order_id=o.id WHERE o.route_id=v.route_id) "
                "ORDER BY e.id"
            ).fetchall()
            component_rows = connection.execute(  # type: ignore[attr-defined]
                "SELECT c.id AS component_id, c.revision AS core_revision, c.lot_id "
                "FROM core.serialized_component c ORDER BY c.lot_id, c.id"
            ).fetchall()
    except Exception as exc:
        raise PhysicalStateStoreError("CORE_BINDING_READ_FAILED") from exc

    route_visits: dict[str, list[CoreVisitBindingV1]] = {}
    route_revisions: dict[str, str] = {}
    for row in route_rows:
        route_id = str(row["route_id"])
        route_revisions[route_id] = str(row["route_revision"])
        if row["visit_id"] is not None:
            route_visits.setdefault(route_id, []).append(
                CoreVisitBindingV1(
                    visit_id=str(row["visit_id"]),
                    core_revision=str(row["visit_revision"]),
                    position=int(row["position"]),
                    operation_class_id=str(row["operation_class_id"]),
                    equipment_id=str(row["equipment_id"]),
                )
            )
    components_by_lot: dict[str, list[str]] = {}
    component_bindings: list[CoreComponentBindingV1] = []
    for row in component_rows:
        component_id = str(row["component_id"])
        lot_id = str(row["lot_id"])
        components_by_lot.setdefault(lot_id, []).append(component_id)
        component_bindings.append(
            CoreComponentBindingV1(
                component_id=component_id,
                core_revision=str(row["core_revision"]),
                lot_id=lot_id,
            )
        )
    lots = tuple(
        CoreLotBindingV1(
            lot_id=str(row["lot_id"]),
            core_revision=str(row["core_revision"]),
            order_id=str(row["order_id"]),
            order_revision=str(row["order_revision"]),
            route_id=str(row["route_id"]),
            component_ids=tuple(components_by_lot.get(str(row["lot_id"]), [])),
            active_hold_ids=tuple(row["active_hold_ids"]),
        )
        for row in lot_rows
    )
    routes = tuple(
        CoreRouteBindingV1(
            route_id=route_id,
            core_revision=route_revisions[route_id],
            visits=tuple(route_visits.get(route_id, [])),
        )
        for route_id in sorted(route_revisions)
    )
    equipment = tuple(
        CoreEquipmentBindingV1(
            equipment_id=str(row["equipment_id"]),
            core_revision=str(row["core_revision"]),
        )
        for row in equipment_rows
    )
    if not lots or not equipment or any(not route.visits for route in routes):
        raise PhysicalStateStoreError("CORE_BINDING_SET_INCOMPLETE")
    return CoreFacilityBindingsV1(
        world_id=world_id,
        simulation_run_id=simulation_run_id,
        branch_id=branch_id,
        lots=lots,
        routes=routes,
        equipment=equipment,
        components=tuple(component_bindings),
    )


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _json_value(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_json_value(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise PhysicalStateStoreError("UNSUPPORTED_SNAPSHOT_VALUE")


def physical_state_document_v1(
    view: PhysicalFacilityView,
    checkpoint: ReplayCheckpointV1,
    core_bindings: CoreFacilityBindingsV1,
    *,
    captured_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the exact v1 transport document from a physical view and replay cut."""
    if not isinstance(view, PhysicalFacilityView):
        raise PhysicalStateStoreError("PHYSICAL_VIEW_REQUIRED")
    if not isinstance(checkpoint, ReplayCheckpointV1):
        raise PhysicalStateStoreError("REPLAY_CHECKPOINT_REQUIRED")
    if not isinstance(core_bindings, CoreFacilityBindingsV1):
        raise PhysicalStateStoreError("CORE_BINDINGS_REQUIRED")
    if (
        not view.world_id.strip()
        or not view.simulation_run_id.strip()
        or not view.branch_id.strip()
        or not view.state_revision.strip()
    ):
        raise PhysicalStateStoreError("SNAPSHOT_BINDING_INCOMPLETE")
    if (
        core_bindings.world_id != view.world_id
        or core_bindings.simulation_run_id != view.simulation_run_id
        or core_bindings.branch_id != view.branch_id
    ):
        raise PhysicalStateStoreError("CORE_BINDING_CONTEXT_MISMATCH")
    lot_ids = {item.lot_id for item in view.lots}
    equipment_ids = {item.equipment_id for item in view.equipment}
    if (
        len(lot_ids) != len(view.lots)
        or len(equipment_ids) != len(view.equipment)
        or {item.lot_id for item in core_bindings.lots} != lot_ids
        or {item.equipment_id for item in core_bindings.equipment} != equipment_ids
    ):
        raise PhysicalStateStoreError("CORE_BINDING_IDENTITIES_MISMATCH")
    if len({item.route_id for item in core_bindings.routes}) != len(
        core_bindings.routes
    ):
        raise PhysicalStateStoreError("CORE_BINDING_ROUTE_DUPLICATE")
    if len({item.component_id for item in core_bindings.components}) != len(
        core_bindings.components
    ):
        raise PhysicalStateStoreError("CORE_BINDING_COMPONENT_DUPLICATE")
    routes = {item.route_id: item for item in core_bindings.routes}
    lots = {item.lot_id: item for item in core_bindings.lots}
    equipment = {item.equipment_id for item in core_bindings.equipment}
    components = {item.component_id: item for item in core_bindings.components}
    if any(item.route_id not in routes for item in core_bindings.lots):
        raise PhysicalStateStoreError("CORE_BINDING_ROUTE_MISSING")
    lot_component_ids = {
        component_id for lot in core_bindings.lots for component_id in lot.component_ids
    }
    if lot_component_ids != set(components) or any(
        components[component_id].lot_id != lot.lot_id
        for lot in core_bindings.lots
        for component_id in lot.component_ids
    ):
        raise PhysicalStateStoreError("CORE_BINDING_COMPONENT_MEMBERSHIP_MISMATCH")
    for route in core_bindings.routes:
        if len({item.visit_id for item in route.visits}) != len(route.visits):
            raise PhysicalStateStoreError("CORE_BINDING_VISIT_DUPLICATE")
        if any(item.equipment_id not in equipment for item in route.visits):
            raise PhysicalStateStoreError("CORE_BINDING_VISIT_EQUIPMENT_MISSING")
    for lot in view.lots:
        binding = lots[lot.lot_id]
        if binding.order_id != lot.order_id:
            raise PhysicalStateStoreError("CORE_BINDING_ORDER_MISMATCH")
        if lot.route_position is not None:
            route = routes.get(lot.route_position.route_id)
            if route is None or route.route_id != binding.route_id:
                raise PhysicalStateStoreError("CORE_BINDING_ROUTE_MISSING")
            visit = next(
                (
                    item
                    for item in route.visits
                    if item.visit_id == lot.route_position.visit_id
                ),
                None,
            )
            if (
                visit is None
                or route.core_revision != lot.route_position.route_revision
                or visit.position != lot.route_position.position
                or visit.operation_class_id != lot.route_position.operation_class
                or visit.equipment_id not in equipment_ids
            ):
                raise PhysicalStateStoreError("CORE_BINDING_VISIT_MISMATCH")
    if type(checkpoint.seed) is not int or checkpoint.seed < 0:
        raise PhysicalStateStoreError("REPLAY_SEED_INVALID")
    if type(checkpoint.processed_events) is not int or checkpoint.processed_events < 0:
        raise PhysicalStateStoreError("REPLAY_EVENT_COUNT_INVALID")
    if find_evaluator_field(checkpoint.scenario) is not None:
        raise PhysicalStateStoreError("EVALUATOR_DATA_FORBIDDEN")
    at = captured_at or datetime.now(UTC)
    if at.tzinfo is None or at.utcoffset() is None:
        raise PhysicalStateStoreError("CAPTURE_TIME_MUST_BE_AWARE")
    document = {
        "contract_version": CONTRACT_VERSION,
        "world_id": view.world_id,
        "simulation_run_id": view.simulation_run_id,
        "branch_id": view.branch_id,
        "state_revision": view.state_revision,
        "simulation_time": view.simulation_time,
        "captured_at": at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "lots": _json_value(view.lots),
        "equipment": _json_value(view.equipment),
        "replay_checkpoint": {
            "scenario": _json_value(checkpoint.scenario),
            "seed": checkpoint.seed,
            "processed_events": checkpoint.processed_events,
            "event_sequence_digest": checkpoint.event_sequence_digest,
            "final_state_digest": checkpoint.final_state_digest,
        },
        "canonical_bindings": _json_value(core_bindings),
    }
    if not document["lots"] and not document["equipment"]:
        raise PhysicalStateStoreError("EMPTY_PHYSICAL_STATE")
    return document


def publish_physical_state_v1(
    connection: object,
    view: PhysicalFacilityView,
    checkpoint: ReplayCheckpointV1,
    *,
    captured_at: datetime | None = None,
    exclude_lot_ids: Collection[str] = (),
) -> str:
    """Capture the exact Core cut and append one Simulator snapshot atomically.

    The caller must own a transaction on the restricted Simulator runtime
    principal. That principal has SELECT-only access to Core and INSERT/SELECT
    access to the Simulator snapshot table. Both the Core revision capture and
    immutable Simulator append occur in one repeatable-read transaction.
    """
    if not hasattr(connection, "execute"):
        raise PhysicalStateStoreError("DATABASE_CONNECTION_REQUIRED")
    try:
        connection.execute(  # type: ignore[attr-defined]
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
        )
        bindings = capture_core_facility_bindings_v1(
            connection,
            world_id=view.world_id,
            simulation_run_id=view.simulation_run_id,
            branch_id=view.branch_id,
            exclude_lot_ids=exclude_lot_ids,
        )
        document = physical_state_document_v1(
            view, checkpoint, bindings, captured_at=captured_at
        )
        return persist_physical_state_v1(connection, document)
    except PhysicalStateStoreError:
        raise
    except Exception as exc:
        raise PhysicalStateStoreError("SNAPSHOT_PUBLICATION_FAILED") from exc


def persist_physical_state_v1(connection: object, document: Mapping[str, Any]) -> str:
    """Append one immutable snapshot; duplicate revision content must be identical."""
    if not hasattr(connection, "execute"):
        raise PhysicalStateStoreError("DATABASE_CONNECTION_REQUIRED")
    required = {
        "contract_version",
        "world_id",
        "simulation_run_id",
        "branch_id",
        "state_revision",
        "simulation_time",
        "captured_at",
        "lots",
        "equipment",
        "replay_checkpoint",
        "canonical_bindings",
    }
    if (
        set(document) != required
        or document.get("contract_version") != CONTRACT_VERSION
    ):
        raise PhysicalStateStoreError("SNAPSHOT_CONTRACT_INVALID")
    if not all(
        isinstance(document[name], str) and document[name].strip()
        for name in (
            "world_id",
            "simulation_run_id",
            "branch_id",
            "state_revision",
            "captured_at",
        )
    ):
        raise PhysicalStateStoreError("SNAPSHOT_BINDING_INCOMPLETE")
    if type(document["simulation_time"]) is not int or document["simulation_time"] < 0:
        raise PhysicalStateStoreError("SNAPSHOT_TIME_INVALID")
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    try:
        inserted = connection.execute(  # type: ignore[attr-defined]
            "INSERT INTO simulator.physical_state_snapshot "
            "(world_id, simulation_run_id, branch_id, state_revision, "
            "simulation_time, captured_at, payload, payload_sha256) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s) "
            "ON CONFLICT (world_id, simulation_run_id, branch_id, state_revision) "
            "DO NOTHING RETURNING payload_sha256",
            (
                document["world_id"],
                document["simulation_run_id"],
                document["branch_id"],
                document["state_revision"],
                document["simulation_time"],
                document["captured_at"],
                canonical,
                digest,
            ),
        ).fetchone()
        if inserted is not None:
            return digest
        existing = connection.execute(  # type: ignore[attr-defined]
            "SELECT payload_sha256 FROM simulator.physical_state_snapshot "
            "WHERE world_id=%s AND simulation_run_id=%s AND branch_id=%s "
            "AND state_revision=%s",
            (
                document["world_id"],
                document["simulation_run_id"],
                document["branch_id"],
                document["state_revision"],
            ),
        ).fetchone()
    except PhysicalStateStoreError:
        raise
    except Exception as exc:
        raise PhysicalStateStoreError("SNAPSHOT_PERSISTENCE_FAILED") from exc
    if existing is None:
        raise PhysicalStateStoreError("SNAPSHOT_PERSISTENCE_UNCONFIRMED")
    if existing["payload_sha256"] != digest:
        raise PhysicalStateStoreError("REVISION_CONTENT_CONFLICT")
    return digest


def read_latest_physical_state_v1(
    connection: object,
    *,
    world_id: str,
    simulation_run_id: str,
    branch_id: str,
) -> dict[str, Any] | None:
    """Read the latest exact world/run/branch cut without selecting another run."""
    if not all(
        isinstance(value, str) and value.strip()
        for value in (world_id, simulation_run_id, branch_id)
    ):
        raise PhysicalStateStoreError("SNAPSHOT_BINDING_INCOMPLETE")
    if not hasattr(connection, "execute"):
        raise PhysicalStateStoreError("DATABASE_CONNECTION_REQUIRED")
    try:
        row = connection.execute(  # type: ignore[attr-defined]
            "SELECT payload, payload_sha256 FROM simulator.physical_state_snapshot "
            "WHERE world_id=%s AND simulation_run_id=%s AND branch_id=%s "
            "ORDER BY simulation_time DESC, captured_at DESC LIMIT 1",
            (world_id, simulation_run_id, branch_id),
        ).fetchone()
    except Exception as exc:
        raise PhysicalStateStoreError("SNAPSHOT_READ_FAILED") from exc
    if row is None:
        return None
    payload = row["payload"]
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise PhysicalStateStoreError("SNAPSHOT_PAYLOAD_INVALID") from exc
    if not isinstance(payload, dict):
        raise PhysicalStateStoreError("SNAPSHOT_PAYLOAD_INVALID")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(canonical.encode("utf-8")).hexdigest() != row["payload_sha256"]:
        raise PhysicalStateStoreError("SNAPSHOT_DIGEST_MISMATCH")
    if (
        payload.get("contract_version") != CONTRACT_VERSION
        or payload.get("world_id") != world_id
        or payload.get("simulation_run_id") != simulation_run_id
        or payload.get("branch_id") != branch_id
    ):
        raise PhysicalStateStoreError("SNAPSHOT_BINDING_MISMATCH")
    return payload
