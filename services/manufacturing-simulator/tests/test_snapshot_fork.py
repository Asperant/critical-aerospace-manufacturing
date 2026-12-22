"""WP-SIM-004 versioned world snapshot, restore, fork, and isolation tests (AV-SCEN-09/10)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from manufacturing_simulator import (
    WORLD_SNAPSHOT_SCHEMA,
    EventSpec,
    Kernel,
    ListPublisher,
    ScenarioEngine,
    WorldScopeMismatchError,
    WorldSnapshotError,
    WorldSnapshotV1,
    assert_world_scope,
    capture_world_snapshot,
    edd,
    fifo,
    fork_isolated_world,
    inject_scoped_event,
    make_payload,
    read_world_snapshot,
    restore_world_snapshot,
    write_world_snapshot,
)
from manufacturing_simulator.operations import (
    EquipmentSpec,
    FacilityConfig,
    HoldSpec,
    LotSpec,
    OperationalFacility,
    RouteSpec,
    VisitSpec,
    scenario_config,
)


def _sample_facility_config(*, world_id: str = "WORLD-PRIMARY") -> FacilityConfig:
    return FacilityConfig(
        world_id=world_id,
        equipment=(
            EquipmentSpec(
                equipment_id="EQ-1",
                operation_classes=("MILL",),
                mtbf=200,
                mttr=15,
                degrade_after=20,
                critical_after=60,
            ),
            EquipmentSpec(
                equipment_id="EQ-2",
                operation_classes=("MILL",),
                mtbf=300,
                mttr=10,
            ),
        ),
        routes=(
            RouteSpec(
                route_id="ROUTE-1",
                revision="route-r1",
                visits=(
                    VisitSpec(
                        visit_id="V1",
                        operation_class="MILL",
                        eligible_equipment=("EQ-1", "EQ-2"),
                        mean_duration=25,
                        inspect=True,
                        defect_per_mille=100,
                    ),
                    VisitSpec(
                        visit_id="V2",
                        operation_class="MILL",
                        eligible_equipment=("EQ-1", "EQ-2"),
                        mean_duration=30,
                    ),
                ),
            ),
        ),
        lots=(
            LotSpec(
                lot_id="LOT-A",
                order_id="ORD-1",
                route_id="ROUTE-1",
                release_at=0,
                due_at=80,
            ),
            LotSpec(
                lot_id="LOT-B",
                order_id="ORD-1",
                route_id="ROUTE-1",
                release_at=5,
                due_at=90,
            ),
            LotSpec(
                lot_id="LOT-C",
                order_id="ORD-1",
                route_id="ROUTE-1",
                release_at=10,
                due_at=70,
            ),
        ),
        holds=(HoldSpec(lot_id="LOT-B", placed_at=12, released_at=22),),
    )


def _build_world(
    cfg: FacilityConfig, *, seed: int = 42, horizon: int = 500, policy=None
):
    publisher = ListPublisher()
    facility = OperationalFacility(
        cfg,
        provider=fifo() if policy is None else policy,
        publisher=publisher,
    )
    sc = scenario_config(cfg, seed=seed, horizon=horizon, scenario_id="wp-sim-004-test")
    handlers = facility.handlers()
    world = ScenarioEngine(handlers).initialize(sc)
    kernel = Kernel(world, handlers)
    return kernel, facility, publisher


def test_mid_run_snapshot_and_restore_matches_uninterrupted_primary_run() -> None:
    cfg = _sample_facility_config()
    primary_k, primary_f, _ = _build_world(cfg, seed=101, horizon=600)
    # Run first 8 events
    primary_k.run(600, 8)
    snapshot = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-MID-8",
        kernel=primary_k,
        facility=primary_f,
        facility_config=cfg,
    )
    assert snapshot.schema_version == WORLD_SNAPSHOT_SCHEMA
    assert snapshot.content_digest.startswith("sha256:")

    # Finish primary uninterrupted
    primary_k.run(600, 500)
    restored = restore_world_snapshot(snapshot, provider=fifo())
    restored.kernel.run(600, 500)

    assert restored.kernel.world.clock.now == primary_k.world.clock.now
    assert restored.facility.lot_reports() == primary_f.lot_reports()
    assert restored.facility.equipment_reports() == primary_f.equipment_reports()
    assert restored.kernel.records() == primary_k.records()


def test_fork_isolation_never_mutates_parent_snapshot_or_primary_world() -> None:
    cfg = _sample_facility_config()
    primary_k, primary_f, _ = _build_world(cfg, seed=77, horizon=600)
    primary_k.run(600, 6)
    snapshot = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-FORK-BASE",
        kernel=primary_k,
        facility=primary_f,
        facility_config=cfg,
    )
    before_digest = snapshot.content_digest
    before_primary_reports = primary_f.lot_reports()
    before_primary_now = primary_k.world.clock.now

    # Fork with a different dispatch rule and inject an equipment failure into the fork
    fork = fork_isolated_world(
        snapshot,
        fork_world_id="WORLD-WHATIF-1",
        common_random_numbers=True,
        provider=edd(),
        extra_events=(
            EventSpec(
                time=primary_k.world.clock.now + 1,
                kind="equipment.fail",
                payload=make_payload(
                    {"equipment": "EQ-1", "gen": -1, "world_id": "WORLD-WHATIF-1"}
                ),
                event_id="fork-fail-1",
            ),
        ),
    )
    fork.kernel.run(600, 500)

    assert fork.world_id == "WORLD-WHATIF-1"
    assert fork.facility_config.world_id == "WORLD-WHATIF-1"
    # Parent snapshot and primary world state remain completely untouched
    assert snapshot.content_digest == before_digest
    assert primary_f.lot_reports() == before_primary_reports
    assert primary_k.world.clock.now == before_primary_now


def test_world_scope_guards_reject_same_world_fork_and_cross_world_injection() -> None:
    cfg = _sample_facility_config()
    k, f, _ = _build_world(cfg, seed=19, horizon=400)
    snap = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-GUARD",
        kernel=k,
        facility=f,
        facility_config=cfg,
    )

    with pytest.raises(WorldScopeMismatchError):
        fork_isolated_world(snap, fork_world_id="WORLD-PRIMARY")
    with pytest.raises(WorldScopeMismatchError):
        fork_isolated_world(snap, fork_world_id="   ")
    with pytest.raises(WorldScopeMismatchError):
        restore_world_snapshot(snap, expected_world_id="WORLD-OTHER")
    with pytest.raises(WorldScopeMismatchError):
        assert_world_scope("WORLD-A", "WORLD-B", action="command")

    fork = fork_isolated_world(snap, fork_world_id="WORLD-CHILD", provider=fifo())
    with pytest.raises(WorldScopeMismatchError):
        inject_scoped_event(
            fork,
            EventSpec(
                time=0, kind="hold.place", payload=make_payload({"lot": "LOT-A"})
            ),
            target_world_id="WORLD-PRIMARY",
        )
    with pytest.raises(WorldScopeMismatchError):
        inject_scoped_event(
            fork,
            EventSpec(
                time=0,
                kind="hold.place",
                payload=make_payload({"lot": "LOT-A", "world_id": "WORLD-PRIMARY"}),
            ),
            target_world_id="WORLD-CHILD",
        )


def test_snapshot_artifact_persistence_tamper_and_oracle_rejection(
    tmp_path: Path,
) -> None:
    cfg = _sample_facility_config()
    k, f, _ = _build_world(cfg, seed=31, horizon=400)
    k.run(400, 5)
    snap = capture_world_snapshot(
        world_id="WORLD-PRIMARY",
        snapshot_id="SNAP-FILE-1",
        kernel=k,
        facility=f,
        facility_config=cfg,
    )
    out_file = write_world_snapshot(snap, tmp_path / "snap.v1.json")
    loaded = read_world_snapshot(out_file)
    assert loaded.content_digest == snap.content_digest

    # Tampered digest or clock fails closed
    tampered = json.loads(out_file.read_text(encoding="utf-8"))
    tampered["clock_now"] = int(tampered["clock_now"]) + 99
    tampered_path = tmp_path / "tampered.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(WorldSnapshotError, match="content_digest mismatch"):
        read_world_snapshot(tampered_path)

    # Oracle/ground-truth field in snapshot or fork event fails closed
    oracle_doc = json.loads(out_file.read_text(encoding="utf-8"))
    oracle_doc["world_state"]["ground_truth_label"] = "DEFECT"
    with pytest.raises(WorldSnapshotError, match="Oracle/evaluator field"):
        WorldSnapshotV1.from_document(oracle_doc)
    with pytest.raises(WorldSnapshotError, match="Oracle/evaluator field"):
        fork_isolated_world(
            snap,
            fork_world_id="WORLD-FORK-ORACLE",
            extra_events=(
                EventSpec(
                    time=k.world.clock.now,
                    kind="hold.place",
                    payload=make_payload({"lot": "LOT-A", "oracle_cause": "WEAR"}),
                ),
            ),
        )
