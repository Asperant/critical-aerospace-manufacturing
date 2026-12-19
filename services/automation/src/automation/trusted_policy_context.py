"""Fail-closed DispatchLot policy context assembled from authoritative producers.

This adapter deliberately accepts only producer-owned facts from server-side ports.
It does not accept eligibility, authority, or schedule claims from ActionBinding or a
command payload. The ports are deployment adapters for Core, Scheduler, Validator,
Simulator, and the approved policy registry; this module joins their facts at every
gate evaluation and returns no context when any binding is absent or contradictory.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from automation.gate import PolicyContext, PolicyContextPort
from automation.model import ActionBinding, ident

_DISPATCH = ("DispatchLot", 1)
_ROUTINE = "ROUTINE_ACTIVE_VALIDATED_SCHEDULE"
_PRIMARY = "PRIMARY"
_VALID = "VALID"
_INDEPENDENT = "INDEPENDENT_VALIDATOR"
_ACTIVE = "ACTIVE"
_QUEUED = "QUEUED"


@dataclass(frozen=True)
class CoreDispatchFacts:
    world_id: str
    environment_id: str
    world_kind: str
    run_id: str
    branch_id: str
    lot_id: str
    lot_revision: str
    lot_status: str
    route_id: str
    route_revision: str
    operation_id: str
    operation_revision: str
    held: bool
    captured_at: datetime
    current_source_revision: str
    active_schedule_status: str
    active_schedule_id: str
    active_schedule_revision: str
    active_schedule_source_revision: str
    active_schedule_policy_revision: str


@dataclass(frozen=True)
class ScheduleDispatchFacts:
    schedule_id: str
    schedule_revision: str
    proposal_id: str
    proposal_revision: str
    plan_id: str
    plan_digest: str
    world_id: str
    run_id: str
    branch_id: str
    source_revision: str
    lot_id: str
    lot_revision: str
    route_id: str
    route_revision: str
    operation_id: str
    operation_revision: str
    resource_id: str
    producer_id: str
    generated_at: datetime
    valid_until: datetime


@dataclass(frozen=True)
class ValidationDispatchFacts:
    status: str
    origin: str
    validator_id: str
    plan_id: str
    plan_digest: str
    world_id: str
    run_id: str
    branch_id: str
    source_revision: str
    schedule_id: str
    schedule_revision: str
    route_revision: str
    operation_revision: str
    checked_at: datetime


@dataclass(frozen=True)
class SimulatorDispatchFacts:
    contract_version: str
    world_id: str
    run_id: str
    branch_id: str
    state_revision: str
    captured_at: datetime
    lot_id: str
    core_lot_revision: str
    simulator_lot_revision: str
    route_id: str
    route_revision: str
    operation_id: str
    operation_revision: str
    resource_id: str
    resource_revision: str
    resource_available: bool
    resource_eligible: bool


@dataclass(frozen=True)
class PolicyDispatchFacts:
    policy_version: str
    policy_revision: str
    action_id: str
    action_version: int
    allowed_world_types: frozenset[str]


class CoreDispatchFactsPort(Protocol):
    def read(self, binding: ActionBinding) -> CoreDispatchFacts | None: ...


class ScheduleDispatchFactsPort(Protocol):
    def read(self, binding: ActionBinding) -> ScheduleDispatchFacts | None: ...


class ValidationDispatchFactsPort(Protocol):
    def read(self, binding: ActionBinding) -> ValidationDispatchFacts | None: ...


class SimulatorDispatchFactsPort(Protocol):
    def read(self, binding: ActionBinding) -> SimulatorDispatchFacts | None: ...


class PolicyDispatchFactsPort(Protocol):
    def read(self, binding: ActionBinding) -> PolicyDispatchFacts | None: ...


@dataclass(frozen=True)
class DispatchFactPorts:
    core: CoreDispatchFactsPort
    scheduler: ScheduleDispatchFactsPort
    validator: ValidationDispatchFactsPort
    simulator: SimulatorDispatchFactsPort
    policy: PolicyDispatchFactsPort


class TrustedDispatchPolicyContext(PolicyContextPort):
    """Join current authority facts for the sole approved DispatchLot variant."""

    def __init__(
        self,
        ports: DispatchFactPorts,
        *,
        clock,
        max_state_age_seconds: int = 30,
        max_validation_age_seconds: int = 300,
    ) -> None:
        if (
            type(max_state_age_seconds) is not int
            or max_state_age_seconds < 0
            or type(max_validation_age_seconds) is not int
            or max_validation_age_seconds < 0
            or not callable(clock)
        ):
            raise ValueError("freshness policy is invalid")
        self._ports = ports
        self._clock = clock
        self._max_state_age = max_state_age_seconds
        self._max_validation_age = max_validation_age_seconds

    def context(self, binding: ActionBinding) -> PolicyContext | None:
        if (
            not isinstance(binding, ActionBinding)
            or (binding.command_type, binding.command_version) != _DISPATCH
            or binding.target_type != "Lot"
        ):
            return None
        try:
            now = self._clock()
            core = self._ports.core.read(binding)
            schedule = self._ports.scheduler.read(binding)
            validation = self._ports.validator.read(binding)
            simulator = self._ports.simulator.read(binding)
            policy = self._ports.policy.read(binding)
        except Exception:
            return None
        if (
            not isinstance(now, datetime)
            or now.tzinfo is None
            or now.utcoffset() is None
        ):
            return None
        now = now.astimezone(UTC)
        if not all(
            isinstance(value, expected)
            for value, expected in (
                (core, CoreDispatchFacts),
                (schedule, ScheduleDispatchFacts),
                (validation, ValidationDispatchFacts),
                (simulator, SimulatorDispatchFacts),
                (policy, PolicyDispatchFacts),
            )
        ):
            return None
        assert core is not None and schedule is not None
        assert validation is not None and simulator is not None and policy is not None
        if not self._identities_valid(
            binding, core, schedule, validation, simulator, policy
        ):
            return None
        if core.world_kind != _PRIMARY:
            return None
        if core.lot_status != _QUEUED or core.held:
            return None
        if not self._fresh(core.captured_at, None, now, self._max_state_age):
            return None
        if validation.status != _VALID or validation.origin != _INDEPENDENT:
            return None
        if (
            type(simulator.resource_available) is not bool
            or type(simulator.resource_eligible) is not bool
        ):
            return None
        if not simulator.resource_available or not simulator.resource_eligible:
            return None
        if not self._fresh(schedule.generated_at, schedule.valid_until, now):
            return None
        if not self._fresh(simulator.captured_at, None, now, self._max_state_age):
            return None
        if not self._fresh(
            validation.checked_at,
            None,
            now,
            self._max_validation_age,
        ):
            return None
        if core.current_source_revision != core.active_schedule_source_revision:
            return None
        # All flags mean a specific producer predicate was checked above. No flag is
        # set from a caller field or a missing fact.
        return PolicyContext(
            policy_version=policy.policy_version,
            world_type=_PRIMARY,
            variant=_ROUTINE,
            scope_bounded=True,
            validation_deterministic=True,
            state_fresh=True,
            preconditions_explicit=True,
            impact_acceptable=True,
            policy_preapproved=True,
            auditable=True,
            trigger_fact_verified=False,
        )

    def _identities_valid(
        self,
        binding: ActionBinding,
        core: CoreDispatchFacts,
        schedule: ScheduleDispatchFacts,
        validation: ValidationDispatchFacts,
        simulator: SimulatorDispatchFacts,
        policy: PolicyDispatchFacts,
    ) -> bool:
        strings = (
            core.world_id,
            core.environment_id,
            core.world_kind,
            core.run_id,
            core.branch_id,
            core.lot_id,
            core.lot_revision,
            core.lot_status,
            core.route_id,
            core.route_revision,
            core.operation_id,
            core.operation_revision,
            core.active_schedule_status,
            core.current_source_revision,
            core.active_schedule_id,
            core.active_schedule_revision,
            core.active_schedule_source_revision,
            core.active_schedule_policy_revision,
            schedule.schedule_id,
            schedule.schedule_revision,
            schedule.proposal_id,
            schedule.proposal_revision,
            schedule.plan_id,
            schedule.plan_digest,
            schedule.world_id,
            schedule.run_id,
            schedule.branch_id,
            schedule.source_revision,
            schedule.lot_id,
            schedule.lot_revision,
            schedule.route_id,
            schedule.route_revision,
            schedule.operation_id,
            schedule.operation_revision,
            schedule.resource_id,
            schedule.producer_id,
            validation.validator_id,
            validation.plan_id,
            validation.plan_digest,
            validation.world_id,
            validation.run_id,
            validation.branch_id,
            validation.source_revision,
            validation.schedule_id,
            validation.schedule_revision,
            validation.route_revision,
            validation.operation_revision,
            simulator.contract_version,
            simulator.world_id,
            simulator.run_id,
            simulator.branch_id,
            simulator.state_revision,
            simulator.lot_id,
            simulator.core_lot_revision,
            simulator.simulator_lot_revision,
            simulator.route_id,
            simulator.route_revision,
            simulator.operation_id,
            simulator.operation_revision,
            simulator.resource_id,
            simulator.resource_revision,
            policy.policy_version,
            policy.policy_revision,
            policy.action_id,
        )
        if not all(ident(value) for value in strings):
            return False
        if (
            (binding.world_id, binding.environment_id, binding.target_id)
            != (core.world_id, core.environment_id, core.lot_id)
            or (binding.plan_id, binding.plan_digest)
            != (schedule.plan_id, schedule.plan_digest)
            or (binding.proposal_id, binding.proposal_revision)
            != (schedule.proposal_id, schedule.proposal_revision)
            or (core.world_id, core.run_id, core.branch_id)
            != (schedule.world_id, schedule.run_id, schedule.branch_id)
            or (schedule.world_id, schedule.run_id, schedule.branch_id)
            != (simulator.world_id, simulator.run_id, simulator.branch_id)
            or (schedule.world_id, schedule.run_id, schedule.branch_id)
            != (validation.world_id, validation.run_id, validation.branch_id)
            or (schedule.schedule_id, schedule.schedule_revision)
            != (validation.schedule_id, validation.schedule_revision)
            or core.active_schedule_status != _ACTIVE
            or (core.active_schedule_id, core.active_schedule_revision)
            != (schedule.schedule_id, schedule.schedule_revision)
            or (schedule.plan_id, schedule.plan_digest)
            != (validation.plan_id, validation.plan_digest)
            or schedule.source_revision != validation.source_revision
            or schedule.source_revision != core.current_source_revision
            or core.current_source_revision != core.active_schedule_source_revision
            or core.active_schedule_policy_revision != policy.policy_revision
            or schedule.lot_id != core.lot_id
            or schedule.lot_revision != core.lot_revision
            or schedule.route_id != core.route_id
            or schedule.route_revision != core.route_revision
            or schedule.operation_id != core.operation_id
            or schedule.operation_revision != core.operation_revision
            or validation.route_revision != core.route_revision
            or validation.operation_revision != core.operation_revision
            or simulator.lot_id != core.lot_id
            or simulator.core_lot_revision != core.lot_revision
            or simulator.route_id != core.route_id
            or simulator.route_revision != core.route_revision
            or simulator.operation_id != core.operation_id
            or simulator.operation_revision != core.operation_revision
            or simulator.resource_id != schedule.resource_id
            or simulator.contract_version != "simulator.physical-facility-state.v1"
            or policy.action_id != "DispatchLot"
            or policy.action_version != 1
            or policy.allowed_world_types != frozenset({_PRIMARY})
            or policy.policy_revision != policy.policy_version
            or binding.plan_producer_id != schedule.producer_id
        ):
            return False
        if any(
            type(value) is not int or value < 1 for value in (policy.action_version,)
        ):
            return False
        # Revisions are deliberately opaque and independent. Correspondence is an
        # explicit Simulator-produced Core reference, never string equality.
        return core.lot_revision == simulator.core_lot_revision

    def _fresh(
        self,
        observed: object,
        valid_until: datetime | None,
        now: datetime,
        max_age: int | None = None,
    ) -> bool:
        if (
            not isinstance(observed, datetime)
            or observed.tzinfo is None
            or observed.utcoffset() is None
        ):
            return False
        observed = observed.astimezone(UTC)
        age = (now - observed).total_seconds()
        if age < 0:
            return False
        if max_age is not None and age > max_age:
            return False
        if valid_until is not None:
            return (
                valid_until.tzinfo is not None
                and valid_until.utcoffset() is not None
                and now < valid_until.astimezone(UTC)
                and observed <= now
            )
        return True
