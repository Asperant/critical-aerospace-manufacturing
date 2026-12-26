"""One validation run: execute on the existing runtime, keep the raw events, check.

A run is never retried. A run that raises, exhausts its budget or breaks an invariant
is kept with its error and raw events.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from manufacturing_simulator.baseline import fifo
from manufacturing_simulator.errors import SimulatorError
from manufacturing_simulator.exposure import ListPublisher
from manufacturing_simulator.kernel import ExecutionRecord, Kernel
from manufacturing_simulator.operations import (
    KINDS,
    FacilityConfig,
    OperationalFacility,
    scenario_config,
)
from manufacturing_simulator.ports import DecisionProvider
from manufacturing_simulator.realism.kpi import (
    KpiReport,
    KpiTraceError,
    parse_events,
    recalculate,
)
from manufacturing_simulator.scenario import ScenarioEngine

HORIZON = 1_000_000
MAX_EVENTS = 100_000

Provider = Callable[[], DecisionProvider]


@dataclass
class World:
    kernel: Kernel
    facility: OperationalFacility
    publisher: ListPublisher


@dataclass(frozen=True)
class RunOutcome:
    seed: int
    config_digest: str
    events_sha256: str
    events: tuple[dict[str, Any], ...]
    kpi: KpiReport | None
    violations: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return self.kpi is not None and not self.violations


def digest(value: object) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("ascii")).hexdigest()


def build(config: FacilityConfig, seed: int, provider: Provider = fifo) -> World:
    publisher = ListPublisher()
    facility = OperationalFacility(config, provider=provider(), publisher=publisher)
    scenario = scenario_config(
        config, seed=seed, horizon=HORIZON, scenario_id="wp-sim-009"
    )
    world = ScenarioEngine(KINDS).initialize(scenario)
    return World(Kernel(world, facility.handlers()), facility, publisher)


def drive(
    kernel: Kernel,
    finished: Callable[[], bool],
    *,
    until: int = HORIZON,
    max_events: int = MAX_EVENTS,
) -> None:
    """Step until ``finished``; stochastic failures re-arm, so a queue never drains."""
    for _ in range(max_events):
        if finished():
            return
        event = kernel.world.queue.peek()
        if event is None or event.time > until:
            return
        kernel.step()
    raise SimulatorError(f"event budget {max_events} exhausted")


def documents(publisher: ListPublisher) -> tuple[dict[str, Any], ...]:
    return tuple(event.to_document() for event in publisher.events)


def all_completed(publisher: ListPublisher, lots: int) -> Callable[[], bool]:
    seen = {"index": 0, "done": 0}

    def finished() -> bool:
        events = publisher.events
        while seen["index"] < len(events):
            if events[seen["index"]].kind in {"LOT_COMPLETED", "LOT_SCRAPPED"}:
                seen["done"] += 1
            seen["index"] += 1
        return seen["done"] >= lots

    return finished


def expected_visits(config: FacilityConfig) -> dict[str, tuple[str, ...]]:
    """Visit order of each lot without rework, read from the declared routes only."""
    routes = {r.route_id: tuple(v.visit_id for v in r.visits) for r in config.routes}
    return {lot.lot_id: routes[lot.route_id] for lot in config.lots}


def check(
    config: FacilityConfig,
    kpi: KpiReport,
    facility: OperationalFacility | None,
) -> tuple[str, ...]:
    """Zero-tolerance conservation and precedence checks."""
    found: list[str] = []
    if kpi.released != kpi.completed + kpi.scrapped + kpi.in_system:
        found.append("LOT_CONSERVATION")
    if kpi.released != len(config.lots) or kpi.completed != len(config.lots):
        found.append("NOT_ALL_LOTS_COMPLETED")
    # Empty start and empty end: the WIP integral equals the summed cycle times.
    # This is a sample-path identity, not a steady-state Little's Law validation.
    cycle = sum(lot.cycle_time or 0 for lot in kpi.lots)
    if kpi.in_system == 0 and round(kpi.mean_wip * kpi.end) != cycle:
        found.append("WIP_CYCLE_TIME_IDENTITY")
    if any(not 0 <= m.utilization <= m.availability <= 1 for m in kpi.machines):
        found.append("CAPACITY_BOUND")
    planned = expected_visits(config)
    for lot in kpi.lots:
        if (
            lot.completed_at is not None
            and lot.rework_count == 0
            and lot.completed_visits != planned.get(lot.lot_id)
        ):
            found.append(f"ROUTE_PRECEDENCE:{lot.lot_id}")
    if facility is not None:
        internal = sorted(
            (report.lot_id, e.equipment_id, e.visit_id, e.started_at, e.ended_at or -1)
            for report in facility.lot_reports()
            for e in report.executions
        )
        independent = sorted(
            (e.lot_id, e.machine_id, e.visit_id, e.started_at, e.ended_at or -1)
            for e in kpi.executions
        )
        if internal != independent:
            found.append("INTERNAL_INDEPENDENT_MISMATCH")
    return tuple(found)


def evaluate(
    config: FacilityConfig,
    seed: int,
    events: tuple[dict[str, Any], ...],
    facility: OperationalFacility | None,
    error: str | None = None,
) -> RunOutcome:
    """Recalculate and check one trace; failures are recorded, never dropped."""
    violations: list[str] = [] if error is None else [f"RUN_FAILED:{error}"]
    kpi: KpiReport | None = None
    try:
        parsed = parse_events(events)
        finished = [e.time for e in parsed if e.kind == "LOT_COMPLETED"]
        end = max(finished, default=max((e.time for e in parsed), default=0))
        kpi = recalculate(
            events,
            machine_ids=[e.equipment_id for e in config.equipment],
            due_at={lot.lot_id: lot.due_at for lot in config.lots},
            end=end,
        )
        violations.extend(check(config, kpi, facility))
    except KpiTraceError as exc:
        violations.append(f"TRACE_INVALID:{exc}")
    return RunOutcome(
        seed, config.digest(), digest(events), events, kpi, tuple(violations)
    )


def execute(
    config: FacilityConfig,
    seed: int,
    provider: Provider = fifo,
    *,
    max_events: int = MAX_EVENTS,
) -> RunOutcome:
    world = build(config, seed, provider)
    error: str | None = None
    try:
        drive(
            world.kernel,
            all_completed(world.publisher, len(config.lots)),
            max_events=max_events,
        )
    except SimulatorError as exc:
        error = f"{type(exc).__name__}: {exc}"
    return evaluate(config, seed, documents(world.publisher), world.facility, error)


def record_keys(records: tuple[ExecutionRecord, ...]) -> list[tuple[Any, ...]]:
    return [(r.time, r.sequence, r.kind, r.payload, r.outcome.value) for r in records]
