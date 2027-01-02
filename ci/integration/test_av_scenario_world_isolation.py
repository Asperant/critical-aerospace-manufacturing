"""WP-TEST-005: AV-SCEN-09/10 world isolation scenario drivers.

Real PostgreSQL 18 behind the real HITL approval store/verifier and the real Core
command path; the counterfactual fork is the real Simulator library, in process.

* AV-SCEN-09: world A is forked to B and B takes another decision. A must finish
  exactly like a never-forked control, and an approval issued in B must not
  control A.
* AV-SCEN-10: a valid approval from world A used against world B is rejected
  before any effect.

Not covered, and reported as NOT_JUDGED: UI counterfactual labelling, and a
deployed fork-to-consumer edge (forking has no service transport). Core's world
check uses the ``expected_world_id`` its caller supplies; no deployed command
edge is exercised here.
"""

# pyright: reportMissingImports=false, reportMissingTypeStubs=false, reportUnknownArgumentType=false, reportUnknownMemberType=false, reportUnknownParameterType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false, reportUntypedFunctionDecorator=false

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import psycopg
import pytest
from cap_approval_audit import (
    ActorContext,
    ActorType,
    ApprovalDecision,
    ApprovalRecord,
    ApprovalVerificationError,
    ApprovalVerificationRequest,
    PostgresApprovalRecordStore,
    PostgresApprovalVerifier,
    RevisionBindingSnapshot,
    SubjectReference,
    migrate_approval_database,
)
from cap_approval_audit.store import AsyncPostgresConnection
from manufacturing_core.commands import OutcomeStatus, PlaceLotOnHold
from manufacturing_core.database import connect_runtime
from manufacturing_core.transitions import CoreTransitionService
from manufacturing_simulator import (
    EventSpec,
    InMemoryWorldContextRegistry,
    Kernel,
    ListPublisher,
    ScenarioEngine,
    SimulatorWorldKind,
    capture_world_snapshot,
    edd,
    fifo,
    fork_isolated_world,
    make_payload,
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

from ci.integration.test_av_scenarios import write_report
from ci.integration.test_core_outbox_twin import OutboxTwinDatabase

pytest_plugins = ("ci.integration.test_core_outbox_twin",)
pytestmark = pytest.mark.integration

SLICE = "Simulator fork (in process) + HITL approval verifier + Core command path"
NOT_JUDGED = "NOT_JUDGED"


@pytest.fixture(scope="module")
def approval_dsn(outbox_twin_dsn: OutboxTwinDatabase) -> str:
    migrate_approval_database(outbox_twin_dsn.admin_dsn)
    return outbox_twin_dsn.admin_dsn


def _binding(world_id: str) -> dict[str, object]:
    suffix = uuid.uuid4().hex[:8]
    return {
        "action_type": "ExecuteApprovedReworkDirective.v1",
        "directive_id": f"directive-{suffix}",
        "directive_revision": "directive-r1",
        "action_proposal_id": f"proposal-{suffix}",
        "proposal_revision": "proposal-r1",
        "recovery_plan_id": f"plan-{suffix}",
        "recovery_plan_content_digest": "sha256:" + "b" * 64,
        "schedule_candidate_id": f"candidate-{suffix}",
        "target": "lot-1",
        "target_scope": {"target_id": "lot-1", "lot_id": "lot-1"},
        "target_revision": "lot-r1",
        "base_revision": "core-r1",
        "expected_revision": "core-r1",
        "decision_context_version": "context-r1",
        "world_id": world_id,
        "run_id": "av-run-1",
        "branch_id": "PRIMARY",
        "authority": {
            "risk_class": "R2",
            "policy_id": "authority-policy",
            "policy_version": "policy-4",
            "action_id": "ExecuteApprovedReworkDirective",
            "action_version": 1,
            "variant": "REWORK_EXECUTION",
            "authority_level": "L3",
            "decision": "HUMAN_REQUIRED",
            "reason_code": "HITL_REQUIRED",
            "hard_human_required": True,
            "dual_approval_required": False,
            "required_approver_roles": ["Quality"],
            "required_approval_count": 1,
        },
        "policy_version": "policy-4",
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "idempotency_key": f"rework-{suffix}",
        "route_visit_id": "visit-1",
        "operation_id": "operation-1",
        "requested_by": "keycloak:requester",
    }


def _approval(binding: dict[str, object]) -> ApprovalRecord:
    decided = datetime.now(UTC) - timedelta(minutes=1)
    world_id = cast(str, binding["world_id"])
    return ApprovalRecord(
        approval_record_id=str(uuid.uuid4()),
        approval_request_id=str(uuid.uuid4()),
        action_class=cast(str, binding["action_type"]),
        subject=SubjectReference("Lot", cast(str, binding["target"])),
        proposal_ref=cast(str, binding["action_proposal_id"]),
        plan_ref=cast(str, binding["recovery_plan_id"]),
        plan_sha256="b" * 64,
        decision=ApprovalDecision.APPROVED,
        decision_reason="AV scenario approval",
        actor=ActorContext("keycloak:approver", ActorType.HUMAN, "Quality", "L3"),
        policy_ref="authority-policy",
        policy_version="policy-4",
        policy_result="HUMAN_REQUIRED",
        revision_binding=RevisionBindingSnapshot.capture(binding),
        world_id=world_id,
        environment_id=world_id,
        proposed_at=decided - timedelta(minutes=1),
        decided_at=decided,
    )


async def _use_across_worlds(
    dsn: str, source_world: str, other_world: str
) -> dict[str, bool]:
    """Approve in ``source_world``, try it in ``other_world``, then in its own."""
    binding = _binding(source_world)
    record = _approval(binding)
    foreign = ApprovalVerificationRequest(
        record.approval_request_id,
        {**binding, "world_id": other_world},
        "automation",
    )
    own = ApprovalVerificationRequest(record.approval_request_id, binding, "automation")

    async with await psycopg.AsyncConnection.connect(
        dsn, autocommit=True
    ) as connection:
        database = cast(AsyncPostgresConnection, connection)
        await PostgresApprovalRecordStore(database).append(record)
        verifier = PostgresApprovalVerifier(database)

        async def consumptions() -> int:
            cursor = await connection.execute(
                "SELECT count(*) FROM audit.approval_consumptions "
                "WHERE approval_request_id = %s",
                (record.approval_request_id,),
            )
            row = await cursor.fetchone()
            assert row is not None
            return int(row[0])

        try:
            await verifier.consume(foreign)
        except ApprovalVerificationError:
            rejected = True
        else:
            rejected = False
        untouched = await consumptions() == 0
        # Positive control: only the world differed, so the exact binding passes.
        receipt = await verifier.consume(own)
        return {
            "foreign_world_rejected": rejected,
            "no_consumption_before_own_world": untouched,
            "own_world_still_consumable": (
                receipt.approval_request_id == record.approval_request_id
                and await consumptions() == 1
            ),
        }


# ------------------------------------------------------------ AV-SCEN-09 ---


def _facility_config(world_id: str) -> FacilityConfig:
    return FacilityConfig(
        world_id=world_id,
        equipment=(EquipmentSpec("EQ-1", ("MILL",), mtbf=200, mttr=15),),
        routes=(
            RouteSpec("ROUTE-1", "route-r1", (VisitSpec("V1", "MILL", ("EQ-1",), 25),)),
        ),
        lots=(
            LotSpec("LOT-A", "ORD-1", "ROUTE-1", release_at=0, due_at=200),
            LotSpec("LOT-B", "ORD-1", "ROUTE-1", release_at=1, due_at=150),
            LotSpec("LOT-C", "ORD-1", "ROUTE-1", release_at=2, due_at=60),
        ),
    )


def _world(config: FacilityConfig) -> tuple[Kernel, OperationalFacility]:
    facility = OperationalFacility(config, provider=fifo(), publisher=ListPublisher())
    scenario = scenario_config(config, seed=9, horizon=600, scenario_id="av-scen-09")
    handlers = facility.handlers()
    world = ScenarioEngine(handlers).initialize(scenario)
    return Kernel(world, handlers), facility


def test_av_scen_09_counterfactual_fork_isolation(approval_dsn: str) -> None:
    world_a, world_b = "AV09-WORLD-A", "AV09-WORLD-B"
    config = _facility_config(world_a)
    control_kernel, control = _world(config)
    control_kernel.run(600, 4)
    control_kernel.run(600, 500)
    kernel, facility = _world(config)
    kernel.run(600, 4)

    registry = InMemoryWorldContextRegistry()
    snapshot = capture_world_snapshot(
        world_id=world_a,
        snapshot_id="AV09-SNAPSHOT",
        kernel=kernel,
        facility=facility,
        facility_config=config,
        world_context_registry=registry,
        simulation_run_id="av-run-1",
        branch_id="PRIMARY",
    )
    digest = snapshot.content_digest
    publisher = ListPublisher()
    fork = fork_isolated_world(
        snapshot,
        fork_world_id=world_b,
        provider=edd(),
        publisher=publisher,
        extra_events=(
            EventSpec(
                time=kernel.world.clock.now + 1,
                kind="equipment.fail",
                payload=make_payload(
                    {"equipment": "EQ-1", "gen": -1, "world_id": world_b}
                ),
                event_id="av09-fork-failure",
            ),
        ),
        world_context_registry=registry,
        simulation_run_id="av-run-1",
        branch_id="AV09-FORK",
    )
    fork.kernel.run(600, 500)
    kernel.run(600, 500)

    fork_record = registry.resolve(
        world_id=world_b, simulation_run_id="av-run-1", branch_id="AV09-FORK"
    )
    approval = asyncio.run(_use_across_worlds(approval_dsn, world_b, world_a))
    checks = {
        "a_snapshot_unchanged": snapshot.content_digest == digest
        and snapshot.world_id == world_a,
        "a_matches_never_forked_control": kernel.records() == control_kernel.records()
        and facility.lot_reports() == control.lot_reports()
        and facility.equipment_reports() == control.equipment_reports(),
        "b_diverged": fork.kernel.records() != kernel.records(),
        "b_classified_counterfactual": fork_record.world_kind
        is SimulatorWorldKind.WHAT_IF
        and fork_record.parent_world_id == world_a,
        "b_events_use_b_world_id": bool(publisher.events)
        and {event.world_id for event in publisher.events} == {world_b},
        "b_approval_cannot_control_a": approval["foreign_world_rejected"]
        and approval["no_consumption_before_own_world"],
        "b_approval_positive_control": approval["own_world_still_consumable"],
    }
    write_report(
        "AV-SCEN-09",
        ["AV-SCEN-09", "TEST-SIM-ISOLATION"],
        "alternative dispatch rule and equipment failure applied in fork B",
        {"seed": 9, "horizon": 600, "fork_after_events": 4},
        {"b_events": len(publisher.events)},
        checks,
        {
            "ui_counterfactual_label": {"status": NOT_JUDGED},
            "deployed_fork_consumer_edge": {"status": NOT_JUDGED},
        },
        slice_name=SLICE,
    )
    assert all(checks.values()), checks


# ------------------------------------------------------------ AV-SCEN-10 ---


def _hold_command_across_worlds(dsn: str) -> dict[str, bool]:
    """Submit a world-B hold command into a Core scope bound to world A."""
    lot_id, revision = "LOT-AV10", "CORE-AV10-r1"
    with connect_runtime(dsn) as connection, connection.transaction():
        connection.execute(
            "INSERT INTO core.manufacturing_route(id, revision) VALUES (%s, %s)",
            ("ROUTE-AV10", "route-r1"),
        )
        connection.execute(
            "INSERT INTO core.production_order(id, revision, route_id) "
            "VALUES (%s, %s, %s)",
            ("ORDER-AV10", "order-r1", "ROUTE-AV10"),
        )
        connection.execute(
            "INSERT INTO core.lot(id, revision, order_id) VALUES (%s, %s, %s)",
            (lot_id, revision, "ORDER-AV10"),
        )
        connection.execute(
            "INSERT INTO core.lot_state(id, revision) VALUES (%s, %s)",
            (lot_id, revision),
        )

    def command(world_id: str) -> PlaceLotOnHold:
        return PlaceLotOnHold.model_validate(
            {
                "idempotency_key": f"av10-hold-{world_id}",
                "world_id": world_id,
                "correlation_id": f"CORR-AV10-{world_id}",
                "target": {"entity_type": "Lot", "entity_id": lot_id},
                "expected": {"expected_revision": revision},
                "hold_reason": "inspection anomaly",
                "material_hold_id": f"HOLD-{world_id}",
            }
        )

    def submit(item: PlaceLotOnHold) -> Any:
        with connect_runtime(dsn) as connection, connection.transaction():
            return CoreTransitionService(connection).place_lot_on_hold(
                {"core.lot.place_hold"}, item, expected_world_id="AV10-WORLD-A"
            )

    def effects(item: PlaceLotOnHold) -> tuple[int, int]:
        with connect_runtime(dsn) as connection, connection.transaction():
            holds = connection.execute(
                "SELECT count(*) AS n FROM core.material_hold WHERE id = %s",
                (item.material_hold_id,),
            ).fetchone()
            events = connection.execute(
                "SELECT count(*) AS n FROM core.outbox "
                "WHERE event ->> 'causation_id' = %s",
                (str(item.command_id),),
            ).fetchone()
        return int(holds["n"]), int(events["n"])

    foreign, own = command("AV10-WORLD-B"), command("AV10-WORLD-A")
    rejected = submit(foreign)
    no_effect = effects(foreign) == (0, 0)
    accepted = submit(own)
    return {
        "core_rejects_foreign_world_command": rejected.status is OutcomeStatus.REJECTED
        and rejected.error_code == "WORLD_MISMATCH",
        "core_no_hold_or_outbox_effect": no_effect,
        "core_own_world_positive_control": accepted.status is OutcomeStatus.ACCEPTED
        and effects(own) == (1, 1),
    }


def test_av_scen_10_cross_world_rejection(
    approval_dsn: str, outbox_twin_dsn: OutboxTwinDatabase
) -> None:
    approval = asyncio.run(
        _use_across_worlds(approval_dsn, "AV10-WORLD-A", "AV10-WORLD-B")
    )
    checks = {
        **approval,
        **_hold_command_across_worlds(outbox_twin_dsn.core_runtime_dsn),
    }
    write_report(
        "AV-SCEN-10",
        ["AV-SCEN-10", "TEST-SIM-ISOLATION"],
        "world A approval and a world B command presented across worlds",
        {},
        {},
        checks,
        {"deployed_command_edge": {"status": NOT_JUDGED}},
        slice_name=SLICE,
    )
    assert all(checks.values()), checks
