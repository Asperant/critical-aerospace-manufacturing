"""Rolling-horizon and event-triggered rescheduling (WP-SCH-004, FR-SCH-002/003).

``replan`` compares the baseline plan with the current, caller-stated problem and
answers NO_ACTION, LOCAL_REPAIR or FULL_RESCHEDULE (docs/02 Dynamic Rescheduling),
or HEURISTIC_FALLBACK when CP-SAT gives no solution; that value is in-process only.
The current state decides what is still feasible; events say why to look and can
only add reasons, so a missed or repeated event never keeps an infeasible plan.
Moving a commitment always costs something (SCH-INV-12); hard constraints are
never traded for that cost or for tardiness.

The result is a candidate. This module activates nothing, mutates nothing, is not
the independent validator and grants no execution eligibility.

Stability against a baseline (WP-SCH-007, FR-SCH-011) is the versioned
``cap_analysis_package`` comparison (``compare_schedule_plans_v1``), never a
scheduler-local formula, and it never enters the objective or its weights. It
needs an explicit ``seconds_per_tick`` from the caller: ticks are converted to
seconds by that value only, never inferred from ``tick_unit`` or defaulted.

One wall-clock decision budget covers a replan (WP-SCH-005, FR-SCH-012): the
policy's solver limit, capped at 30 s for an operational profile. Every CP-SAT
attempt searches only until the same deadline, and when CP-SAT returns no solution
the heuristic fallback answers with a candidate or an explicit failure. Model
building and solver shutdown are not preemptible, so the budget is not a hard
real-time guarantee. Durations, capacity,
windows, holds, execution progress and the baseline are inputs: the published
snapshot carries none of the first five, and no published contract carries the
active schedule's assignments. Progress is never inferred from planned times.

Interrupted work has no remaining-duration or resume fact, so it is never restarted
or moved. Its job is reported as blocked, its machine slot is not planned at all,
and the result says its scope is incomplete.
The policy is a development policy until a profile is frozen.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from cap_analysis_package import (
    ScheduleOperationV1,
    SchedulePlanV1,
    ScheduleStabilityV1,
    compare_schedule_plans_v1,
)

from manufacturing_scheduler.cpsat import (
    MAX_WEIGHT,
    Commitment,
    Placement,
    ProfileMode,
    SolveResult,
    SolverProfile,
    SolveStatus,
    solve,
)
from manufacturing_scheduler.cpsat_problem import (
    MAX_TICKS,
    Job,
    Machine,
    Operation,
    SchedulingProblem,
    Window,
)
from manufacturing_scheduler.errors import ReplanError
from manufacturing_scheduler.fallback import (
    FallbackResult,
    FallbackStatus,
    heuristic_schedule,
)
from manufacturing_scheduler.observability import (
    correlation as scheduler_correlation,
)
from manufacturing_scheduler.observability import (
    record_replan,
    traced_operation,
)
from manufacturing_scheduler.snapshot import PlanningSnapshot, Usability

PROFILE_STATUS = "DEVELOPMENT_UNFROZEN"
OPERATIONAL_BUDGET_CEILING_SECONDS = 30.0  # NFR-PERF-008
#: The rest of the budget is kept for solver shutdown, extraction and the fallback.
SEARCH_BUDGET_SHARE = 0.9
_SOLVED = (SolveStatus.OPTIMAL, SolveStatus.TIME_LIMIT_WITH_SOLUTION)
Key = tuple[str, str]


class TriggerClass(StrEnum):
    """The rescheduling triggers docs/02 names."""

    MACHINE_FAILED = "MACHINE_FAILED"
    MACHINE_RECOVERED = "MACHINE_RECOVERED"
    MAINTENANCE_CHANGED = "MAINTENANCE_CHANGED"
    MATERIAL_HELD = "MATERIAL_HELD"
    QUALITY_EXCURSION = "QUALITY_EXCURSION"
    PRIORITY_CHANGED = "PRIORITY_CHANGED"
    SCHEDULE_INVALIDATED = "SCHEDULE_INVALIDATED"
    ELIGIBILITY_CHANGED = "ELIGIBILITY_CHANGED"


#: A policy must accept these; configuration cannot silence a safety disruption.
SAFETY_TRIGGERS = frozenset(
    {
        TriggerClass.MACHINE_FAILED,
        TriggerClass.MATERIAL_HELD,
        TriggerClass.QUALITY_EXCURSION,
        TriggerClass.SCHEDULE_INVALIDATED,
    }
)
_OPPORTUNITIES = frozenset(
    {
        TriggerClass.MACHINE_RECOVERED,
        TriggerClass.PRIORITY_CHANGED,
        TriggerClass.ELIGIBILITY_CHANGED,
    }
)
#: Triggers no contract lets the Scheduler consume yet; a caller states them typed.
_NO_FAILURE_FACT = (
    "no published equipment failure or recovery fact the Scheduler consumes; a "
    "snapshot maintenance_state does not prove either (Core, Simulator)"
)
UNBOUND_SOURCES = {
    TriggerClass.MACHINE_FAILED: _NO_FAILURE_FACT,
    TriggerClass.MACHINE_RECOVERED: _NO_FAILURE_FACT,
    TriggerClass.MATERIAL_HELD: "core.lot-held does not declare Scheduler as a "
    "consumer and core.scheduling-snapshot.v1 carries no holds (Core)",
    TriggerClass.SCHEDULE_INVALIDATED: "core.schedule-state-event.v1 does not "
    "declare Scheduler as a consumer (Core)",
    TriggerClass.QUALITY_EXCURSION: "no published excursion event (Core, AI)",
}


@dataclass(frozen=True, slots=True)
class Trigger:
    event_id: str
    trigger_class: TriggerClass
    world_id: str
    subject_id: str | None  # a machine or job; None only for SCHEDULE_INVALIDATED
    occurred_tick: int

    def __post_init__(self) -> None:
        _text(self.event_id, "event_id")
        _text(self.world_id, "world_id")
        if not isinstance(self.trigger_class, TriggerClass):
            raise ReplanError("UNKNOWN_TRIGGER")
        if self.subject_id is not None:
            _text(self.subject_id, "subject_id")
        elif self.trigger_class is not TriggerClass.SCHEDULE_INVALIDATED:
            raise ReplanError("MALFORMED", "subject_id")
        _number(self.occurred_tick, "occurred_tick", 0, MAX_TICKS)


@dataclass(frozen=True, slots=True)
class ReplanPolicy:
    """Every value is the caller's; nothing is defaulted."""

    policy_id: str
    version: str
    window_ticks: int  # uncommitted jobs released inside now + window are admitted
    cadence_ticks: int  # periodic re-optimization interval
    freeze_ticks: int  # commitments starting this soon cost more to move
    freeze_weight: int  # extra multiple of the move cost inside the freeze window
    tardiness_weight: int
    shift_weight: int  # per tick a start moves
    machine_change_weight: int
    accepted: frozenset[TriggerClass]
    solver: SolverProfile

    def __post_init__(self) -> None:
        _text(self.policy_id, "policy_id")
        _text(self.version, "version")
        _number(self.window_ticks, "window_ticks", 1, MAX_TICKS)
        _number(self.cadence_ticks, "cadence_ticks", 1, MAX_TICKS)
        _number(self.freeze_ticks, "freeze_ticks", 0, MAX_TICKS)
        _number(self.freeze_weight, "freeze_weight", 0, 100)
        _number(self.tardiness_weight, "tardiness_weight", 1, MAX_WEIGHT)
        # SCH-INV-12: stability is never free.
        _number(self.shift_weight, "shift_weight", 1, 1_000)
        _number(self.machine_change_weight, "machine_change_weight", 1, 1_000)
        if not isinstance(self.accepted, frozenset) or not all(
            isinstance(c, TriggerClass) for c in self.accepted
        ):
            raise ReplanError("MALFORMED", "accepted")
        if not self.accepted >= SAFETY_TRIGGERS:
            raise ReplanError("SAFETY_TRIGGER_NOT_ACCEPTED")
        if not isinstance(self.solver, SolverProfile):
            raise ReplanError("MALFORMED", "solver")


class ProgressState(StrEnum):
    NOT_STARTED = "NOT_STARTED"
    #: Executing without interruption; it ends at its start plus its duration.
    RUNNING = "RUNNING"
    #: Paused, or resumed after a pause: how long it still needs is unknown.
    INTERRUPTED = "INTERRUPTED"


@dataclass(frozen=True, slots=True)
class Progress:
    """The stated execution fact of one job's next remaining operation."""

    job_id: str
    operation_id: str
    state: ProgressState
    machine_id: str | None = None  # required once started
    started_tick: int | None = None  # the actual start, required once started

    def __post_init__(self) -> None:
        _text(self.job_id, "job_id")
        _text(self.operation_id, "operation_id")
        if not isinstance(self.state, ProgressState):
            raise ReplanError("MALFORMED", "progress state")
        if self.state is ProgressState.NOT_STARTED:
            if self.machine_id is not None or self.started_tick is not None:
                raise ReplanError("MALFORMED", "unstarted work has no machine or start")
            return
        _text(self.machine_id, "machine_id")
        _number(self.started_tick, "started_tick", 0, MAX_TICKS)


@dataclass(frozen=True, slots=True)
class Observation:
    """The current state: remaining work only, each operation at full length."""

    world_id: str
    state_revision: str
    now_tick: int
    problem: SchedulingProblem
    #: Exactly one fact per job, for its first remaining operation.
    progress: tuple[Progress, ...]

    def __post_init__(self) -> None:
        _text(self.world_id, "world_id")
        _text(self.state_revision, "state_revision")
        _number(self.now_tick, "now_tick", 0, MAX_TICKS)
        if not isinstance(self.problem, SchedulingProblem):
            raise ReplanError("MALFORMED", "problem")
        _require_progress(self)


@dataclass(frozen=True, slots=True)
class Baseline:
    """The plan the caller treats as current. The Scheduler does not activate it."""

    world_id: str
    state_revision: str
    planned_at_tick: int  # when it was last solved; cadence runs from here
    observed_at_tick: int
    placements: tuple[Placement, ...]
    handled_event_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        _text(self.world_id, "world_id")
        _text(self.state_revision, "state_revision")
        _number(self.planned_at_tick, "planned_at_tick", 0, MAX_TICKS)
        _number(self.observed_at_tick, "observed_at_tick", 0, MAX_TICKS)
        if not isinstance(self.placements, tuple):
            raise ReplanError("MALFORMED", "placements")
        for placement in self.placements:
            _require_placement(placement)
        if not isinstance(self.handled_event_ids, frozenset):
            raise ReplanError("MALFORMED", "handled_event_ids")
        keys = [(p.job_id, p.operation_id) for p in self.placements]
        if len(set(keys)) != len(keys):
            raise ReplanError("MALFORMED", "one placement per operation")


class ReplanAction(StrEnum):
    NO_ACTION = "NO_ACTION"
    LOCAL_REPAIR = "LOCAL_REPAIR"
    FULL_RESCHEDULE = "FULL_RESCHEDULE"
    #: CP-SAT gave no solution; ``feasible`` says whether the heuristic found one.
    HEURISTIC_FALLBACK = "HEURISTIC_FALLBACK"


class ReplanReason(StrEnum):
    NO_BASELINE = "NO_BASELINE"
    CADENCE_DUE = "CADENCE_DUE"
    SCHEDULE_INVALIDATED = "SCHEDULE_INVALIDATED"
    OPPORTUNITY = "OPPORTUNITY"
    INVALID_COMMITMENT = "INVALID_COMMITMENT"
    NEW_WORK = "NEW_WORK"
    EXCURSION_RELEASE = "EXCURSION_RELEASE"
    NOTHING_CHANGED = "NOTHING_CHANGED"
    NOTHING_TO_PLAN = "NOTHING_TO_PLAN"
    LOCAL_REPAIR_INFEASIBLE = "LOCAL_REPAIR_INFEASIBLE"
    LOCAL_REPAIR_NO_SOLUTION = "LOCAL_REPAIR_NO_SOLUTION"
    BLOCKED_BY_INTERRUPTED_WORK = "BLOCKED_BY_INTERRUPTED_WORK"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"  # an attempt was skipped, not run
    HEURISTIC_FALLBACK = "HEURISTIC_FALLBACK"
    FALLBACK_NO_CANDIDATE = "FALLBACK_NO_CANDIDATE"


@dataclass(frozen=True, slots=True)
class ReplanResult:
    action: ReplanAction
    reasons: tuple[ReplanReason, ...]
    world_id: str
    state_revision: str
    planned_at_tick: int
    observed_at_tick: int
    policy_id: str
    policy_version: str
    feasible: bool  # the placements satisfy the constraints for the work planned
    placements: tuple[Placement, ...]
    solve: SolveResult | None
    released: tuple[Key, ...]  # baseline commitments the disruption freed
    running: tuple[Key, ...]  # kept where they are
    held_job_ids: tuple[str, ...]
    #: Jobs left unplanned because of interrupted work; they are not rescheduled.
    blocked_job_ids: tuple[str, ...]
    deferred_job_ids: tuple[str, ...]  # outside the rolling window
    duplicate_event_ids: tuple[str, ...]
    late_event_ids: tuple[str, ...]  # older than the baseline; still evaluated
    unaccepted_event_ids: tuple[str, ...]
    handled_event_ids: frozenset[str]
    #: The AnalysisPackage comparison with the baseline. None when there is no
    #: baseline, no candidate, or either plan has no operation (the package defines
    #: no comparison of an empty plan); never a value computed here.
    stability: ScheduleStabilityV1 | None
    #: Set when CP-SAT gave no solution; its candidate is then in ``placements``.
    fallback: FallbackResult | None = None
    decision_budget_seconds: float | None = None  # None when nothing was solved
    profile_status: str = PROFILE_STATUS

    @property
    def scope_complete(self) -> bool:
        """False when interrupted work leaves jobs out: not a full recovery."""
        return not self.blocked_job_ids

    def as_baseline(self) -> Baseline:
        """For a caller whose activation owner adopted this candidate."""
        if not self.feasible:
            raise ReplanError("NO_CANDIDATE")
        return Baseline(
            self.world_id,
            self.state_revision,
            self.planned_at_tick,
            self.observed_at_tick,
            self.placements,
            self.handled_event_ids,
        )


def _text(value: object, name: str) -> None:
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        raise ReplanError("MALFORMED", name)


def _number(value: object, name: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ReplanError("MALFORMED", name)


def _require_placement(item: object) -> None:
    if not isinstance(item, Placement):
        raise ReplanError("MALFORMED", "placement")
    _text(item.job_id, "job_id")
    _text(item.operation_id, "operation_id")
    _text(item.machine_id, "machine_id")
    _number(item.start_tick, "start_tick", 0, MAX_TICKS)
    _number(item.end_tick, "end_tick", item.start_tick + 1, MAX_TICKS)


def _require_progress(observation: Observation) -> None:
    """One consistent fact per job, and occupancy that can physically exist."""
    now, problem = observation.now_tick, observation.problem
    facts = observation.progress
    if not isinstance(facts, tuple) or not all(isinstance(f, Progress) for f in facts):
        raise ReplanError("MALFORMED", "progress")
    machines = {m.machine_id: m for m in problem.machines}
    first = {j.job_id: j.operations[0] for j in problem.jobs}
    stated = [f.job_id for f in facts]
    if len(set(stated)) != len(stated) or set(stated) != set(first):
        raise ReplanError("PROGRESS_INCOMPLETE", "exactly one fact per job")
    occupied: Counter[str] = Counter()
    for fact in facts:
        step = first[fact.job_id]
        if fact.operation_id != step.operation_id:
            raise ReplanError("PROGRESS_CONTRADICTS_STATE", fact.job_id)
        if fact.state is ProgressState.NOT_STARTED:
            continue
        machine = machines.get(fact.machine_id or "")
        start = fact.started_tick or 0
        if (
            machine is None
            or machine.machine_id not in step.eligible_machine_ids
            or start > now
        ):
            raise ReplanError("PROGRESS_CONTRADICTS_STATE", fact.job_id)
        if fact.state is ProgressState.RUNNING:
            end = start + step.duration_ticks
            if not now < end <= problem.horizon_ticks or any(
                w.start_tick < end and now < w.end_tick for w in machine.unavailable
            ):
                raise ReplanError("PROGRESS_CONTRADICTS_STATE", fact.job_id)
        occupied[machine.machine_id] += 1
    for machine_id, count in occupied.items():
        if count > machines[machine_id].capacity:
            raise ReplanError("OCCUPANCY_EXCEEDS_CAPACITY", machine_id)


@dataclass(frozen=True, slots=True)
class _Events:
    active: tuple[Trigger, ...]
    duplicates: tuple[str, ...]
    late: tuple[str, ...]
    unaccepted: tuple[str, ...]


def _sort_events(
    triggers: tuple[Trigger, ...],
    observation: Observation,
    baseline: Baseline | None,
    policy: ReplanPolicy,
) -> _Events:
    seen: dict[str, Trigger] = {}
    active: list[Trigger] = []
    duplicates: list[str] = []
    late: list[str] = []
    unaccepted: list[str] = []
    handled = baseline.handled_event_ids if baseline else frozenset()
    for trigger in triggers:
        if not isinstance(trigger, Trigger):
            raise ReplanError("MALFORMED", "trigger")
        if trigger.world_id != observation.world_id:
            raise ReplanError("CROSS_WORLD", trigger.event_id)
        if trigger.occurred_tick > observation.now_tick:
            raise ReplanError("FUTURE_EVENT", trigger.event_id)
        repeated = trigger.event_id in seen
        if seen.setdefault(trigger.event_id, trigger) != trigger:
            raise ReplanError("CONFLICTING_EVENT", trigger.event_id)
        if repeated or trigger.event_id in handled:
            duplicates.append(trigger.event_id)
            continue
        if baseline and trigger.occurred_tick < baseline.planned_at_tick:
            late.append(trigger.event_id)
        if trigger.trigger_class in policy.accepted:
            active.append(trigger)
        else:
            unaccepted.append(trigger.event_id)
    return _Events(tuple(active), tuple(duplicates), tuple(late), tuple(unaccepted))


def _require_state_reflects(events: _Events, observation: Observation) -> None:
    """A current failure or hold must be in the stated problem; never plan against it."""
    now = observation.now_tick
    machines = {m.machine_id: m for m in observation.problem.machines}
    jobs = {j.job_id: j for j in observation.problem.jobs}
    for trigger in events.active:
        if trigger.event_id in events.late or any(
            other.trigger_class is TriggerClass.MACHINE_RECOVERED
            and other.subject_id == trigger.subject_id
            and other.occurred_tick > trigger.occurred_tick
            for other in events.active
        ):
            continue  # superseded: the current state is authoritative
        subject = trigger.subject_id or ""
        if trigger.trigger_class is TriggerClass.MATERIAL_HELD:
            if subject in jobs and not jobs[subject].held:
                raise ReplanError("STATE_CONTRADICTS_EVENT", trigger.event_id)
        elif trigger.trigger_class is TriggerClass.MACHINE_FAILED:
            machine = machines.get(subject)
            usable = machine is not None and not any(
                w.start_tick <= now < w.end_tick for w in machine.unavailable
            )
            if usable and any(
                subject in op.eligible_machine_ids
                for job in jobs.values()
                if not job.held
                for op in job.operations
            ):
                raise ReplanError("STATE_CONTRADICTS_EVENT", trigger.event_id)


def _from_now(machine: Machine, now: int) -> Machine:
    """Only the unavailability still ahead; the past cannot move running work."""
    windows = tuple(
        Window(max(w.start_tick, now), w.end_tick)
        for w in machine.unavailable
        if w.end_tick > now
    )
    return replace(machine, unavailable=windows)


def _placement_holds(
    placement: Placement,
    operation: Operation,
    job: Job,
    machines: dict[str, Machine],
    now: int,
    horizon: int,
) -> bool:
    machine = machines.get(placement.machine_id)
    start, end = placement.start_tick, placement.end_tick
    return (
        machine is not None
        and placement.machine_id in operation.eligible_machine_ids
        and end - start == operation.duration_ticks
        and end <= horizon
        and start >= job.release_tick
        and not any(
            w.start_tick < end and start < w.end_tick for w in machine.unavailable
        )
    )


def _over_capacity(
    kept: dict[Key, Placement], machines: dict[str, Machine]
) -> set[Key]:
    """Commitments on a machine that no longer fits them all at once."""
    found: set[Key] = set()
    for key, item in kept.items():
        together = [
            other
            for other in kept.values()
            if other.machine_id == item.machine_id
            and other.start_tick <= item.start_tick < other.end_tick
        ]
        if len(together) > machines[item.machine_id].capacity:
            found.add(key)
    return found


@dataclass(slots=True)
class _Work:
    jobs: list[Job]
    running: dict[Key, Placement]
    valid: dict[Key, Placement]  # baseline commitments still feasible, not running
    moved: dict[Key, Placement]  # baseline commitments that no longer hold
    freed: set[Key]  # released for an excursion: no cost to move
    dropped: set[Key]  # commitments of held jobs that are no longer planned
    new: list[Key]
    held: list[str]
    blocked: list[str]
    deferred: list[str]


def _reachable(operation: Operation, machines: dict[str, Machine]) -> Operation:
    """Slots held by interrupted work are not offered to anything."""
    return replace(
        operation,
        eligible_machine_ids=tuple(
            m for m in operation.eligible_machine_ids if m in machines
        ),
    )


def _classify(
    observation: Observation,
    baseline: Baseline | None,
    events: _Events,
    policy: ReplanPolicy,
    machines: dict[str, Machine],
) -> _Work:
    now, horizon = observation.now_tick, observation.problem.horizon_ticks
    prior = {
        (p.job_id, p.operation_id): p for p in (baseline.placements if baseline else ())
    }
    excursions = {
        t.subject_id
        for t in events.active
        if t.trigger_class is TriggerClass.QUALITY_EXCURSION
    }
    work = _Work([], {}, {}, {}, set(), set(), [], [], [], [])
    facts = {f.job_id: f for f in observation.progress}
    for job in observation.problem.jobs:
        keys = [(job.job_id, op.operation_id) for op in job.operations]
        fact = facts[job.job_id]
        current = None
        if fact.state is ProgressState.RUNNING:
            start = fact.started_tick or 0
            current = Placement(
                *keys[0],
                fact.machine_id or "",
                start,
                start + job.operations[0].duration_ticks,
            )
            work.running[keys[0]] = current
        # Interrupted work, or a step whose every machine such work occupies.
        remaining = job.operations[0 if current is None else 1 :]
        stuck = (
            not machines
            or fact.state is ProgressState.INTERRUPTED
            or any(
                op.eligible_machine_ids
                and not machines.keys() & set(op.eligible_machine_ids)
                for op in remaining
            )
        )
        if job.held:
            work.held.append(job.job_id)
        if stuck:
            work.blocked.append(job.job_id)
        if job.held or stuck:
            # No new dispatch; work already on a machine still occupies it.
            if current is not None:
                first = _reachable(job.operations[0], machines)
                work.jobs.append(replace(job, operations=(first,), held=False))
            work.dropped.update(k for k in keys if k in prior and k not in work.running)
            continue
        if (
            current is None
            and not any(k in prior for k in keys)
            and job.release_tick >= now + policy.window_ticks
        ):
            work.deferred.append(job.job_id)
            continue
        broken = False  # once one step moves, later steps of the job may have to
        previous_end = 0
        for key, op in zip(keys, job.operations, strict=True):
            if current is not None and key == keys[0]:
                previous_end = current.end_tick
                continue
            item = prior.get(key)
            if item is None:
                work.new.append(key)
                broken = True
                continue
            # A planned start now in the past did not happen: progress says so.
            holds = (
                not broken
                and item.start_tick >= max(now, previous_end)
                and _placement_holds(item, op, job, machines, now, horizon)
            )
            previous_end = item.end_tick
            if not holds:
                work.moved[key] = item
                broken = True
            elif excursions & {job.job_id, item.machine_id}:
                work.freed.add(key)
                work.moved[key] = item
                broken = True
            else:
                work.valid[key] = item
        steps = tuple(_reachable(op, machines) for op in job.operations)
        work.jobs.append(
            replace(job, operations=steps, release_tick=max(job.release_tick, now))
        )
    for key in _over_capacity({**work.running, **work.valid}, machines):
        if key in work.valid:
            work.moved[key] = work.valid.pop(key)
    return work


def _commitments(
    work: _Work, policy: ReplanPolicy, now: int, *, repair: bool
) -> tuple[Commitment, ...]:
    def commit(key: Key, item: Placement, fixed: bool, factor: int) -> Commitment:
        return Commitment(
            key[0],
            key[1],
            item.machine_id,
            item.start_tick,
            fixed,
            policy.machine_change_weight * factor,
            policy.shift_weight * factor,
        )

    found = [commit(k, p, True, 0) for k, p in work.running.items()]
    for key, item in work.valid.items():
        frozen = item.start_tick < now + policy.freeze_ticks
        factor = 1 + policy.freeze_weight if frozen else 1
        found.append(commit(key, item, repair, factor))
    found.extend(
        commit(key, item, False, 0 if key in work.freed else 1)
        for key, item in work.moved.items()
    )
    return tuple(found)


#: Scope label of the plan identities below. They name one exact set of placements
#: for a comparison; they are not RecoveryPlan, activation or release identities.
LOCAL_PLAN_ID_SCOPE = "scheduler.local-schedule-comparison.v1"


def _seconds_per_tick(value: object) -> int:
    """The caller's exact tick length. Never inferred from ``tick_unit``, never 1."""
    if type(value) is not int or value < 1:
        raise ReplanError("MALFORMED", "seconds_per_tick")
    return value


def package_operation_id(job_id: str, operation_id: str) -> str:
    """One unambiguous AnalysisPackage ``operation_id`` for the pair.

    The JSON array of the two strings is injective, so no separator inside an
    identifier can make two different pairs collide.
    """
    return json.dumps([job_id, operation_id], ensure_ascii=False, separators=(",", ":"))


def local_plan_id(
    world_id: str,
    state_revision: str,
    seconds_per_tick: int,
    placements: tuple[Placement, ...],
) -> str:
    """A deterministic digest of the exact world, revision, scale and placements."""
    body = {
        "scope": LOCAL_PLAN_ID_SCOPE,
        "world_id": world_id,
        "state_revision": state_revision,
        "seconds_per_tick": seconds_per_tick,
        "placements": sorted(
            [p.job_id, p.operation_id, p.machine_id, p.start_tick, p.end_tick]
            for p in placements
        ),
    }
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sch-local-plan-" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _rank_order(p: Placement) -> tuple[str, int, int, str, str]:
    return (p.machine_id, p.start_tick, p.end_tick, p.job_id, p.operation_id)


def schedule_plan(
    world_id: str,
    state_revision: str,
    seconds_per_tick: int,
    placements: tuple[Placement, ...],
) -> SchedulePlanV1:
    """Placements as an AnalysisPackage plan.

    The per-machine ``sequence`` is the rank of ``(start_tick, end_tick, job_id,
    operation_id)`` among that machine's placements, so equal starts are ordered
    deterministically; ``start_seconds`` is ``start_tick * seconds_per_tick``.
    """
    scale = _seconds_per_tick(seconds_per_tick)
    ranks: Counter[str] = Counter()
    operations: list[ScheduleOperationV1] = []
    try:
        for p in sorted(placements, key=_rank_order):
            operations.append(
                ScheduleOperationV1(
                    package_operation_id(p.job_id, p.operation_id),
                    p.machine_id,
                    ranks[p.machine_id],
                    p.start_tick * scale,
                )
            )
            ranks[p.machine_id] += 1
        return SchedulePlanV1(
            local_plan_id(world_id, state_revision, scale, placements),
            tuple(operations),
        )
    except ValueError as error:  # an empty plan, a repeated operation or a bad id
        raise ReplanError("MALFORMED", "schedule plan") from error


def schedule_stability(
    baseline: Baseline | None,
    world_id: str,
    state_revision: str,
    placements: tuple[Placement, ...],
    *,
    seconds_per_tick: int | None,
) -> ScheduleStabilityV1 | None:
    """The AnalysisPackage comparison of a candidate with its baseline.

    Without a baseline nothing is compared. With one, ``seconds_per_tick`` must be
    the caller's exact positive integer. The package requires at least one
    operation in each plan, so a baseline or a candidate without placements has no
    comparison (None) and is not given a made-up one.
    """
    if baseline is None:
        return None
    scale = _seconds_per_tick(seconds_per_tick)
    if not baseline.placements or not placements:
        return None
    before = schedule_plan(
        baseline.world_id, baseline.state_revision, scale, baseline.placements
    )
    after = schedule_plan(world_id, state_revision, scale, placements)
    return compare_schedule_plans_v1(before, after)


def replan(
    observation: Observation,
    baseline: Baseline | None,
    triggers: tuple[Trigger, ...],
    policy: ReplanPolicy,
    *,
    correlation_id: str | None = None,
    seconds_per_tick: int | None = None,
) -> ReplanResult:
    """Decide and compute one replanning step.

    Deterministic for one-worker solves that end before the decision deadline.

    ``seconds_per_tick`` is the caller's exact tick length and is required whenever
    a baseline is given, because the stability comparison is in seconds; it is
    validated before any solve. Without a baseline nothing is compared and it is
    unused, but a value that is given must still be valid. No default exists.
    """
    cid = scheduler_correlation(correlation_id)
    started = time.monotonic()
    world = observation.world_id if isinstance(observation, Observation) else None
    with traced_operation(
        "scheduler.replan",
        correlation_id=cid,
        attributes={"trigger_count": len(triggers)},
    ):
        try:
            outcome = _replan_inner(
                observation,
                baseline,
                triggers,
                policy,
                started=started,
                seconds_per_tick=seconds_per_tick,
                correlation_id=cid,
            )
        except ReplanError as exc:
            record_replan(
                correlation_id=cid,
                world_id=world,
                action="ERROR",
                feasible=False,
                trigger_count=len(triggers),
                duration_ms=(time.monotonic() - started) * 1000.0,
                error_code=exc.code if hasattr(exc, "code") else "REPLAN_ERROR",
            )
            raise
    record_replan(
        correlation_id=cid,
        world_id=outcome.world_id,
        action=outcome.action.value,
        feasible=outcome.feasible,
        trigger_count=len(triggers),
        duration_ms=(time.monotonic() - started) * 1000.0,
    )
    return outcome


def _replan_inner(
    observation: Observation,
    baseline: Baseline | None,
    triggers: tuple[Trigger, ...],
    policy: ReplanPolicy,
    *,
    started: float,
    seconds_per_tick: int | None,
    correlation_id: str,
) -> ReplanResult:
    if not isinstance(observation, Observation) or not isinstance(policy, ReplanPolicy):
        raise ReplanError("MALFORMED", "observation or policy")
    if baseline is not None or seconds_per_tick is not None:
        _seconds_per_tick(seconds_per_tick)
    if baseline is not None:
        if not isinstance(baseline, Baseline):
            raise ReplanError("MALFORMED", "baseline")
        if baseline.world_id != observation.world_id:
            raise ReplanError("CROSS_WORLD", "baseline")
        if observation.now_tick < baseline.observed_at_tick:
            raise ReplanError("STALE_OBSERVATION")
    now = observation.now_tick
    events = _sort_events(tuple(triggers), observation, baseline, policy)
    _require_state_reflects(events, observation)
    slots = Counter(
        f.machine_id
        for f in observation.progress
        if f.state is ProgressState.INTERRUPTED
    )
    machines = {
        m.machine_id: replace(
            _from_now(m, now), capacity=m.capacity - slots[m.machine_id]
        )
        for m in observation.problem.machines
        if m.capacity > slots[m.machine_id]
    }
    work = _classify(observation, baseline, events, policy, machines)
    classes = {t.trigger_class for t in events.active}

    full: list[ReplanReason] = []
    if baseline is None:
        full.append(ReplanReason.NO_BASELINE)
    else:
        if TriggerClass.SCHEDULE_INVALIDATED in classes:
            full.append(ReplanReason.SCHEDULE_INVALIDATED)
        if classes & _OPPORTUNITIES:
            full.append(ReplanReason.OPPORTUNITY)
        if now - baseline.planned_at_tick >= policy.cadence_ticks:
            full.append(ReplanReason.CADENCE_DUE)
    repair: list[ReplanReason] = []
    if work.moved.keys() - work.freed or work.dropped:
        repair.append(ReplanReason.INVALID_COMMITMENT)
    if work.freed:
        repair.append(ReplanReason.EXCURSION_RELEASE)
    if work.new and baseline is not None:
        repair.append(ReplanReason.NEW_WORK)
    blocked = [ReplanReason.BLOCKED_BY_INTERRUPTED_WORK] if work.blocked else []

    handled = (baseline.handled_event_ids if baseline else frozenset()) | {
        t.event_id for t in events.active
    }

    def result(
        action: ReplanAction,
        reasons: list[ReplanReason],
        solved: SolveResult | None,
        placements: tuple[Placement, ...],
        feasible: bool,
        fallback: FallbackResult | None = None,
        budget_seconds: float | None = None,
    ) -> ReplanResult:
        planned = now
        if action is ReplanAction.NO_ACTION and baseline is not None:
            planned = baseline.planned_at_tick
        return ReplanResult(
            action,
            tuple(reasons + blocked),
            observation.world_id,
            observation.state_revision,
            planned,
            now,
            policy.policy_id,
            policy.version,
            feasible,
            placements,
            solved,
            tuple(sorted({*work.moved, *work.dropped})),
            tuple(sorted(work.running)),
            tuple(sorted(work.held)),
            tuple(sorted(work.blocked)),
            tuple(sorted(work.deferred)),
            events.duplicates,
            events.late,
            events.unaccepted,
            handled,
            schedule_stability(
                baseline,
                observation.world_id,
                observation.state_revision,
                placements,
                seconds_per_tick=seconds_per_tick,
            )
            if feasible
            else None,
            fallback,
            budget_seconds,
        )

    unchanged = tuple(
        sorted(
            {**work.running, **work.valid}.values(),
            key=lambda p: (p.job_id, p.start_tick),
        )
    )
    if not work.jobs:
        # With nothing placed and work blocked there is no candidate to adopt.
        return result(
            ReplanAction.NO_ACTION,
            [ReplanReason.NOTHING_TO_PLAN],
            None,
            (),
            not work.blocked,
        )
    if not full and not repair:
        return result(
            ReplanAction.NO_ACTION,
            [ReplanReason.NOTHING_CHANGED],
            None,
            unchanged,
            True,
        )

    if observation.problem.horizon_ticks <= now:
        raise ReplanError("HORIZON_EXHAUSTED")
    problem = SchedulingProblem(
        observation.problem.tick_unit,
        observation.problem.horizon_ticks,
        tuple(machines.values()),
        tuple(work.jobs),
    )

    budget = float(policy.solver.time_limit_seconds)
    if policy.solver.mode is ProfileMode.OPERATIONAL:
        budget = min(budget, OPERATIONAL_BUDGET_CEILING_SECONDS)
    deadline = started + budget * SEARCH_BUDGET_SHARE

    def attempt(*, local: bool) -> SolveResult | None:
        if time.monotonic() >= deadline:
            return None
        return solve(
            problem,
            policy.solver,
            commitments=_commitments(work, policy, now, repair=local),
            tardiness_weight=policy.tardiness_weight,
            deadline=deadline,
            correlation_id=correlation_id,
        )

    reasons = full + repair
    last: SolveResult | None = None
    if not full and work.valid:
        last = attempt(local=True)
        if last is not None:
            if last.status in _SOLVED:
                return result(
                    ReplanAction.LOCAL_REPAIR,
                    reasons,
                    last,
                    last.placements,
                    True,
                    budget_seconds=budget,
                )
            reasons.append(
                ReplanReason.LOCAL_REPAIR_INFEASIBLE
                if last.status is SolveStatus.INFEASIBLE
                else ReplanReason.LOCAL_REPAIR_NO_SOLUTION
            )
    solved = attempt(local=False)
    if solved is None:
        reasons.append(ReplanReason.BUDGET_EXHAUSTED)
    elif solved.status is not SolveStatus.FAILED:
        # A proven INFEASIBLE needs no fallback: no rule can schedule around it.
        return result(
            ReplanAction.FULL_RESCHEDULE,
            reasons,
            solved,
            solved.placements,
            solved.status in _SOLVED,
            budget_seconds=budget,
        )
    fallback = heuristic_schedule(
        problem, commitments=_commitments(work, policy, now, repair=False)
    )
    found = fallback.status is FallbackStatus.CANDIDATE
    reasons.append(
        ReplanReason.HEURISTIC_FALLBACK if found else ReplanReason.FALLBACK_NO_CANDIDATE
    )
    return result(
        ReplanAction.HEURISTIC_FALLBACK,
        reasons,
        solved or last,
        fallback.placements,
        found,
        fallback,
        budget,
    )


def run_rolling_horizon(
    steps: Iterable[tuple[Observation, tuple[Trigger, ...]]],
    policy: ReplanPolicy,
    *,
    adopt: Callable[[ReplanResult], bool],
    seconds_per_tick: int,
    baseline: Baseline | None = None,
) -> tuple[ReplanResult, ...]:
    """The rolling loop. ``adopt`` is the activation owner's answer, not ours: only
    an adopted candidate becomes the next step's baseline. ``seconds_per_tick`` is
    the caller's exact tick length for every step's stability comparison."""
    _seconds_per_tick(seconds_per_tick)
    results: list[ReplanResult] = []
    for observation, triggers in steps:
        outcome = replan(
            observation, baseline, triggers, policy, seconds_per_tick=seconds_per_tick
        )
        results.append(outcome)
        if outcome.feasible and adopt(outcome) is True:
            baseline = outcome.as_baseline()
    return tuple(results)


def snapshot_triggers(
    previous: PlanningSnapshot, current: PlanningSnapshot, *, occurred_tick: int
) -> tuple[Trigger, ...]:
    """Triggers from two published ``core.scheduling-snapshot.v1`` reads.

    It reads only what the snapshot carries: equipment maintenance state, lot
    priority and eligibility. A maintenance label says nothing about failure or
    recovery, so every change of it is MAINTENANCE_CHANGED. It is a comparison of
    reads, not an event subscription (see ``UNBOUND_SOURCES``).
    """
    if previous.world_id != current.world_id:
        raise ReplanError("CROSS_WORLD", "snapshot")
    if current.generated_at < previous.generated_at:
        raise ReplanError("STALE_OBSERVATION", "snapshot")
    if current.usability is not Usability.NORMAL:
        raise ReplanError("UNUSABLE_SNAPSHOT", ",".join(current.diagnostics))
    found: list[tuple[TriggerClass, str]] = []
    states = {e.equipment_id: e.maintenance_state for e in previous.equipment}
    for equipment in current.equipment:
        old = states.get(equipment.equipment_id)
        if old is not None and old is not equipment.maintenance_state:
            found.append((TriggerClass.MAINTENANCE_CHANGED, equipment.equipment_id))
    lots = {lot.lot_id: lot for lot in previous.lots}
    for lot in current.lots:
        before = lots.get(lot.lot_id)
        if before is None:
            continue
        if before.priority != lot.priority:
            found.append((TriggerClass.PRIORITY_CHANGED, lot.lot_id))
        if set(before.eligible_equipment_ids) != set(lot.eligible_equipment_ids):
            found.append((TriggerClass.ELIGIBILITY_CHANGED, lot.lot_id))
    return tuple(
        Trigger(
            f"snapshot:{current.snapshot_revision}:{kind.value}:{subject}",
            kind,
            current.world_id,
            subject,
            occurred_tick,
        )
        for kind, subject in found
    )
