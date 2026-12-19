"""Bind a committed Core dispatch fact to one persisted Simulator state cut.

The Core aggregate revision and Simulator local revision are independent opaque
values. This adapter joins them only through the canonical identity binding in a
durable physical-state snapshot captured for the exact world/run/branch.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from manufacturing_simulator.dispatch import (
    CoreDispatchRevisionBinding,
    DispatchGate,
)


class CoreDispatchBindingError(ValueError):
    """A Core dispatch cannot be bound to the supplied Simulator state cut."""


def bind_core_dispatch_to_physical_snapshot(
    core_event: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    *,
    world_id: str,
    simulation_run_id: str,
    branch_id: str,
    now: datetime,
    max_age_seconds: int,
) -> CoreDispatchRevisionBinding:
    """Return a correspondence only when both exact identities are present.

    ``snapshot`` must be the result of ``read_latest_physical_state_v1`` using
    the Simulator runtime's restricted snapshot-store principal. That reader
    verifies the immutable snapshot digest and the exact run bindings. The
    physical snapshot itself carries the Core revisions captured in the same
    repeatable-read producer transaction as the Simulator-local state.
    """
    if max_age_seconds < 0 or now.tzinfo is None or now.utcoffset() is None:
        raise CoreDispatchBindingError("BINDING_FRESHNESS_POLICY_INVALID")
    required_event = {
        "event_type",
        "schema_version",
        "aggregate_type",
        "aggregate_id",
        "aggregate_version",
        "lot_id",
        "lot_revision",
        "dispatch_id",
    }
    if set(core_event) != required_event:
        raise CoreDispatchBindingError("CORE_AUTHORIZATION_INVALID")
    if (
        core_event["event_type"] != "production.lot-dispatch-authorized"
        or type(core_event["schema_version"]) is not int
        or core_event["schema_version"] != 1
        or core_event["aggregate_type"] != "Lot"
        or core_event["aggregate_id"] != core_event["lot_id"]
        or type(core_event["aggregate_version"]) is not int
        or core_event["aggregate_version"] < 1
    ):
        raise CoreDispatchBindingError("CORE_AUTHORIZATION_INVALID")
    for field in ("lot_id", "lot_revision", "dispatch_id"):
        value = core_event[field]
        if (
            not isinstance(value, str)
            or not value.strip()
            or any(c.isspace() for c in value)
        ):
            raise CoreDispatchBindingError("CORE_AUTHORIZATION_INVALID")
    expected_context = (world_id, simulation_run_id, branch_id)
    if any(
        not isinstance(value, str) or not value.strip() for value in expected_context
    ):
        raise CoreDispatchBindingError("BINDING_CONTEXT_INCOMPLETE")
    if (
        snapshot.get("contract_version") != "simulator.physical-facility-state.v1"
        or (
            snapshot.get("world_id"),
            snapshot.get("simulation_run_id"),
            snapshot.get("branch_id"),
        )
        != expected_context
    ):
        raise CoreDispatchBindingError("BINDING_CONTEXT_MISMATCH")
    state_revision = snapshot.get("state_revision")
    if not isinstance(state_revision, str) or not state_revision.strip():
        raise CoreDispatchBindingError("SIMULATOR_STATE_REVISION_MISSING")
    try:
        captured_at = datetime.fromisoformat(
            str(snapshot["captured_at"]).replace("Z", "+00:00")
        )
    except (KeyError, ValueError) as exc:
        raise CoreDispatchBindingError("SNAPSHOT_CAPTURE_TIME_INVALID") from exc
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise CoreDispatchBindingError("SNAPSHOT_CAPTURE_TIME_INVALID")
    age = (now.astimezone(UTC) - captured_at.astimezone(UTC)).total_seconds()
    if age < 0 or age > max_age_seconds:
        raise CoreDispatchBindingError("SIMULATOR_SNAPSHOT_STALE")

    lot_id = core_event["lot_id"]
    physical_lots = snapshot.get("lots")
    canonical = snapshot.get("canonical_bindings")
    canonical_lots = canonical.get("lots") if isinstance(canonical, Mapping) else None
    if not isinstance(physical_lots, list) or not isinstance(canonical_lots, list):
        raise CoreDispatchBindingError("LOT_CORRESPONDENCE_MISSING")
    local_matches = [
        lot
        for lot in physical_lots
        if isinstance(lot, Mapping) and lot.get("lot_id") == lot_id
    ]
    core_matches = [
        lot
        for lot in canonical_lots
        if isinstance(lot, Mapping) and lot.get("lot_id") == lot_id
    ]
    if len(local_matches) != 1 or len(core_matches) != 1:
        raise CoreDispatchBindingError("LOT_CORRESPONDENCE_MISSING")
    local_revision = local_matches[0].get("local_revision")
    core_revision = core_matches[0].get("core_revision")
    if (
        not isinstance(local_revision, str)
        or not local_revision.strip()
        or not isinstance(core_revision, str)
        or not core_revision.strip()
        or core_revision != core_event["lot_revision"]
    ):
        raise CoreDispatchBindingError("CORE_REVISION_CORRESPONDENCE_MISMATCH")
    return CoreDispatchRevisionBinding(
        dispatch_id=core_event["dispatch_id"],
        lot_id=lot_id,
        core_revision=core_revision,
        simulator_revision=local_revision,
        world_id=world_id,
        simulation_run_id=simulation_run_id,
        branch_id=branch_id,
        simulator_state_revision=state_revision,
        captured_at=captured_at.astimezone(UTC),
    )


def authorize_core_dispatch(
    gate: DispatchGate,
    core_event: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    *,
    world_id: str,
    simulation_run_id: str,
    branch_id: str,
    now: datetime,
    max_age_seconds: int,
) -> CoreDispatchRevisionBinding:
    """Validate the persisted correspondence before granting the gate fact."""
    return gate.authorize(
        core_event,
        snapshot=snapshot,
        world_id=world_id,
        simulation_run_id=simulation_run_id,
        branch_id=branch_id,
        now=now,
        max_age_seconds=max_age_seconds,
    )
