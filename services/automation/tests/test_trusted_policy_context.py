from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from automation import ActionGate
from automation.trusted_policy_context import (
    CoreDispatchFacts,
    DispatchFactPorts,
    PolicyDispatchFacts,
    ScheduleDispatchFacts,
    SimulatorDispatchFacts,
    TrustedDispatchPolicyContext,
    ValidationDispatchFacts,
)
from cap_authority_policy import AuthorityPolicy, Decision
from doubles import binding_for, build

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


class Reader:
    def __init__(self, fact):
        self.fact = fact

    def read(self, binding):
        return self.fact


def facts():
    command = build("dispatch").command
    binding = binding_for(command)
    core = CoreDispatchFacts(
        world_id=binding.world_id,
        environment_id=binding.environment_id,
        world_kind="PRIMARY",
        run_id="run-1",
        branch_id="branch-1",
        lot_id=binding.target_id,
        lot_revision="lot-r3",
        lifecycle_state="RELEASED",
        execution_state="QUEUED",
        route_id="route-7",
        route_revision="route-r8",
        held=False,
        captured_at=NOW - timedelta(seconds=1),
        active_schedule_status="ACTIVE",
        active_schedule_id="schedule-1",
        active_schedule_proposal_id=binding.proposal_id,
        active_schedule_revision="schedule-r4",
        active_schedule_source_revision="source-r11",
        active_schedule_policy_revision="1.2.0",
    )
    schedule = ScheduleDispatchFacts(
        schedule_id="schedule-1",
        schedule_revision="schedule-r4",
        proposal_id=binding.proposal_id,
        proposal_revision=binding.proposal_revision,
        plan_id=binding.plan_id,
        plan_digest=binding.plan_digest,
        world_id=binding.world_id,
        run_id="run-1",
        branch_id="branch-1",
        source_revision="source-r11",
        lot_id=binding.target_id,
        lot_revision="lot-r3",
        route_id="route-7",
        route_revision="route-r8",
        operation_id="op-3",
        operation_revision="op-r2",
        resource_id="CNC-001",
        producer_id=binding.plan_producer_id,
        generated_at=NOW - timedelta(seconds=20),
        valid_until=NOW + timedelta(minutes=5),
    )
    validation = ValidationDispatchFacts(
        status="VALID",
        origin="INDEPENDENT_VALIDATOR",
        validator_id="validator-1",
        plan_id=binding.plan_id,
        plan_digest=binding.plan_digest,
        world_id=binding.world_id,
        run_id="run-1",
        branch_id="branch-1",
        source_revision="source-r11",
        schedule_id="schedule-1",
        schedule_revision="schedule-r4",
        route_revision="route-r8",
        operation_revision="op-r2",
        checked_at=NOW - timedelta(seconds=15),
    )
    simulator = SimulatorDispatchFacts(
        contract_version="simulator.physical-facility-state.v1",
        world_id=binding.world_id,
        run_id="run-1",
        branch_id="branch-1",
        state_revision="sim-state-r14",
        captured_at=NOW - timedelta(seconds=2),
        lot_id=binding.target_id,
        core_lot_revision="lot-r3",
        simulator_lot_revision="physical-lot-r9",
        route_id="route-7",
        route_revision="route-r8",
        operation_id="op-3",
        operation_revision="op-r2",
        resource_id="CNC-001",
        resource_revision="physical-resource-r6",
        resource_available=True,
        resource_eligible=True,
    )
    policy = PolicyDispatchFacts(
        policy_version="1.2.0",
        policy_revision="1.2.0",
        action_id="DispatchLot",
        action_version=1,
        allowed_world_types=frozenset({"PRIMARY"}),
    )
    return binding, core, schedule, validation, simulator, policy


def provider(core, schedule, validation, simulator, policy):
    return TrustedDispatchPolicyContext(
        DispatchFactPorts(
            Reader(core),
            Reader(schedule),
            Reader(validation),
            Reader(simulator),
            Reader(policy),
        ),
        clock=lambda: NOW,
    )


def test_dispatch_policy_context_uses_all_exact_trusted_producer_facts():
    binding, core, schedule, validation, simulator, policy = facts()
    context = provider(core, schedule, validation, simulator, policy).context(binding)

    assert context is not None
    assert context.variant == "ROUTINE_ACTIVE_VALIDATED_SCHEDULE"
    result = ActionGate(AuthorityPolicy.load_default()).decide(binding, context)
    assert result.decision == Decision.AUTO_ALLOWED.value
    assert result.authority_level == "L2"


def test_dispatch_context_fails_closed_for_missing_or_stale_authoritative_facts():
    binding, core, schedule, validation, simulator, policy = facts()
    cases = (
        (
            replace(core, active_schedule_status="INVALIDATED"),
            schedule,
            validation,
            simulator,
            policy,
        ),
        (
            replace(core, active_schedule_proposal_id="other-proposal"),
            schedule,
            validation,
            simulator,
            policy,
        ),
        (core, replace(schedule, valid_until=NOW), validation, simulator, policy),
        (
            core,
            schedule,
            replace(validation, origin="PRODUCER_SELF_REPORT"),
            simulator,
            policy,
        ),
        (
            core,
            schedule,
            validation,
            replace(simulator, captured_at=NOW - timedelta(seconds=31)),
            policy,
        ),
        (
            core,
            schedule,
            validation,
            replace(simulator, resource_eligible=False),
            policy,
        ),
        (
            replace(core, lifecycle_state="SCRAPPED"),
            schedule,
            validation,
            simulator,
            policy,
        ),
        (
            replace(core, execution_state="DISPATCHED"),
            schedule,
            validation,
            simulator,
            policy,
        ),
        (
            core,
            schedule,
            validation,
            replace(simulator, simulator_lot_revision=""),
            policy,
        ),
        (
            core,
            schedule,
            validation,
            simulator,
            replace(policy, allowed_world_types=frozenset({"PRIMARY", "TEST"})),
        ),
    )

    for values in cases:
        assert provider(*values).context(binding) is None


def test_dispatch_operation_binding_is_verified_only_across_scheduler_validator_simulator():
    binding, core, schedule, validation, simulator, policy = facts()
    assert (
        provider(
            core,
            replace(schedule, operation_id="op-other"),
            validation,
            simulator,
            policy,
        ).context(binding)
        is None
    )
    assert (
        provider(
            core,
            schedule,
            replace(validation, operation_revision="op-r-other"),
            simulator,
            policy,
        ).context(binding)
        is None
    )
    assert (
        provider(
            core,
            schedule,
            validation,
            replace(simulator, operation_id="op-other"),
            policy,
        ).context(binding)
        is None
    )


def test_dispatch_context_rejects_non_dispatch_and_mismatched_world_binding():
    binding, core, schedule, validation, simulator, policy = facts()
    contexts = provider(core, schedule, validation, simulator, policy)

    assert contexts.context(replace(binding, command_type="PlaceLotOnHold")) is None
    assert contexts.context(replace(binding, world_id="other-world")) is None


def test_core_and_simulator_revisions_are_independent_opaque_values():
    binding, core, schedule, validation, simulator, policy = facts()
    same_value = replace(simulator, simulator_lot_revision=core.lot_revision)

    assert (
        provider(core, schedule, validation, same_value, policy).context(binding)
        is not None
    )
