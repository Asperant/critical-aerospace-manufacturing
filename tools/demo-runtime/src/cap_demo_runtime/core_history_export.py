"""Bind a versioned Simulator history run to authenticated Core snapshots."""

from __future__ import annotations

from collections.abc import Callable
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

from .core_history_scenario import (
    component_history_scenario_from_core_snapshot,
    m2_tardiness_cohort_scenario_from_core_snapshot,
    scenario_from_core_snapshot,
)


class IdentitySnapshotQueryPort(Protocol):
    def query(
        self, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimulatorIdentitySnapshotV1: ...


def export_core_bound_history(
    seed_set: SeedSet,
    *,
    core_order_id: str,
    world_id: str,
    branch_id: str,
    source: IdentitySnapshotQueryPort,
) -> dict[str, Any]:
    """Create and export a scenario using exact Core identities and revisions.

    A first read supplies the canonical scenario inputs. The function then
    re-reads Core under each deterministic final run ID and requires the complete
    identity closure to remain unchanged before exporting any history.
    """
    if not core_order_id.strip() or not world_id.strip() or not branch_id.strip():
        raise ValueError("Core order, world and branch bindings are required")
    probe_request = SimulatorIdentitySnapshotRequestV1(
        contract_version="core.simulator-identity-snapshot.v1",
        order_id=core_order_id,
        world_id=world_id,
        simulation_run_id="core-history-input-snapshot-v1",
        branch_id=branch_id,
    )
    initial = source.query(probe_request)
    if not isinstance(initial, SimulatorIdentitySnapshotV1):
        raise TypeError("Core query port returned an invalid identity snapshot")
    return _export_core_bound_scenario(
        seed_set,
        initial,
        core_order_id=core_order_id,
        branch_id=branch_id,
        source=source,
        build_scenario=scenario_from_core_snapshot,
    )


def export_core_bound_component_history(
    seed_set: SeedSet,
    *,
    core_order_id: str,
    world_id: str,
    branch_id: str,
    source: IdentitySnapshotQueryPort,
) -> dict[str, Any]:
    """Export synthetic component operations bound to exact Core identities."""
    if not core_order_id.strip() or not world_id.strip() or not branch_id.strip():
        raise ValueError("Core order, world and branch bindings are required")
    probe_request = SimulatorIdentitySnapshotRequestV1(
        contract_version="core.simulator-identity-snapshot.v1",
        order_id=core_order_id,
        world_id=world_id,
        simulation_run_id="core-component-history-input-snapshot-v1",
        branch_id=branch_id,
    )
    initial = source.query(probe_request)
    if not isinstance(initial, SimulatorIdentitySnapshotV1):
        raise TypeError("Core query port returned an invalid identity snapshot")
    return _export_core_bound_scenario(
        seed_set,
        initial,
        core_order_id=core_order_id,
        branch_id=branch_id,
        source=source,
        build_scenario=component_history_scenario_from_core_snapshot,
    )


def export_core_bound_m2_tardiness_cohort(
    seed_set: SeedSet,
    *,
    core_order_id: str,
    world_id: str,
    branch_id: str,
    source: IdentitySnapshotQueryPort,
) -> dict[str, Any]:
    """Export a multi-lot history carrying configured synthetic lot deadlines."""
    if not core_order_id.strip() or not world_id.strip() or not branch_id.strip():
        raise ValueError("Core order, world and branch bindings are required")
    probe_request = SimulatorIdentitySnapshotRequestV1(
        contract_version="core.simulator-identity-snapshot.v1",
        order_id=core_order_id,
        world_id=world_id,
        simulation_run_id="core-m2-tardiness-cohort-input-snapshot-v1",
        branch_id=branch_id,
    )
    initial = source.query(probe_request)
    if not isinstance(initial, SimulatorIdentitySnapshotV1):
        raise TypeError("Core query port returned an invalid identity snapshot")
    return _export_core_bound_scenario(
        seed_set,
        initial,
        core_order_id=core_order_id,
        branch_id=branch_id,
        source=source,
        build_scenario=m2_tardiness_cohort_scenario_from_core_snapshot,
    )


def _export_core_bound_scenario(
    seed_set: SeedSet,
    initial: SimulatorIdentitySnapshotV1,
    *,
    core_order_id: str,
    branch_id: str,
    source: IdentitySnapshotQueryPort,
    build_scenario: Callable[[SimulatorIdentitySnapshotV1], ScenarioVersion],
) -> dict[str, Any]:
    scenario = build_scenario(initial)
    exact_snapshots: list[CoreSnapshot] = []
    expected_facts = _snapshot_identity_facts(initial)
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
        exact = source.query(request)
        if not isinstance(exact, SimulatorIdentitySnapshotV1):
            raise TypeError("Core query port returned an invalid identity snapshot")
        if _snapshot_identity_facts(exact) != expected_facts:
            raise ValueError("Core identity facts changed while preparing the run")
        exact_snapshots.append(exact.model_dump(mode="json"))  # type: ignore[arg-type]
    return export_operational_history_v3(
        scenario,
        seed_set,
        branch_id=branch_id,
        core_snapshots=exact_snapshots,
    )


def _snapshot_identity_facts(
    snapshot: SimulatorIdentitySnapshotV1,
) -> dict[str, Any]:
    """Exclude only query context and digest; retain every canonical identity."""
    value = snapshot.model_dump(mode="json")
    return {
        key: item
        for key, item in value.items()
        if key not in {"simulation_run_id", "core_snapshot_digest"}
    }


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
