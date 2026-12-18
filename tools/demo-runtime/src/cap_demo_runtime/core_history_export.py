"""Bind a versioned Simulator history run to authenticated Core snapshots."""

from __future__ import annotations

from typing import Any, Protocol

from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
)
from manufacturing_simulator.history_binding import (
    CoreSnapshot,
    export_operational_history_v3,
    simulation_run_id_for,
)
from manufacturing_simulator.scenario_library import ScenarioVersion, SeedSet


class IdentitySnapshotQueryPort(Protocol):
    def query(
        self, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimulatorIdentitySnapshotV1: ...


def export_history_with_core_snapshots(
    scenario: ScenarioVersion,
    seed_set: SeedSet,
    *,
    core_order_id: str,
    branch_id: str,
    source: IdentitySnapshotQueryPort,
) -> dict[str, Any]:
    """Query Core for every exact run context before exporting v3 history.

    ``core_order_id`` must identify an existing Core order. This function never
    maps Simulator IDs to Core IDs; the downstream v3 binder joins only equal
    identifiers returned in each authenticated Core snapshot. A missing or
    mismatched world fails in Core before an artifact is returned.
    """
    if not isinstance(core_order_id, str) or not core_order_id.strip():
        raise ValueError("core_order_id is required")
    snapshots: list[CoreSnapshot] = []
    for seed in seed_set.seeds:
        request = SimulatorIdentitySnapshotRequestV1(
            contract_version="core.simulator-identity-snapshot.v1",
            order_id=core_order_id,
            world_id=scenario.facility.world_id,
            simulation_run_id=simulation_run_id_for(
                scenario, seed_set, seed=seed, branch_id=branch_id
            ),
            branch_id=branch_id,
        )
        snapshot = source.query(request)
        if not isinstance(snapshot, SimulatorIdentitySnapshotV1):
            raise TypeError("Core query port returned an invalid snapshot")
        snapshots.append(snapshot.model_dump(mode="json"))  # type: ignore[arg-type]
    return export_operational_history_v3(
        scenario,
        seed_set,
        branch_id=branch_id,
        core_snapshots=snapshots,
    )
