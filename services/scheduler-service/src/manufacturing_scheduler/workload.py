"""Deterministic synthetic scheduling workloads for raw measurement (WP-PERF-006).

``build_workload(config, seed)`` turns an explicit ``WorkloadConfig`` and a seed into
one ``measurement.Instance``. It draws from its own seeded ``PCG64`` stream (the same
generator family and ``SeedSequence`` derivation as ``instances.generate``, with its
own stream ID); no global state, hash seed or clock is involved. Replay guarantees
hold for the pinned NumPy version only.

Every number of the composition is the caller's: nothing is defaulted, so no
SP-NORMAL or SP-STRESS composition is named, chosen or frozen here. The result is a
synthetic development fixture, not the BENCH-PERF-SCH workload, not real factory data
and not feasible by construction: whether the solver finds a plan is what is measured.
Generation only guarantees a well-formed ``SchedulingProblem`` within the profile
ceilings, and an identity (config and problem digests) that replays it exactly.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from manufacturing_scheduler.cpsat_problem import (
    MAX_JOBS,
    MAX_MACHINES,
    MAX_OPERATIONS,
    MAX_TICKS,
    Job,
    Machine,
    Operation,
    SchedulingProblem,
    Window,
)
from manufacturing_scheduler.errors import InvalidProblemError, InvalidSeedError
from manufacturing_scheduler.measurement import CEILINGS, Instance, ScaleProfile
from manufacturing_scheduler.validation import require_int, require_text

GENERATOR_VERSION = "1.0.0"
STREAM_NAME = "scheduler-workload"
STREAM_ID = 2  # instances.generate uses 1
MAX_SEED = 2**63 - 1
PROVENANCE = (
    "SYNTHETIC_DEVELOPMENT_WORKLOAD: not the canonical or frozen BENCH-PERF-SCH "
    "workload, not real factory data"
)


def _int(value: object, name: str, minimum: int, maximum: int) -> int:
    return require_int(
        value, name, minimum=minimum, maximum=maximum, error=InvalidProblemError
    )


@dataclass(frozen=True, slots=True)
class WorkloadConfig:
    """The whole composition. Every value is drawn uniformly in its stated range."""

    scale: ScaleProfile
    lots: int
    held_lots: int
    tools: int
    min_operations: int
    max_operations: int
    min_duration_ticks: int
    max_duration_ticks: int
    min_eligible_tools: int
    max_eligible_tools: int
    horizon_ticks: int
    max_release_ticks: int
    min_due_slack_ticks: int
    max_due_slack_ticks: int
    max_unavailability_windows: int
    tick_unit: str

    def __post_init__(self) -> None:
        if not isinstance(self.scale, ScaleProfile):
            raise InvalidProblemError("scale must be a ScaleProfile")
        max_lots, max_tools = CEILINGS[self.scale]
        _int(self.lots, "lots", 1, MAX_JOBS)
        _int(self.held_lots, "held_lots", 0, self.lots - 1)
        if self.lots - self.held_lots > max_lots:
            raise InvalidProblemError(f"eligible lots exceed the {self.scale} ceiling")
        _int(self.tools, "tools", 1, MAX_MACHINES)
        if self.tools > max_tools:
            raise InvalidProblemError(f"tools exceed the {self.scale} ceiling")
        _int(self.min_operations, "min_operations", 1, MAX_OPERATIONS)
        _int(self.max_operations, "max_operations", self.min_operations, MAX_OPERATIONS)
        if self.lots * self.max_operations > MAX_OPERATIONS:
            raise InvalidProblemError(
                "lots * max_operations exceeds the operation bound"
            )
        _int(self.min_duration_ticks, "min_duration_ticks", 1, MAX_TICKS)
        _int(
            self.max_duration_ticks,
            "max_duration_ticks",
            self.min_duration_ticks,
            MAX_TICKS,
        )
        _int(self.min_eligible_tools, "min_eligible_tools", 1, self.tools)
        _int(
            self.max_eligible_tools,
            "max_eligible_tools",
            self.min_eligible_tools,
            self.tools,
        )
        _int(self.horizon_ticks, "horizon_ticks", 1, MAX_TICKS)
        _int(self.max_release_ticks, "max_release_ticks", 0, MAX_TICKS)
        _int(self.min_due_slack_ticks, "min_due_slack_ticks", 0, MAX_TICKS)
        _int(
            self.max_due_slack_ticks,
            "max_due_slack_ticks",
            self.min_due_slack_ticks,
            MAX_TICKS,
        )
        _int(self.max_unavailability_windows, "max_unavailability_windows", 0, 100)
        require_text(self.tick_unit, "tick_unit", error=InvalidProblemError)
        latest_due = (
            self.max_release_ticks
            + self.max_operations * self.max_duration_ticks
            + self.max_due_slack_ticks
        )
        if latest_due > MAX_TICKS:
            raise InvalidProblemError("a due tick could exceed the tick bound")
        if 2 * self.max_unavailability_windows > self.horizon_ticks + 1:
            raise InvalidProblemError("more windows than the horizon can hold")


@dataclass(frozen=True, slots=True)
class WorkloadMetadata:
    """What a replay and an audit need: exact inputs, recipe and output digest."""

    provenance: str
    generator_version: str
    rng_algorithm: str
    stream_name: str
    seed_derivation: str
    seed: int
    config: WorkloadConfig
    config_sha256: str
    problem_sha256: str


@dataclass(frozen=True, slots=True)
class Workload:
    instance: Instance
    metadata: WorkloadMetadata

    @property
    def workload_id(self) -> str:
        return self.instance.instance_id

    def to_record(self) -> dict[str, Any]:
        """JSON-ready identity of the workload; the problem itself is not repeated."""
        meta = asdict(self.metadata)
        meta["config"]["scale"] = self.metadata.config.scale.value
        return {"workload_id": self.workload_id, **meta}


def _digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _config_digest(config: WorkloadConfig) -> str:
    return _digest({**asdict(config), "scale": config.scale.value})


def verify_workload(workload: Workload) -> None:
    """Reject a workload whose identity does not describe its own problem.

    ``Workload`` is a plain value: its instance can be replaced and its metadata kept.
    Everything a record reports about it is recomputed here from the values that would
    be measured: the config digest, the problem digest, the recipe fields and the
    workload id derived from generator version, seed and config digest. This proves the
    identity is internally consistent, not that the problem is the generator's output.
    """
    if not isinstance(workload, Workload):
        raise InvalidProblemError("a Workload is required")
    meta, instance = workload.metadata, workload.instance
    if not isinstance(meta, WorkloadMetadata) or not isinstance(instance, Instance):
        raise InvalidProblemError("a Workload needs its Instance and metadata")
    if not isinstance(meta.config, WorkloadConfig):
        raise InvalidProblemError("workload config is not a WorkloadConfig")
    recipe = (
        meta.provenance,
        meta.generator_version,
        meta.rng_algorithm,
        meta.stream_name,
        meta.seed_derivation,
    )
    expected = (
        PROVENANCE,
        GENERATOR_VERSION,
        "numpy.random.PCG64",
        STREAM_NAME,
        f"SeedSequence(seed, spawn_key=({STREAM_ID},))",
    )
    if recipe != expected:
        raise InvalidProblemError("workload recipe fields do not match this generator")
    require_int(meta.seed, "seed", minimum=0, maximum=MAX_SEED, error=InvalidSeedError)
    config_sha = _config_digest(meta.config)
    if meta.config_sha256 != config_sha:
        raise InvalidProblemError("workload config digest does not match its config")
    if not isinstance(instance.problem, SchedulingProblem):
        raise InvalidProblemError("workload problem is not a SchedulingProblem")
    if meta.problem_sha256 != _digest(asdict(instance.problem)):
        raise InvalidProblemError("workload problem digest does not match its problem")
    if instance.instance_id != f"WL-{GENERATOR_VERSION}-{meta.seed}-{config_sha[:12]}":
        raise InvalidProblemError("workload id does not match its seed and config")


def _windows(rng: np.random.Generator, config: WorkloadConfig) -> tuple[Window, ...]:
    count = int(rng.integers(0, config.max_unavailability_windows + 1))
    if count == 0:
        return ()
    # Distinct sorted ticks, paired off: each window starts before it ends and
    # windows cannot touch or overlap.
    ticks = sorted(
        int(t) for t in rng.choice(config.horizon_ticks + 1, 2 * count, replace=False)
    )
    return tuple(Window(ticks[i], ticks[i + 1]) for i in range(0, 2 * count, 2))


def build_workload(config: WorkloadConfig, seed: int) -> Workload:
    """Build the workload determined by ``config`` and ``seed`` alone."""
    if not isinstance(config, WorkloadConfig):
        raise InvalidProblemError("config must be a WorkloadConfig")
    require_int(seed, "seed", minimum=0, maximum=MAX_SEED, error=InvalidSeedError)
    rng = np.random.Generator(
        np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(STREAM_ID,)))
    )
    tool_ids = tuple(f"T{n:03d}" for n in range(config.tools))
    machines = tuple(Machine(t, 1, _windows(rng, config)) for t in tool_ids)
    held = {int(n) for n in rng.choice(config.lots, config.held_lots, replace=False)}
    jobs: list[Job] = []
    for index in range(config.lots):
        release = int(rng.integers(0, config.max_release_ticks + 1))
        steps = int(rng.integers(config.min_operations, config.max_operations + 1))
        operations: list[Operation] = []
        for step in range(steps):
            duration = int(
                rng.integers(config.min_duration_ticks, config.max_duration_ticks + 1)
            )
            width = int(
                rng.integers(config.min_eligible_tools, config.max_eligible_tools + 1)
            )
            eligible = sorted(int(n) for n in rng.choice(config.tools, width, False))
            operations.append(
                Operation(
                    f"O{step + 1}", duration, tuple(tool_ids[n] for n in eligible)
                )
            )
        slack = int(
            rng.integers(config.min_due_slack_ticks, config.max_due_slack_ticks + 1)
        )
        due = release + sum(op.duration_ticks for op in operations) + slack
        jobs.append(
            Job(f"L{index + 1:04d}", tuple(operations), release, due, index in held)
        )
    problem = SchedulingProblem(
        config.tick_unit, config.horizon_ticks, machines, tuple(jobs)
    )
    config_sha = _config_digest(config)
    metadata = WorkloadMetadata(
        provenance=PROVENANCE,
        generator_version=GENERATOR_VERSION,
        rng_algorithm="numpy.random.PCG64",
        stream_name=STREAM_NAME,
        seed_derivation=f"SeedSequence(seed, spawn_key=({STREAM_ID},))",
        seed=seed,
        config=config,
        config_sha256=config_sha,
        problem_sha256=_digest(asdict(problem)),
    )
    instance_id = f"WL-{GENERATOR_VERSION}-{seed}-{config_sha[:12]}"
    return Workload(Instance(instance_id, problem), metadata)
