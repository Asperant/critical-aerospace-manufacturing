"""Counterfactual candidate schedule evaluation on forked Simulator worlds (WP-SCH-006).

Consumes frozen ``simulator.world-snapshot.v1`` state from WP-SIM-004, forks an
isolated child world per candidate plan with optional Common Random Numbers (CRN)
so exogenous random draws match across paired comparisons, evaluates schedule
assignments in that fork, and binds resulting metrics back onto ``Candidate``
proposals without mutating primary worlds or claiming Validator certification.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import cast

from manufacturing_simulator.baseline import BaselinePolicy, fifo
from manufacturing_simulator.decision import (
    DecisionRequest,
    DispatchIntake,
    IntakeSource,
)
from manufacturing_simulator.operations.facility import LotReport, OperationalFacility
from manufacturing_simulator.ports import DecisionProvider
from manufacturing_simulator.serialization import canonical_bytes
from manufacturing_simulator.snapshot_fork import (
    WorldSnapshotV1,
    assert_world_scope,
    fork_isolated_world,
    verify_world_snapshot,
)

from manufacturing_scheduler.errors import SchedulerError
from manufacturing_scheduler.plans import (
    Assignment,
    Candidate,
    Counterfactual,
    CounterfactualStatus,
    RecoveryPlan,
)

COUNTERFACTUAL_EVALUATION_SCHEMA = "scheduler.counterfactual-evaluation.v1"


class CounterfactualEvaluationError(SchedulerError):
    """Counterfactual candidate evaluation rejected an invalid snapshot or plan."""


@dataclass(frozen=True, slots=True)
class CandidateCounterfactualOutcome:
    """Deterministic simulation summary for one candidate evaluated in a fork."""

    candidate_id: str
    counterfactual_world_id: str
    snapshot_id: str
    snapshot_digest: str
    common_random_numbers: bool
    evaluation_horizon: int
    completed_lots: int
    scrapped_lots: int
    wip_at_horizon: int
    total_tardiness_ticks: int
    makespan_ticks: int
    processed_events: int
    termination: str
    outcome_digest: str
    result_ref: str


@dataclass(frozen=True, slots=True)
class CounterfactualBatchResult:
    """Paired counterfactual comparison results over one immutable parent snapshot."""

    schema_version: str
    parent_world_id: str
    snapshot_id: str
    snapshot_digest: str
    common_random_numbers: bool
    outcomes: tuple[CandidateCounterfactualOutcome, ...]
    evaluated_candidates: tuple[Candidate, ...]
    ranking: tuple[str, ...]


class ScheduledPlanDecisionProvider(DecisionProvider):
    """Execute a candidate plan's ordered assignments inside one forked world.

    Enforces strict world-scope isolation against ``expected_world_id`` and delegates
    only remaining unscheduled visits to ``fallback`` when provided.
    """

    def __init__(
        self,
        *,
        expected_world_id: str,
        candidate: Candidate,
        schedule_version: str,
        fallback: BaselinePolicy | None = None,
    ) -> None:
        self._expected_world_id = expected_world_id
        self._candidate_id = candidate.candidate_id
        self._schedule_version = schedule_version
        self._fallback = fallback
        ordered = sorted(
            candidate.assignments,
            key=lambda item: (item.start_at, item.assignment_id),
        )
        self._remaining: list[Assignment] = list(ordered)

    @property
    def rule_id(self) -> str:
        return f"plan:{self._candidate_id}"

    @property
    def rule_version(self) -> str:
        return "1"

    def decide(self, request: DecisionRequest) -> DispatchIntake | None:
        assert_world_scope(
            self._expected_world_id,
            request.world_id,
            action="ScheduledPlanDecisionProvider.decide",
        )
        candidates_by_lot = {
            item.lot_id: item
            for item in request.candidates
            if request.machine_id in item.eligible_machine_ids
        }
        if not candidates_by_lot:
            return None

        chosen_index: int | None = None
        for idx, assignment in enumerate(self._remaining):
            if assignment.equipment_id != request.machine_id:
                continue
            eligible = candidates_by_lot.get(assignment.lot_id)
            if eligible is None:
                continue
            if eligible.route_step != assignment.visit_id:
                continue
            chosen_index = idx
            break

        if chosen_index is not None:
            assignment = self._remaining.pop(chosen_index)
            eligible = candidates_by_lot[assignment.lot_id]
            return DispatchIntake(
                dispatch_id=f"DSP-{request.request_id}-{assignment.assignment_id}",
                world_id=request.world_id,
                request_id=request.request_id,
                lot_id=eligible.lot_id,
                lot_revision=eligible.lot_revision,
                route_step=eligible.route_step,
                machine_id=request.machine_id,
                decision_time=request.simulation_time,
                rule_id=f"plan:{self._candidate_id}",
                rule_version="1",
                schedule_version=self._schedule_version,
                base_state_revision=request.state_revision,
                source=IntakeSource.EXTERNAL_DECIDER,
                reason=f"candidate assignment {assignment.assignment_id}",
            )

        if self._fallback is not None:
            return self._fallback.decide(request)
        return None


def _due_map(snapshot: WorldSnapshotV1) -> dict[str, int]:
    due: dict[str, int] = {}
    for lot in snapshot.facility_config.get("lots", ()):
        due[str(lot["lot_id"])] = int(lot["due_at"])
    return due


def _lot_completion_time(report: LotReport) -> int | None:
    if report.lifecycle != "COMPLETED" or not report.executions:
        return None
    ended = [ex.ended_at for ex in report.executions if ex.ended_at is not None]
    return max(ended) if ended else None


def _summarize_fork(
    *,
    candidate: Candidate,
    fork_world_id: str,
    snapshot: WorldSnapshotV1,
    common_random_numbers: bool,
    evaluation_horizon: int,
    facility: OperationalFacility,
    clock_now: int,
    processed_events: int,
    termination: str,
) -> CandidateCounterfactualOutcome:
    due_dates = _due_map(snapshot)
    reports = facility.lot_reports()
    completed = 0
    scrapped = 0
    wip = 0
    total_tardiness = 0
    makespan = clock_now

    completion_times: list[int] = []
    for rep in reports:
        if rep.lifecycle == "COMPLETED":
            completed += 1
            comp_time = _lot_completion_time(rep)
            effective_end = clock_now if comp_time is None else comp_time
            completion_times.append(effective_end)
            due = due_dates.get(rep.lot_id, evaluation_horizon)
            total_tardiness += max(0, effective_end - due)
        elif rep.lifecycle == "SCRAPPED":
            scrapped += 1
        elif rep.lifecycle == "IN_PRODUCTION":
            wip += 1
            due = due_dates.get(rep.lot_id, evaluation_horizon)
            total_tardiness += max(0, clock_now - due)

    if completion_times:
        makespan = max(completion_times)

    summary_doc = {
        "schema_version": COUNTERFACTUAL_EVALUATION_SCHEMA,
        "candidate_id": candidate.candidate_id,
        "counterfactual_world_id": fork_world_id,
        "snapshot_id": snapshot.snapshot_id,
        "snapshot_digest": snapshot.content_digest,
        "common_random_numbers": common_random_numbers,
        "evaluation_horizon": evaluation_horizon,
        "completed_lots": completed,
        "scrapped_lots": scrapped,
        "wip_at_horizon": wip,
        "total_tardiness_ticks": total_tardiness,
        "makespan_ticks": makespan,
        "processed_events": processed_events,
        "termination": termination,
    }
    outcome_digest = (
        "sha256:" + hashlib.sha256(canonical_bytes(summary_doc)).hexdigest()
    )
    short_hash = outcome_digest.split(":", 1)[1][:16]
    result_ref = (
        f"urn:cap:scheduler:counterfactual:{snapshot.snapshot_id}:"
        f"{candidate.candidate_id}:{short_hash}"
    )
    return CandidateCounterfactualOutcome(
        candidate_id=candidate.candidate_id,
        counterfactual_world_id=fork_world_id,
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.content_digest,
        common_random_numbers=common_random_numbers,
        evaluation_horizon=evaluation_horizon,
        completed_lots=completed,
        scrapped_lots=scrapped,
        wip_at_horizon=wip,
        total_tardiness_ticks=total_tardiness,
        makespan_ticks=makespan,
        processed_events=processed_events,
        termination=termination,
        outcome_digest=outcome_digest,
        result_ref=result_ref,
    )


def evaluate_candidate_counterfactuals(
    snapshot: WorldSnapshotV1,
    candidates: Sequence[Candidate],
    *,
    evaluation_horizon: int,
    max_events: int = 5000,
    common_random_numbers: bool = True,
    schedule_version: str = "cf-eval-1",
    fallback_policy: BaselinePolicy | None = None,
    seed_override: int | None = None,
) -> CounterfactualBatchResult:
    """Fork isolated worlds per candidate and evaluate them with paired randomness."""
    verify_world_snapshot(snapshot)
    if not candidates:
        raise CounterfactualEvaluationError("at least one candidate is required")
    if evaluation_horizon < snapshot.clock_now:
        raise CounterfactualEvaluationError(
            "evaluation_horizon cannot precede snapshot.clock_now"
        )
    if max_events < 1:
        raise CounterfactualEvaluationError("max_events must be >= 1")

    seen_ids: set[str] = set()
    outcomes: list[CandidateCounterfactualOutcome] = []
    updated_candidates: list[Candidate] = []
    effective_fallback = fifo() if fallback_policy is None else fallback_policy

    for candidate in candidates:
        if candidate.candidate_id in seen_ids:
            raise CounterfactualEvaluationError(
                f"duplicate candidate_id {candidate.candidate_id!r}"
            )
        seen_ids.add(candidate.candidate_id)
        fork_world_id = f"FORK-{snapshot.snapshot_id}-{candidate.candidate_id}"
        provider = ScheduledPlanDecisionProvider(
            expected_world_id=fork_world_id,
            candidate=candidate,
            schedule_version=schedule_version,
            fallback=effective_fallback,
        )
        forked = fork_isolated_world(
            snapshot,
            fork_world_id=fork_world_id,
            common_random_numbers=common_random_numbers,
            seed_override=seed_override,
            provider=provider,
        )
        run_res = forked.kernel.run(evaluation_horizon, max_events)
        outcome = _summarize_fork(
            candidate=candidate,
            fork_world_id=fork_world_id,
            snapshot=snapshot,
            common_random_numbers=common_random_numbers,
            evaluation_horizon=evaluation_horizon,
            facility=forked.facility,
            clock_now=run_res.now,
            processed_events=run_res.processed,
            termination=run_res.termination.value,
        )
        outcomes.append(outcome)
        updated_candidates.append(
            replace(
                candidate,
                counterfactual=Counterfactual(
                    status=CounterfactualStatus.AVAILABLE,
                    result_ref=outcome.result_ref,
                    counterfactual_world_id=fork_world_id,
                ),
            )
        )

    ranking = tuple(
        item.candidate_id
        for item in sorted(
            outcomes,
            key=lambda o: (
                o.scrapped_lots,
                o.total_tardiness_ticks,
                o.makespan_ticks,
                o.wip_at_horizon,
                o.candidate_id,
            ),
        )
    )
    return CounterfactualBatchResult(
        schema_version=COUNTERFACTUAL_EVALUATION_SCHEMA,
        parent_world_id=snapshot.world_id,
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.content_digest,
        common_random_numbers=common_random_numbers,
        outcomes=tuple(outcomes),
        evaluated_candidates=tuple(updated_candidates),
        ranking=ranking,
    )


def apply_counterfactuals_to_plan(
    plan: RecoveryPlan,
    batch: CounterfactualBatchResult,
) -> RecoveryPlan:
    """Return a new :class:`RecoveryPlan` binding counterfactual references onto matching candidates."""
    by_id = {c.candidate_id: c for c in batch.evaluated_candidates}
    if set(by_id) != {c.candidate_id for c in plan.candidate_schedules}:
        raise CounterfactualEvaluationError(
            "counterfactual batch candidates do not match RecoveryPlan candidates"
        )
    updated = tuple(
        cast(Candidate, by_id[c.candidate_id]) for c in plan.candidate_schedules
    )
    return replace(plan, candidate_schedules=updated)
