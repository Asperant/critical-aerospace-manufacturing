"""Opt-in raw scheduler measurement harness (WP-SCH-005; NFR-CAP-006/007).

``measure`` runs caller-supplied scheduling instances through one initial scheduling
decision each (``replan`` with no baseline, so with its decision budget and fallback)
and returns one JSON-ready record. It composes no workload, stores nothing and judges
no threshold. The record is raw: the SP-STRESS composition and the scheduler
measurement profile are not frozen, the environment is the operator's statement, and a
candidate is the Scheduler's own answer, not ScheduleValidator feasibility.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import time
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from manufacturing_scheduler.cpsat import SOLVER_VERSION
from manufacturing_scheduler.cpsat_problem import SchedulingProblem
from manufacturing_scheduler.errors import InvalidProblemError
from manufacturing_scheduler.replanning import (
    Observation,
    Progress,
    ProgressState,
    ReplanPolicy,
    ReplanResult,
    replan,
)
from manufacturing_scheduler.validation import require_int, require_text

RECORD_CLASS = "RAW_UNACCEPTED"
MAX_REPEATS = 1_000


class ScaleProfile(StrEnum):
    SP_NORMAL = "SP-NORMAL"
    SP_STRESS = "SP-STRESS"


#: (eligible lots, relevant tools) ceilings of docs/01 SP-NORMAL and SP-STRESS.
CEILINGS = {ScaleProfile.SP_NORMAL: (100, 50), ScaleProfile.SP_STRESS: (250, 100)}


@dataclass(frozen=True, slots=True)
class Instance:
    instance_id: str
    problem: SchedulingProblem

    def __post_init__(self) -> None:
        require_text(self.instance_id, "instance_id", error=InvalidProblemError)
        if not isinstance(self.problem, SchedulingProblem):
            raise InvalidProblemError("an instance needs a SchedulingProblem")


def _composition(problem: SchedulingProblem) -> dict[str, Any]:
    """Held lots are not eligible; a tool is relevant if an eligible lot can use it."""
    eligible = [job for job in problem.jobs if not job.held]
    relevant = {
        machine_id
        for job in eligible
        for op in job.operations
        for machine_id in op.eligible_machine_ids
    }
    return {
        "lots": len(problem.jobs),
        "eligible_lots": len(eligible),
        "machines": len(problem.machines),
        "relevant_tools": len(relevant),
        "operations": sum(len(job.operations) for job in problem.jobs),
        "unavailability_windows": sum(len(m.unavailable) for m in problem.machines),
    }


def _sorted_set(value: object) -> list[Any]:
    if isinstance(value, frozenset):
        return sorted(value)
    raise InvalidProblemError(f"cannot record a {type(value).__name__}")


def _canonical(value: object) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=_sorted_set,
        allow_nan=False,
    )


def _package_digest(package: Path) -> str:
    """SHA-256 over the sorted relative path and bytes of every Python source."""
    sources = {p.relative_to(package).as_posix(): p for p in package.rglob("*.py")}
    digest = hashlib.sha256()
    for name in sorted(sources):
        content = sources[name].read_bytes()
        # Lengths frame each entry, so bytes cannot move between names and files.
        digest.update(f"{len(name.encode())}:{name}{len(content)}:".encode())
        digest.update(content)
    return digest.hexdigest()


def _source_revision() -> dict[str, Any]:
    """The checkout's commit and the package's source digest, read at run time.

    The digest is of the files on disk, so it also tells apart two uncommitted
    states of one commit.
    """
    folder = Path(__file__).resolve().parent

    def git(*args: str) -> str:
        command = ["git", "--no-optional-locks", "-C", str(folder), *args]
        done = subprocess.run(command, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    try:
        # An installed copy inside some other repository must not borrow its commit.
        git("ls-files", "--error-unmatch", "cpsat.py")
        return {
            "commit": git("rev-parse", "HEAD"),
            "uncommitted_changes": bool(git("status", "--porcelain")),
            "package_sha256": _package_digest(folder),
        }
    except (OSError, subprocess.CalledProcessError) as error:
        raise InvalidProblemError("source revision is unavailable") from error


def _observation(instance: Instance) -> Observation:
    """The instance as unstarted work at tick 0; rejects ids ``replan`` would."""
    return Observation(
        "measurement",
        instance.instance_id,
        0,
        instance.problem,
        tuple(
            Progress(j.job_id, j.operations[0].operation_id, ProgressState.NOT_STARTED)
            for j in instance.problem.jobs
        ),
    )


def _tardiness(problem: SchedulingProblem, result: ReplanResult) -> int | None:
    """Total tardiness of the planned jobs, comparable across solver and fallback."""
    if not result.placements:
        return None
    ends = {(p.job_id, p.operation_id): p.end_tick for p in result.placements}
    return sum(
        max(0, ends[key] - job.due_tick)
        for job in problem.jobs
        if (key := (job.job_id, job.operations[-1].operation_id)) in ends
    )


def _observe(observation: Observation, policy: ReplanPolicy) -> dict[str, Any]:
    started = time.monotonic_ns()
    result = replan(observation, None, (), policy)
    elapsed = time.monotonic_ns() - started
    if not result.feasible:
        outcome = "NO_PLAN"
    elif not result.placements:
        outcome = "NOTHING_PLANNED"
    elif result.fallback:
        outcome = "FALLBACK_CANDIDATE"
    else:
        outcome = "SOLVER_CANDIDATE"
    solved, fallback = result.solve, result.fallback
    return {
        "instance_id": observation.state_revision,
        "wall_time_ms": elapsed / 1_000_000,
        "action": result.action,
        "outcome": outcome,
        "candidate": [asdict(placement) for placement in result.placements],
        "candidate_feasible": result.feasible and bool(result.placements),
        "reasons": list(result.reasons),
        "deferred_jobs": len(result.deferred_job_ids),
        "decision_budget_seconds": result.decision_budget_seconds,
        "solver_status": solved and solved.status,
        "solver_detail": solved and solved.detail,
        "infeasibility_reason": solved and solved.infeasibility_reason,
        "solver_objective": solved and solved.objective,
        "solver_objective_ticks": solved and solved.objective_ticks,
        "solver_bound_ticks": solved and solved.bound_ticks,
        "fallback_status": fallback and fallback.status,
        "fallback_reason": fallback and fallback.reason,
        "total_tardiness_ticks": _tardiness(observation.problem, result),
    }


def measure(
    instances: tuple[Instance, ...],
    policy: ReplanPolicy,
    *,
    scale: ScaleProfile,
    repeats: int,
    environment: Mapping[str, str],
) -> dict[str, Any]:
    """Run every instance ``repeats`` times, in order, and record each run.

    All inputs are checked against ``scale`` before the first solve.
    """
    if not isinstance(scale, ScaleProfile) or not isinstance(policy, ReplanPolicy):
        raise InvalidProblemError("a ScaleProfile and a ReplanPolicy are required")
    require_int(
        repeats,
        "repeats",
        minimum=1,
        maximum=MAX_REPEATS,
        error=InvalidProblemError,
    )
    if not isinstance(environment, Mapping) or not environment:
        raise InvalidProblemError("environment must be a non-empty mapping")
    for name, value in environment.items():
        require_text(name, "environment key", error=InvalidProblemError)
        require_text(value, f"environment[{name}]", error=InvalidProblemError)
    if (
        not isinstance(instances, tuple)
        or not instances
        or not all(isinstance(item, Instance) for item in instances)
    ):
        raise InvalidProblemError("instances must be a non-empty tuple of Instance")
    if len({item.instance_id for item in instances}) != len(instances):
        raise InvalidProblemError("instance ids must be unique")
    max_lots, max_tools = CEILINGS[scale]
    compositions = {i.instance_id: _composition(i.problem) for i in instances}
    for instance_id, found in compositions.items():
        if found["eligible_lots"] > max_lots or found["relevant_tools"] > max_tools:
            raise InvalidProblemError(f"{instance_id} exceeds the {scale} ceilings")
    observations = [_observation(item) for item in instances]

    inputs = _canonical(
        {"policy": asdict(policy), "instances": [asdict(i) for i in instances]}
    )
    source = _source_revision()
    runs = [_observe(o, policy) for o in observations for _ in range(repeats)]
    outcomes = Counter(run["outcome"] for run in runs)
    record = {
        "record_class": RECORD_CLASS,
        "independent_validation": "NOT_RUN",
        "scale_profile": scale,
        "source": source,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "solver_version": SOLVER_VERSION,
        "seed": policy.solver.random_seed,
        "operator_environment": dict(environment),
        "repeats": repeats,
        "input_sha256": hashlib.sha256(inputs.encode()).hexdigest(),
        "input": json.loads(inputs),
        "compositions": compositions,
        "runs": runs,
        "counts": {
            "runs": len(runs),
            "outcomes": dict(outcomes),
            "no_plan": outcomes["NO_PLAN"],
            "fallback": sum(run["fallback_status"] is not None for run in runs),
        },
    }
    # Round trip so the caller gets plain JSON types, not enums.
    return json.loads(_canonical(record))
