"""WP-SCH-006 counterfactual schedule evaluation on forked worlds (AV-SCEN-09)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from manufacturing_scheduler.counterfactual import (
    CounterfactualEvaluationError,
    apply_counterfactuals_to_plan,
    evaluate_candidate_counterfactuals,
)
from manufacturing_scheduler.plans import (
    AffectedEquipment,
    AffectedMaterial,
    Assignment,
    Assumption,
    Candidate,
    Comparison,
    Computed,
    CounterfactualStatus,
    Direction,
    Generation,
    GenerationKind,
    Horizon,
    ObjectiveProfile,
    ObjectiveTerm,
    PredictedObjective,
    Rationale,
    RecoveryPlan,
    SourceSnapshot,
)
from manufacturing_simulator import (
    Kernel,
    ScenarioEngine,
    capture_world_snapshot,
    fifo,
)
from manufacturing_simulator.operations import (
    EquipmentSpec,
    FacilityConfig,
    LotSpec,
    OperationalFacility,
    RouteSpec,
    VisitSpec,
    scenario_config,
)


def _facility_cfg() -> FacilityConfig:
    return FacilityConfig(
        world_id="WORLD-MAIN",
        equipment=(
            EquipmentSpec(
                equipment_id="EQ-FAST", operation_classes=("MILL",), mtbf=500, mttr=10
            ),
            EquipmentSpec(
                equipment_id="EQ-SLOW", operation_classes=("MILL",), mtbf=500, mttr=10
            ),
        ),
        routes=(
            RouteSpec(
                route_id="ROUTE-A",
                revision="route-r1",
                visits=(
                    VisitSpec(
                        visit_id="V1",
                        operation_class="MILL",
                        eligible_equipment=("EQ-FAST", "EQ-SLOW"),
                        mean_duration=20,
                    ),
                ),
            ),
        ),
        lots=(
            LotSpec(
                lot_id="LOT-URGENT",
                order_id="ORD-1",
                route_id="ROUTE-A",
                release_at=0,
                priority=1,
                due_at=25,
            ),
            LotSpec(
                lot_id="LOT-LATER",
                order_id="ORD-1",
                route_id="ROUTE-A",
                release_at=0,
                priority=10,
                due_at=100,
            ),
        ),
    )


def _candidate(candidate_id: str, first_lot: str, second_lot: str) -> Candidate:
    t0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    horizon = Horizon(start_at=t0, end_at=t0 + timedelta(minutes=10))
    return Candidate(
        candidate_id=candidate_id,
        algorithm_id="cp-sat-cf-test",
        algorithm_version="1.0.0",
        horizon=horizon,
        assignments=(
            Assignment(
                assignment_id=f"ASG-{candidate_id}-1",
                lot_id=first_lot,
                lot_revision=f"{first_lot}-r1",
                route_id="ROUTE-A",
                visit_id="V1",
                equipment_id="EQ-FAST",
                equipment_revision="eq-r1",
                start_at=t0,
                end_at=t0 + timedelta(seconds=20),
            ),
            Assignment(
                assignment_id=f"ASG-{candidate_id}-2",
                lot_id=second_lot,
                lot_revision=f"{second_lot}-r1",
                route_id="ROUTE-A",
                visit_id="V1",
                equipment_id="EQ-FAST",
                equipment_revision="eq-r1",
                start_at=t0 + timedelta(seconds=21),
                end_at=t0 + timedelta(seconds=41),
            ),
        ),
        predicted_objectives=(
            PredictedObjective(
                metric="TOTAL_TARDINESS",
                unit="ticks",
                status=Computed.NOT_COMPUTED,
                value=None,
            ),
        ),
    )


def test_paired_counterfactual_evaluation_preserves_crn_and_primary_world() -> None:
    cfg = _facility_cfg()
    facility = OperationalFacility(cfg, provider=fifo())
    sc = scenario_config(cfg, seed=2026, horizon=500, scenario_id="cf-eval")
    handlers = facility.handlers()
    kernel = Kernel(ScenarioEngine(handlers).initialize(sc), handlers)
    # Run past releases so both LOT-URGENT and LOT-LATER are queued cleanly
    kernel.run(500, 3)

    snapshot = capture_world_snapshot(
        world_id="WORLD-MAIN",
        snapshot_id="SNAP-CF-1",
        kernel=kernel,
        facility=facility,
        facility_config=cfg,
    )
    snap_digest_before = snapshot.content_digest
    primary_now_before = kernel.world.clock.now
    primary_lots_before = facility.lot_reports()

    cand_urgent_first = _candidate("CAND-URGENT-FIRST", "LOT-URGENT", "LOT-LATER")
    cand_later_first = _candidate("CAND-LATER-FIRST", "LOT-LATER", "LOT-URGENT")

    batch = evaluate_candidate_counterfactuals(
        snapshot,
        (cand_later_first, cand_urgent_first),
        evaluation_horizon=500,
        common_random_numbers=True,
    )

    assert len(batch.outcomes) == 2
    assert batch.parent_world_id == "WORLD-MAIN"
    assert batch.snapshot_digest == snap_digest_before
    # Primary snapshot & kernel remain completely unmutated
    assert snapshot.content_digest == snap_digest_before
    assert kernel.world.clock.now == primary_now_before
    assert facility.lot_reports() == primary_lots_before

    # Distinct counterfactual world IDs and populated Counterfactual refs
    by_id = {c.candidate_id: c for c in batch.evaluated_candidates}
    for cid, cand in by_id.items():
        assert cand.counterfactual.status is CounterfactualStatus.AVAILABLE
        assert cand.counterfactual.counterfactual_world_id == f"FORK-SNAP-CF-1-{cid}"
        assert cand.counterfactual.result_ref is not None
        assert cand.counterfactual.result_ref.startswith(
            "urn:cap:scheduler:counterfactual:"
        )

    # Repeat paired run with same inputs produces bit-identical outcomes
    replay_batch = evaluate_candidate_counterfactuals(
        snapshot,
        (cand_later_first, cand_urgent_first),
        evaluation_horizon=500,
        common_random_numbers=True,
    )
    assert replay_batch.outcomes == batch.outcomes

    # Binding back onto RecoveryPlan updates counterfactual fields & recomputes valid digest
    t0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    plan = RecoveryPlan(
        recovery_plan_id="PLAN-CF-001",
        incident_id="INC-001",
        world_id="WORLD-MAIN",
        source_snapshot=SourceSnapshot(
            snapshot_revision="twin-r1",
            generated_at=t0,
        ),
        base_schedule_version="sched-v1",
        generated_at=t0,
        valid_until=t0 + timedelta(minutes=30),
        generation=Generation(
            kind=GenerationKind.GENERATOR_OUTPUT,
            generator_id="scheduler",
            generator_version="1.0.0",
        ),
        affected_material=(
            AffectedMaterial(
                lot_id="LOT-URGENT",
                lot_revision="LOT-URGENT-r1",
                route_id="ROUTE-A",
                visit_id="V1",
                position=0,
            ),
        ),
        affected_equipment=(
            AffectedEquipment(equipment_id="EQ-FAST", equipment_revision="eq-r1"),
        ),
        assumptions=(Assumption(assumption_id="A1", statement="CRN paired fork"),),
        objective_profile=ObjectiveProfile(
            profile_id="PROF-1",
            profile_version="1",
            method="LEXICOGRAPHIC",
            terms=(
                ObjectiveTerm(
                    metric="TOTAL_TARDINESS",
                    unit="ticks",
                    direction=Direction.MINIMIZE,
                    weight=1.0,
                ),
            ),
        ),
        candidate_schedules=(cand_later_first, cand_urgent_first),
        recommended_candidate_id="CAND-URGENT-FIRST",
        comparison=Comparison(status=Computed.COMPUTED, ranking=batch.ranking),
        rationale=Rationale(),
    )
    updated_plan = apply_counterfactuals_to_plan(plan, batch)
    assert all(
        c.counterfactual.status is CounterfactualStatus.AVAILABLE
        for c in updated_plan.candidate_schedules
    )
    assert updated_plan.content_digest.startswith("sha256:")


def test_counterfactual_evaluator_rejects_duplicate_candidate_or_bad_horizon() -> None:
    cfg = _facility_cfg()
    facility = OperationalFacility(cfg, provider=fifo())
    sc = scenario_config(cfg, seed=7, horizon=200, scenario_id="cf-err")
    handlers = facility.handlers()
    kernel = Kernel(ScenarioEngine(handlers).initialize(sc), handlers)
    kernel.run(200, 3)
    snap = capture_world_snapshot(
        world_id="WORLD-MAIN",
        snapshot_id="SNAP-ERR",
        kernel=kernel,
        facility=facility,
        facility_config=cfg,
    )
    c1 = _candidate("C-DUP", "LOT-URGENT", "LOT-LATER")
    with pytest.raises(CounterfactualEvaluationError, match="duplicate candidate_id"):
        evaluate_candidate_counterfactuals(snap, (c1, c1), evaluation_horizon=200)
    with pytest.raises(CounterfactualEvaluationError, match="evaluation_horizon"):
        evaluate_candidate_counterfactuals(snap, (c1,), evaluation_horizon=-1)
