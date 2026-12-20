"""Rebuild SchedulingSnapshot v1 from durable, authority-bound Twin inputs.

The provider joins the latest validated facility cut with a bounded Core facts
read and the already projected Core schedule activation. It never derives a
manufacturing fact from a request, chooses a resource, or treats a Simulator
observation as a Core revision.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from .scheduling_snapshot import SnapshotQueryError, _validate_snapshot


class CoreSchedulingFactsSource(Protocol):
    """Authenticated read adapter for the Core-owned scheduling facts."""

    def read_current(
        self,
        *,
        world_id: str,
        branch_id: str,
        simulation_run_id: str,
        lot_visit_ids: Mapping[str, str],
        equipment_ids: tuple[str, ...],
    ) -> Mapping[str, Any]: ...


class SchedulingSnapshotProviderError(SnapshotQueryError):
    """The inputs cannot form one fresh, revision-bound schedule view."""


def _timestamp(value: object, name: str) -> datetime:
    if not isinstance(value, str):
        raise SchedulingSnapshotProviderError(f"{name}: timestamp required")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise SchedulingSnapshotProviderError(f"{name}: timestamp invalid") from None
    if result.tzinfo is None:
        raise SchedulingSnapshotProviderError(f"{name}: timezone required")
    return result.astimezone(UTC)


def _nonblank(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SchedulingSnapshotProviderError(f"{name}: nonblank value required")
    return value


def _sha256(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _index_entities(
    items: object, *, identity_field: str, source_name: str
) -> dict[str, Mapping[str, Any]]:
    if not isinstance(items, list):
        raise SchedulingSnapshotProviderError(
            f"{source_name}: entity collection required"
        )
    indexed: dict[str, Mapping[str, Any]] = {}
    for item in items:
        if not isinstance(item, Mapping):
            raise SchedulingSnapshotProviderError(
                f"{source_name}: entity must be an object"
            )
        identity = _nonblank(
            item.get(identity_field), f"{source_name}.{identity_field}"
        )
        if identity in indexed:
            raise SchedulingSnapshotProviderError(
                f"{source_name}: duplicate {identity_field}"
            )
        indexed[identity] = item
    return indexed


def build_scheduling_snapshot_v1(
    *,
    world_id: str,
    facility: Mapping[str, Any],
    core_facts: Mapping[str, Any],
    active_schedule: Mapping[str, Any] | None,
    now: datetime | None = None,
    max_age: timedelta = timedelta(minutes=2),
) -> dict[str, Any]:
    """Rebuild the exact public v1 document from consistent source cuts.

    ``core_facts`` is the internal Core read model: it must include Core entity
    revisions, order priorities/deadlines, route definitions and eligibility.
    The validated facility cut supplies Simulator route position and physical
    maintenance observations plus their source provenance. The API wire shape
    remains the published ``core.scheduling-snapshot.v1`` schema.
    """
    sampled_at = now or datetime.now(UTC)
    if sampled_at.tzinfo is None:
        raise SchedulingSnapshotProviderError("generated_at: aware timestamp required")
    sampled_at = sampled_at.astimezone(UTC)
    if facility.get("world_id") != world_id or core_facts.get("world_id") != world_id:
        raise SchedulingSnapshotProviderError("world_id: source scope mismatch")

    facility_context = facility.get("simulation_context")
    if not isinstance(facility_context, Mapping):
        raise SchedulingSnapshotProviderError("facility: simulation context required")
    branch_id = _nonblank(facility_context.get("branch_id"), "facility.branch_id")
    run_id = _nonblank(facility_context.get("run_id"), "facility.run_id")
    if core_facts.get("branch_id") != branch_id or core_facts.get("run_id") != run_id:
        raise SchedulingSnapshotProviderError("source run or branch mismatch")
    facility_freshness = facility.get("freshness")
    facility_completeness = facility.get("completeness")
    core_freshness = core_facts.get("freshness")
    if (
        not isinstance(facility_freshness, Mapping)
        or facility_freshness.get("status") != "FRESH"
    ):
        raise SchedulingSnapshotProviderError("facility: source is not fresh")
    if (
        not isinstance(facility_completeness, Mapping)
        or facility_completeness.get("status") != "COMPLETE"
    ):
        raise SchedulingSnapshotProviderError("facility: source is incomplete")
    if (
        not isinstance(core_freshness, Mapping)
        or core_freshness.get("status") != "FRESH"
    ):
        raise SchedulingSnapshotProviderError("Core facts: source is not fresh")

    facility_expiry = facility_freshness.get("valid_until")
    facts_expiry = core_facts.get("valid_until")
    sampled_times = (
        _timestamp(facility.get("snapshot_time"), "facility.snapshot_time"),
        _timestamp(core_facts.get("generated_at"), "core_facts.generated_at"),
    )
    if any(
        instant > sampled_at + timedelta(seconds=2) or sampled_at - instant > max_age
        for instant in sampled_times
    ):
        raise SchedulingSnapshotProviderError("source sample is stale or future-dated")
    expiry_values = [
        _timestamp(facility_expiry, "facility.valid_until"),
        _timestamp(facts_expiry, "core_facts.valid_until"),
        sampled_at + max_age,
        *(instant + max_age for instant in sampled_times),
    ]
    valid_until = min(expiry_values)
    if valid_until <= sampled_at:
        raise SchedulingSnapshotProviderError("source freshness expired")

    facility_lots = facility.get("lots")
    facts_lots = core_facts.get("lots")
    facility_equipment = facility.get("equipment")
    facts_equipment = core_facts.get("equipment")
    by_facility_lot = _index_entities(
        facility_lots, identity_field="lot_id", source_name="facility.lots"
    )
    by_core_lot = _index_entities(
        facts_lots, identity_field="id", source_name="core_facts.lots"
    )
    by_facility_equipment = _index_entities(
        facility_equipment,
        identity_field="equipment_id",
        source_name="facility.equipment",
    )
    by_core_equipment = _index_entities(
        facts_equipment, identity_field="id", source_name="core_facts.equipment"
    )
    if set(by_facility_lot) != set(by_core_lot):
        raise SchedulingSnapshotProviderError("Core and facility lot sets disagree")
    if set(by_facility_equipment) != set(by_core_equipment):
        raise SchedulingSnapshotProviderError(
            "Core and facility equipment sets disagree"
        )

    output_lots: list[dict[str, Any]] = []
    input_revisions: list[tuple[str, str]] = []
    sources = facility.get("sources")
    if not isinstance(sources, list):
        raise SchedulingSnapshotProviderError("facility provenance required")
    source_by_id = _index_entities(
        sources, identity_field="source_id", source_name="facility.sources"
    )
    for lot_id in sorted(by_core_lot):
        core = by_core_lot[lot_id]
        physical = by_facility_lot[lot_id]
        revision = _nonblank(core.get("revision"), f"lots.{lot_id}.revision")
        if physical.get("core_revision") != revision:
            raise SchedulingSnapshotProviderError(
                f"lots.{lot_id}: Core revision mismatch"
            )
        provenance = physical.get("provenance")
        if not isinstance(provenance, list) or not provenance:
            raise SchedulingSnapshotProviderError(f"lots.{lot_id}: provenance missing")
        referenced = [source_by_id.get(identity) for identity in provenance]
        if not any(
            isinstance(source, Mapping)
            and source.get("authority") == "CORE_CANONICAL"
            and source.get("revision") == revision
            for source in referenced
        ):
            raise SchedulingSnapshotProviderError(
                f"lots.{lot_id}: Core provenance mismatch"
            )
        route = physical.get("route_position")
        expected_route = core.get("route_position")
        if not isinstance(route, Mapping) or not isinstance(expected_route, Mapping):
            raise SchedulingSnapshotProviderError(
                f"lots.{lot_id}: route position unavailable"
            )
        route_fields = ("route_id", "visit_id", "position", "operation_class_id")
        if any(route.get(field) != expected_route.get(field) for field in route_fields):
            raise SchedulingSnapshotProviderError(
                f"lots.{lot_id}: route position mismatch"
            )
        eligible = core.get("eligible_equipment_ids")
        if (
            not isinstance(eligible, list)
            or not eligible
            or any(not isinstance(item, str) or not item.strip() for item in eligible)
            or len(set(eligible)) != len(eligible)
        ):
            raise SchedulingSnapshotProviderError(
                f"lots.{lot_id}: resource eligibility unavailable"
            )
        if any(item not in by_core_equipment for item in eligible):
            raise SchedulingSnapshotProviderError(
                f"lots.{lot_id}: eligible resource is unknown"
            )
        output_lots.append(
            {
                "id": lot_id,
                "revision": revision,
                "route_position": {field: route[field] for field in route_fields},
                "priority": core.get("priority"),
                "due_at": core.get("due_at"),
                "eligible_equipment_ids": sorted(set(eligible)),
            }
        )
        input_revisions.append((f"lot:{lot_id}", revision))

    output_equipment: list[dict[str, Any]] = []
    for equipment_id in sorted(by_core_equipment):
        core = by_core_equipment[equipment_id]
        physical = by_facility_equipment[equipment_id]
        revision = _nonblank(core.get("revision"), f"equipment.{equipment_id}.revision")
        if physical.get("core_revision") != revision:
            raise SchedulingSnapshotProviderError(
                f"equipment.{equipment_id}: Core revision mismatch"
            )
        state = physical.get("maintenance_state")
        if not isinstance(state, str) or not state.strip():
            raise SchedulingSnapshotProviderError(
                f"equipment.{equipment_id}: maintenance state unavailable"
            )
        provenance = physical.get("provenance")
        if not isinstance(provenance, list) or not provenance:
            raise SchedulingSnapshotProviderError(
                f"equipment.{equipment_id}: provenance missing"
            )
        referenced = [source_by_id.get(identity) for identity in provenance]
        if not any(
            isinstance(source, Mapping)
            and source.get("authority") == "CORE_CANONICAL"
            and source.get("revision") == revision
            for source in referenced
        ) or not any(
            isinstance(source, Mapping)
            and source.get("authority") == "SIMULATOR_PHYSICAL"
            for source in referenced
        ):
            raise SchedulingSnapshotProviderError(
                f"equipment.{equipment_id}: provenance mismatch"
            )
        output_equipment.append(
            {"id": equipment_id, "revision": revision, "maintenance_state": state}
        )
        input_revisions.append((f"equipment:{equipment_id}", revision))

    schedule_version: str | None = None
    schedule_revision: str | None = None
    if active_schedule is not None:
        if (
            active_schedule.get("world_id") != world_id
            or active_schedule.get("schedule_branch_id") != branch_id
        ):
            raise SchedulingSnapshotProviderError("active schedule scope mismatch")
        if active_schedule.get("schedule_status") != "ACTIVE":
            raise SchedulingSnapshotProviderError(
                "active schedule projection is invalid"
            )
        schedule_version = _nonblank(
            active_schedule.get("aggregate_id"), "active_schedule.schedule_id"
        )
        schedule_revision = _nonblank(
            active_schedule.get("schedule_revision"),
            "active_schedule.schedule_revision",
        )
        input_revisions.append((f"schedule:{schedule_version}", schedule_revision))
        input_revisions.append(
            (
                f"schedule-event:{schedule_version}",
                _nonblank(
                    active_schedule.get("source_event_id"),
                    "active_schedule.source_event_id",
                ),
            )
        )

    facility_revision = _nonblank(
        facility.get("snapshot_revision"), "facility.snapshot_revision"
    )
    core_revision = _nonblank(
        core_facts.get("snapshot_revision"), "core_facts.snapshot_revision"
    )
    if re.fullmatch(r"sha256:[0-9a-f]{64}", core_revision) is None:
        raise SchedulingSnapshotProviderError("Core facts snapshot revision invalid")
    revision = _sha256(
        {
            "contract_version": "core.scheduling-snapshot.v1",
            "world_id": world_id,
            "branch_id": branch_id,
            "run_id": run_id,
            "facility_revision": facility_revision,
            "core_revision": core_revision,
            "source_revisions": sorted(input_revisions),
        }
    )
    document = {
        "contract_version": "core.scheduling-snapshot.v1",
        "world_id": world_id,
        "snapshot_revision": revision,
        "generated_at": sampled_at.isoformat().replace("+00:00", "Z"),
        "freshness": {
            "status": "FRESH",
            "valid_until": valid_until.isoformat().replace("+00:00", "Z"),
        },
        "lots": output_lots,
        "equipment": output_equipment,
        "current_schedule_version": schedule_version,
    }
    return _validate_snapshot(document, world_id)


class PostgresSchedulingSnapshotProvider:
    """Production provider rebuilding from persisted Twin cuts and projections."""

    def __init__(
        self,
        *,
        connect: Callable[[], Any],
        core_source: CoreSchedulingFactsSource,
        world_id: str,
        branch_id: str,
    ) -> None:
        self._connect = connect
        self._core_source = core_source
        self._world_id = _nonblank(world_id, "world_id")
        self._branch_id = _nonblank(branch_id, "branch_id")

    def __call__(self, world_id: str) -> Mapping[str, Any]:
        if world_id != self._world_id:
            raise SchedulingSnapshotProviderError("requested world unavailable")

        def read_twin_cut() -> (
            tuple[dict[str, Any], Mapping[str, Any] | None, str, str]
        ):
            with self._connect() as connection, connection.transaction():
                connection.execute(
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                )
                row = connection.execute(
                    "SELECT document, snapshot_revision FROM twin.facility_snapshot "
                    "WHERE world_id=%s AND branch_id=%s AND projection_status='FRESH'",
                    (world_id, self._branch_id),
                ).fetchone()
                revision = connection.execute(
                    "SELECT status, source_event_id FROM twin.projection_revision "
                    "WHERE world_id=%s AND branch_id=%s",
                    (world_id, self._branch_id),
                ).fetchone()
                if row is None or revision is None or revision["status"] != "FRESH":
                    raise SchedulingSnapshotProviderError(
                        "Twin projection is unavailable"
                    )
                facility = row["document"]
                if isinstance(facility, str):
                    facility = json.loads(facility)
                schedule_rows = connection.execute(
                    "SELECT aggregate_id, aggregate_version, state, source_event_id "
                    "FROM twin.projection_entity "
                    "WHERE world_id=%s AND branch_id=%s AND aggregate_type='Schedule' "
                    "ORDER BY updated_at DESC, aggregate_id",
                    (world_id, self._branch_id),
                ).fetchall()
                active_schedules = []
                for schedule_row in schedule_rows:
                    state = schedule_row["state"]
                    if isinstance(state, str):
                        try:
                            state = json.loads(state)
                        except ValueError as exc:
                            raise SchedulingSnapshotProviderError(
                                "schedule projection is invalid"
                            ) from exc
                    if not isinstance(state, Mapping):
                        raise SchedulingSnapshotProviderError(
                            "schedule projection is invalid"
                        )
                    if (
                        state.get("aggregate_id") != schedule_row["aggregate_id"]
                        or state.get("aggregate_version")
                        != schedule_row["aggregate_version"]
                        or state.get("source_event_id")
                        != schedule_row["source_event_id"]
                    ):
                        raise SchedulingSnapshotProviderError(
                            "schedule projection binding mismatch"
                        )
                    if state.get("schedule_status") == "ACTIVE":
                        # World and branch are authoritative partition keys in
                        # PostgreSQL; the projected event state intentionally
                        # carries the schedule branch but not a duplicate world.
                        active_schedules.append({**state, "world_id": world_id})
                    elif state.get("schedule_status") != "INVALIDATED":
                        raise SchedulingSnapshotProviderError(
                            "schedule projection status is invalid"
                        )
                if len(active_schedules) > 1:
                    raise SchedulingSnapshotProviderError(
                        "multiple active schedules projected"
                    )
                active = active_schedules[0] if active_schedules else None
                if not isinstance(facility, Mapping):
                    raise SchedulingSnapshotProviderError(
                        "Twin facility projection is invalid"
                    )
                return (
                    dict(facility),
                    active,
                    str(row["snapshot_revision"]),
                    str(revision["source_event_id"]),
                )

        facility, active, facility_revision, projection_event_id = read_twin_cut()
        context = facility.get("simulation_context")
        if not isinstance(context, Mapping):
            raise SchedulingSnapshotProviderError("facility simulation context missing")
        branch_id = _nonblank(context.get("branch_id"), "facility.branch_id")
        simulation_run_id = _nonblank(context.get("run_id"), "facility.run_id")
        lot_visit_ids: dict[str, str] = {}
        for item in facility.get("lots", []):
            if not isinstance(item, Mapping):
                raise SchedulingSnapshotProviderError("facility lot is invalid")
            lot_id = _nonblank(item.get("lot_id"), "facility.lot_id")
            route_position = item.get("route_position")
            if not isinstance(route_position, Mapping):
                raise SchedulingSnapshotProviderError(
                    f"facility lot {lot_id}: route position unavailable"
                )
            visit_id = _nonblank(route_position.get("visit_id"), "facility.visit_id")
            lot_visit_ids[lot_id] = visit_id
        if len(lot_visit_ids) != len(facility.get("lots", [])):
            raise SchedulingSnapshotProviderError("duplicate facility lot identity")
        equipment_ids = tuple(
            sorted(
                _nonblank(item.get("equipment_id"), "facility.equipment_id")
                for item in facility.get("equipment", [])
                if isinstance(item, Mapping)
            )
        )
        core_facts = self._core_source.read_current(
            world_id=world_id,
            branch_id=branch_id,
            simulation_run_id=simulation_run_id,
            lot_visit_ids=lot_visit_ids,
            equipment_ids=equipment_ids,
        )
        (
            current_facility,
            current_active,
            current_facility_revision,
            current_event_id,
        ) = read_twin_cut()
        if (
            current_facility_revision != facility_revision
            or current_event_id != projection_event_id
            or current_active != active
        ):
            raise SchedulingSnapshotProviderError(
                "Twin projection changed during source reconciliation"
            )
        if (
            core_facts.get("branch_id") != branch_id
            or core_facts.get("run_id") != simulation_run_id
        ):
            raise SchedulingSnapshotProviderError("Core source context mismatch")
        return build_scheduling_snapshot_v1(
            world_id=world_id,
            facility=current_facility,
            core_facts=core_facts,
            active_schedule=current_active,
        )
