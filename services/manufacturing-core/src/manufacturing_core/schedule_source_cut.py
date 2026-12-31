"""Core canonical scheduling source cut and deterministic digest/fingerprint."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC
from typing import Any

from manufacturing_core.scheduling_facts_v1 import (
    CONTRACT_VERSION as SCHEDULING_FACTS_CONTRACT,
)
from manufacturing_core.scheduling_facts_v1 import (
    SchedulingFactsError,
)

_TERMINAL_LOT_STATES = frozenset({"COMPLETED", "SCRAPPED", "CANCELLED"})
_TERMINAL_ORDER_STATES = frozenset({"COMPLETED", "CANCELLED"})
CANONICAL_SOURCE_CUT_LOCK_KEY = "cap:core:canonical-scheduling-source-cut:v1"
CANONICAL_SOURCE_CUT_TABLES = frozenset(
    {
        "equipment",
        "manufacturing_route",
        "route_visit",
        "production_order",
        "production_order_state",
        "lot",
        "lot_state",
    }
)


def acquire_canonical_source_cut_shared_lock(connection: Any) -> None:
    """Acquire shared transaction-scoped advisory lock for canonical source reads."""
    connection.execute(
        "SELECT pg_catalog.pg_advisory_xact_lock_shared("
        "pg_catalog.hashtextextended(%s, 0))",
        (CANONICAL_SOURCE_CUT_LOCK_KEY,),
    )


def acquire_canonical_source_cut_write_lock(connection: Any) -> None:
    """Acquire exclusive transaction-scoped advisory lock before canonical writes."""
    connection.execute(
        "SELECT pg_catalog.pg_advisory_xact_lock("
        "pg_catalog.hashtextextended(%s, 0))",
        (CANONICAL_SOURCE_CUT_LOCK_KEY,),
    )


@dataclass(frozen=True, slots=True)
class CanonicalScheduleSourceCut:
    """Authoritative Core DB cut used for ScheduleActivation and Validator alignment."""

    world_id: str
    run_id: str
    branch_id: str
    source_revision_id: str
    source_digest: str
    lot_visit_pairs: frozenset[tuple[str, str]]
    equipment_ids: frozenset[str]


def _canonical_json(payload: object) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def compute_revision_vector_fingerprint(
    source_revisions: list[tuple[str, str]],
) -> str:
    """Return a non-monotonic revision-vector fingerprint (distinct from content digest)."""
    digest = hashlib.sha256(_canonical_json(sorted(source_revisions))).hexdigest()
    return f"rev-fp-v1:{digest}"


def compute_canonical_source_digest(
    *,
    world_id: str,
    branch_id: str,
    run_id: str,
    source_revisions: list[tuple[str, str]],
    lots: list[dict[str, Any]],
    equipment: list[dict[str, str]],
) -> str:
    """Compute the exact core.scheduling-facts.v1 SHA-256 content digest."""
    payload = {
        "contract_version": SCHEDULING_FACTS_CONTRACT,
        "world_id": world_id,
        "branch_id": branch_id,
        "simulation_run_id": run_id,
        "source_revisions": sorted(source_revisions),
        "source_facts": {"lots": lots, "equipment": equipment},
    }
    return "sha256:" + hashlib.sha256(_canonical_json(payload)).hexdigest()


def read_canonical_scheduling_source_cut(
    connection: Any,
    *,
    world_id: str,
    run_id: str,
    branch_id: str,
    lock_for_share: bool = True,
) -> CanonicalScheduleSourceCut:
    """Read all six canonical Core tables in deterministic order with optional FOR SHARE."""
    if lock_for_share:
        acquire_canonical_source_cut_shared_lock(connection)
    lot_suffix = " FOR SHARE" if lock_for_share else ""

    equipment_rows = connection.execute(
        "SELECT id, revision FROM core.equipment ORDER BY id"
    ).fetchall()
    order_rows = connection.execute(
        "SELECT id, revision, route_id, priority, due_at FROM core.production_order ORDER BY id"
    ).fetchall()
    order_state_rows = connection.execute(
        "SELECT id, revision, lifecycle_state FROM core.production_order_state ORDER BY id"
    ).fetchall()
    visit_rows = connection.execute(
        "SELECT route_id, id, revision, position, operation_class_id, equipment_id "
        "FROM core.route_visit ORDER BY route_id, id"
    ).fetchall()
    lot_rows = connection.execute(
        f"SELECT id, revision, order_id FROM core.lot ORDER BY id{lot_suffix}"
    ).fetchall()
    lot_state_rows = connection.execute(
        "SELECT id, revision, lifecycle_state, execution_state "
        f"FROM core.lot_state ORDER BY id{lot_suffix}"
    ).fetchall()

    orders_by_id: dict[str, Mapping[str, Any]] = {
        str(row["id"]): row for row in order_rows
    }
    order_states_by_id: dict[str, Mapping[str, Any]] = {
        str(row["id"]): row for row in order_state_rows
    }
    lot_states_by_id: dict[str, Mapping[str, Any]] = {
        str(row["id"]): row for row in lot_state_rows
    }
    visits_by_route: dict[str, list[Mapping[str, Any]]] = {}
    for row in visit_rows:
        visits_by_route.setdefault(str(row["route_id"]), []).append(row)
    for route_visits in visits_by_route.values():
        route_visits.sort(key=lambda item: (int(item["position"]), str(item["id"])))

    source_revisions: list[tuple[str, str]] = []
    equipment: list[dict[str, str]] = []
    equipment_ids: set[str] = set()
    for row in equipment_rows:
        eq_id = str(row["id"])
        eq_rev = str(row["revision"])
        equipment.append({"id": eq_id, "revision": eq_rev})
        equipment_ids.add(eq_id)
        source_revisions.append((f"equipment:{eq_id}", eq_rev))

    lots: list[dict[str, Any]] = []
    lot_visit_pairs: set[tuple[str, str]] = set()
    for row in lot_rows:
        lot_id = str(row["id"])
        lot_rev = str(row["revision"])
        order_id = str(row["order_id"])
        lot_state = lot_states_by_id.get(lot_id)
        order_state = order_states_by_id.get(order_id)
        if (
            lot_state is not None
            and str(lot_state["lifecycle_state"]) in _TERMINAL_LOT_STATES
        ):
            continue
        if (
            order_state is not None
            and str(order_state["lifecycle_state"]) in _TERMINAL_ORDER_STATES
        ):
            continue
        order = orders_by_id.get(order_id)
        if order is None:
            raise SchedulingFactsError("LOT_ORDER_NOT_FOUND")
        if order["priority"] is None or order["due_at"] is None:
            raise SchedulingFactsError("ORDER_SCHEDULING_FACTS_INCOMPLETE")
        due_at = order["due_at"]
        if due_at.tzinfo is None or due_at.utcoffset() is None:
            raise SchedulingFactsError("ORDER_DUE_DATE_INVALID")
        route_id = str(order["route_id"])
        route_visits = visits_by_route.get(route_id)
        if not route_visits:
            raise SchedulingFactsError("LOT_ROUTE_VISIT_NOT_FOUND")
        visit = route_visits[0]
        visit_id = str(visit["id"])
        visit_rev = str(visit["revision"])

        lots.append(
            {
                "id": lot_id,
                "revision": lot_rev,
                "route_position": {
                    "route_id": route_id,
                    "visit_id": visit_id,
                    "position": int(visit["position"]),
                    "operation_class_id": str(visit["operation_class_id"]),
                },
                "priority": int(order["priority"]),
                "due_at": due_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                "eligible_equipment_ids": [str(visit["equipment_id"])],
            }
        )
        lot_visit_pairs.add((lot_id, visit_id))
        source_revisions.extend(
            (
                (f"lot:{lot_id}", lot_rev),
                (f"order:{order_id}", str(order["revision"])),
                (f"route-visit:{visit_id}", visit_rev),
            )
        )
        if lot_state is not None:
            source_revisions.append((f"lot-state:{lot_id}", str(lot_state["revision"])))
        if order_state is not None:
            source_revisions.append(
                (f"order-state:{order_id}", str(order_state["revision"]))
            )

    source_revision_id = compute_revision_vector_fingerprint(source_revisions)
    source_digest = compute_canonical_source_digest(
        world_id=world_id,
        branch_id=branch_id,
        run_id=run_id,
        source_revisions=source_revisions,
        lots=lots,
        equipment=equipment,
    )
    return CanonicalScheduleSourceCut(
        world_id=world_id,
        run_id=run_id,
        branch_id=branch_id,
        source_revision_id=source_revision_id,
        source_digest=source_digest,
        lot_visit_pairs=frozenset(lot_visit_pairs),
        equipment_ids=frozenset(equipment_ids),
    )
