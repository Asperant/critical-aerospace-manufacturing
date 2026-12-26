"""V-MICRO-01..06 and RV-01..15: declared inputs and expected relationships.

Everything numeric here is a modelling input chosen before any run, classed
ABSTRACT_NORMALIZED or EXPERIMENTAL_CONTROL: ticks have no physical unit and no
value is taken from, or compared with, a real factory or a publication.

Microcase expected values are hand-derived constants. A processing mean of one tick
(and an MTTR of one tick) always draws exactly one tick in the model, so those
timelines are exact.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from manufacturing_simulator.baseline import edd, fifo
from manufacturing_simulator.operations import (
    EquipmentSpec,
    FacilityConfig,
    FailureSpec,
    HoldSpec,
    LotSpec,
    MaintenanceSpec,
    ReworkDirectiveSpec,
    RouteSpec,
    VisitSpec,
)
from manufacturing_simulator.realism.kpi import KpiReport
from manufacturing_simulator.realism.runner import Provider

WORLD = "SYNTHETIC-REALISM-WORLD"
Metric = Callable[[KpiReport], float]


# ------------------------------------------------------------------ microcases


def _unit_route(*visits: tuple[str, str, tuple[str, ...]]) -> RouteSpec:
    return RouteSpec("R", "r1", tuple(VisitSpec(v, c, m, 1) for v, c, m in visits))


def _unit_config(
    machines: tuple[str, ...], lots: int, *, release_at: int = 0
) -> FacilityConfig:
    return FacilityConfig(
        world_id=WORLD,
        equipment=tuple(EquipmentSpec(m, ("MILL",)) for m in machines),
        routes=(_unit_route(("V1", "MILL", machines)),),
        lots=tuple(
            LotSpec(f"L{n}", f"O{n}", "R", release_at=release_at)
            for n in range(1, lots + 1)
        ),
    )


def _micro_reentrant() -> FacilityConfig:
    return FacilityConfig(
        world_id=WORLD,
        equipment=(EquipmentSpec("M1", ("MILL",)), EquipmentSpec("H1", ("HEAT",))),
        routes=(
            _unit_route(
                ("V1", "MILL", ("M1",)),
                ("V2", "HEAT", ("H1",)),
                ("V3", "MILL", ("M1",)),
            ),
        ),
        lots=(LotSpec("L1", "O1", "R"),),
    )


def _micro_failure() -> FacilityConfig:
    """Failure at tick 0, before the first dispatch: 1 tick repair + 9 qualification."""
    base = _unit_config(("M1",), 3)
    return replace(
        base,
        equipment=(EquipmentSpec("M1", ("MILL",), mttr=1, qualification=9),),
        failures=(FailureSpec("M1", 0),),
    )


def _micro_rework(*, rework: bool) -> FacilityConfig:
    """Maintenance on M1 (ticks 1..11) keeps the lot queued at V3; directive at 5."""
    route = RouteSpec(
        "R",
        "r1",
        (
            VisitSpec("V1", "MILL", ("M1",), 1),
            VisitSpec("V2", "INSPECT", ("INS1",), 1, True, 1000),
            VisitSpec("V3", "MILL", ("M1",), 1),
        ),
    )
    directive = ReworkDirectiveSpec("D1", "L1", 5, "V2", "V2", "RW")
    return FacilityConfig(
        world_id=WORLD,
        equipment=(
            EquipmentSpec("M1", ("MILL",)),
            EquipmentSpec("INS1", ("INSPECT",)),
        ),
        routes=(route,),
        lots=(LotSpec("L1", "O1", "R"),),
        maintenance=(MaintenanceSpec("M1", 1, 10),),
        reworks=(directive,) if rework else (),
        rework_routes=(RouteSpec("RW", "rw1", (VisitSpec("W1", "MILL", ("M1",), 1),)),)
        if rework
        else (),
    )


@dataclass(frozen=True)
class MicroCase:
    case_id: str
    title: str
    config: FacilityConfig
    completions: Mapping[str, int]
    queue_times: Mapping[str, int]
    visits: Mapping[str, tuple[str, ...]]
    busy: Mapping[str, int]
    downtime: Mapping[str, int]
    mean_wip: float


MICRO_CASES: tuple[MicroCase, ...] = (
    MicroCase(
        "V-MICRO-01",
        "Single tool, single lot",
        _unit_config(("M1",), 1, release_at=5),
        {"L1": 6},
        {"L1": 0},
        {"L1": ("V1",)},
        {"M1": 1},
        {"M1": 0},
        1 / 6,
    ),
    MicroCase(
        "V-MICRO-02",
        "Single tool, multiple lots",
        _unit_config(("M1",), 3),
        {"L1": 1, "L2": 2, "L3": 3},
        {"L1": 0, "L2": 1, "L3": 2},
        {"L1": ("V1",), "L2": ("V1",), "L3": ("V1",)},
        {"M1": 3},
        {"M1": 0},
        2.0,
    ),
    MicroCase(
        "V-MICRO-03",
        "Parallel identical tools",
        _unit_config(("M1", "M2"), 4),
        {"L1": 1, "L2": 1, "L3": 2, "L4": 2},
        {"L1": 0, "L2": 0, "L3": 1, "L4": 1},
        {f"L{n}": ("V1",) for n in range(1, 5)},
        {"M1": 2, "M2": 2},
        {"M1": 0, "M2": 0},
        3.0,
    ),
    MicroCase(
        "V-MICRO-04",
        "Re-entrant route",
        _micro_reentrant(),
        {"L1": 3},
        {"L1": 0},
        {"L1": ("V1", "V2", "V3")},
        {"M1": 2, "H1": 1},
        {"M1": 0, "H1": 0},
        1.0,
    ),
    MicroCase(
        "V-MICRO-05",
        "Deterministic failure window",
        _micro_failure(),
        {"L1": 11, "L2": 12, "L3": 13},
        {"L1": 10, "L2": 11, "L3": 12},
        {"L1": ("V1",), "L2": ("V1",), "L3": ("V1",)},
        {"M1": 3},
        {"M1": 10},
        36 / 13,
    ),
    MicroCase(
        "V-MICRO-06",
        "Inspection and rework",
        _micro_rework(rework=True),
        {"L1": 14},
        # V3 waits from 2; the rework tail restarts at W1 when M1 returns at 11.
        {"L1": 9},
        {"L1": ("V1", "V2", "W1", "V2", "V3")},
        {"M1": 3, "INS1": 2},
        {"M1": 10, "INS1": 0},
        1.0,
    ),
)


# ------------------------------------------------------------------ realism cases

_MILLS = ("M1", "M2")


def facility(
    releases: tuple[int, ...],
    *,
    mills: tuple[str, ...] = _MILLS,
    inspectors: tuple[str, ...] = ("I1",),
    mtbf: int | None = None,
    degrade_after: int | None = None,
    maintenance: tuple[MaintenanceSpec, ...] = (),
    product_b_every: int = 0,
) -> FacilityConfig:
    """MILL(20) -> INSPECT(10) -> MILL(20), optionally mixed with MILL(20) -> INSPECT."""
    route_a = RouteSpec(
        "ROUTE-A",
        "a1",
        (
            VisitSpec("MILL-1", "MILL", mills, 20),
            VisitSpec("INSPECT-1", "INSPECT", inspectors, 10, True),
            VisitSpec("MILL-2", "MILL", mills, 20),
        ),
    )
    route_b = RouteSpec(
        "ROUTE-B",
        "b1",
        (
            VisitSpec("B-MILL", "MILL", mills, 20),
            VisitSpec("B-INSPECT", "INSPECT", inspectors, 10, True),
        ),
    )
    lots = tuple(
        LotSpec(
            f"L{n:03d}",
            f"O{n:03d}",
            "ROUTE-B" if product_b_every and n % product_b_every == 0 else "ROUTE-A",
            release_at=at,
        )
        for n, at in enumerate(releases, 1)
    )
    return FacilityConfig(
        world_id=WORLD,
        equipment=(
            *(
                EquipmentSpec(
                    m, ("MILL",), mtbf=mtbf, mttr=30, degrade_after=degrade_after
                )
                for m in mills
            ),
            *(EquipmentSpec(i, ("INSPECT",)) for i in inspectors),
        ),
        routes=(route_a, route_b),
        lots=lots,
        maintenance=maintenance,
    )


def spaced(interval: int, count: int = 40) -> tuple[int, ...]:
    return tuple(interval * n for n in range(count))


def bursts(interval: int, size: int, count: int = 40) -> tuple[int, ...]:
    """Same mean release rate as ``spaced``, delivered ``size`` lots at a time."""
    return tuple(interval * size * (n // size) for n in range(count))


def _reworked(*, directives: bool) -> FacilityConfig:
    """Lots 1 and 2 are held in queue after MILL-1, so the directive is between steps."""
    base = facility(tuple(0 for _ in range(10)))
    held = ("L001", "L002")
    return replace(
        base,
        holds=tuple(HoldSpec(lot, 1, 201) for lot in held),
        reworks=tuple(
            ReworkDirectiveSpec(f"D-{lot}", lot, 200, "MILL-1", "INSPECT-1", "REWORK-A")
            for lot in held
        )
        if directives
        else (),
        rework_routes=(
            RouteSpec("REWORK-A", "rw1", (VisitSpec("W1", "MILL", _MILLS, 15),)),
        )
        if directives
        else (),
    )


def _dispatch_case() -> FacilityConfig:
    """Four unit jobs on one tool, due in reverse of their ids: EDD dominates FIFO."""
    base = _unit_config(("M1",), 4)
    lots = tuple(replace(lot, due_at=5 - n) for n, lot in enumerate(base.lots, 1))
    return replace(base, lots=lots)


def _due_reversed(config: FacilityConfig) -> FacilityConfig:
    """Due dates opposite to release order, so EDD and FIFO can choose differently."""
    count = len(config.lots)
    return replace(
        config,
        lots=tuple(
            replace(lot, due_at=1000 + 20 * (count - n))
            for n, lot in enumerate(config.lots)
        ),
    )


def _service_windows() -> tuple[MaintenanceSpec, ...]:
    return tuple(
        MaintenanceSpec(machine, start + offset, 20)
        for start in range(200, 3000, 200)
        for offset, machine in ((0, "M1"), (100, "M2"))
    )


def _cycle(k: KpiReport) -> float:
    return k.mean_cycle_time()


def _queue(k: KpiReport) -> float:
    return k.mean_queue_time()


def _availability(k: KpiReport) -> float:
    return sum(m.availability for m in k.machines) / len(k.machines)


def _processing(k: KpiReport) -> float:
    done = [e for e in k.executions if e.ended_at is not None]
    return sum((e.ended_at or 0) - e.started_at for e in done) / len(done)


def _work(k: KpiReport) -> float:
    return sum(m.busy_time for m in k.machines)


def _product_a_queue(k: KpiReport) -> float:
    rows = [lot for lot in k.lots if "MILL-2" in lot.completed_visits]
    return sum(lot.queue_time for lot in rows) / len(rows)


def _window(start: int, stop: int) -> Metric:
    return lambda k: k.mean_wip_between(start, stop)


@dataclass(frozen=True)
class Relation:
    """``value(high) - value(low)`` must be positive across paired seeds."""

    name: str
    high: tuple[str, Metric]
    low: tuple[str, Metric]


@dataclass(frozen=True)
class RealismCase:
    case_id: str
    title: str
    dimensions: tuple[str, ...]
    arms: Mapping[str, FacilityConfig]
    relations: tuple[Relation, ...] = ()
    providers: Mapping[str, Provider] | None = None
    stochastic: bool = True
    hard: Callable[[Mapping[str, KpiReport]], tuple[str, ...]] | None = None
    limitations: tuple[str, ...] = ()
    unsupported: str | None = None

    def provider(self, arm: str) -> Provider:
        return (self.providers or {}).get(arm, fifo)


def _no_queue(kpis: Mapping[str, KpiReport]) -> tuple[str, ...]:
    low = kpis["low"]
    if any(lot.queue_time for lot in low.lots) or low.peak_wip > 1:
        return ("LOW_LOAD_QUEUED",)
    return ()


def _reentrant(kpis: Mapping[str, KpiReport]) -> tuple[str, ...]:
    wanted = ("MILL-1", "INSPECT-1", "MILL-2")
    if any(lot.completed_visits != wanted for lot in kpis["nominal"].lots):
        return ("REENTRANT_TRACE_MISSING",)
    return ()


def _rework_work(kpis: Mapping[str, KpiReport]) -> tuple[str, ...]:
    control, rework = kpis["control"], kpis["rework"]
    found: list[str] = []
    if rework.reworks != 2 or control.reworks != 0:
        found.append("REWORK_NOT_EXECUTED")
    if len(rework.executions) != len(control.executions) + 2:
        found.append("REWORK_ADDED_NO_ROUTE_WORK")
    return tuple(found)


def _dominance(kpis: Mapping[str, KpiReport]) -> tuple[str, ...]:
    totals = {
        arm: sum(lot.tardiness or 0 for lot in kpi.lots) for arm, kpi in kpis.items()
    }
    if totals != {"fifo": 4, "edd": 0}:
        return (f"DOMINANCE_NOT_RECOVERED:{totals}",)
    return ()


REALISM_CASES: tuple[RealismCase, ...] = (
    RealismCase(
        "RV-01",
        "Deterministic micro flow",
        ("structural", "temporal"),
        {"nominal": _unit_config(("M1", "M2"), 6)},
        stochastic=False,
    ),
    RealismCase(
        "RV-02",
        "Re-entrant route",
        ("routing", "state"),
        {"nominal": facility(spaced(25))},
        hard=_reentrant,
        limitations=("No WorkCenter entity; the trace is lot, visit and equipment.",),
    ),
    RealismCase(
        "RV-03",
        "Low load",
        ("queueing",),
        # Largest possible raw route time is 25 + 12 + 25 ticks, below the interval.
        {"low": facility(spaced(80))},
        hard=_no_queue,
    ),
    RealismCase(
        "RV-04",
        "Near-capacity load",
        ("queueing", "flow"),
        {"low": facility(spaced(80)), "near": facility(spaced(22))},
        (
            Relation("queue time grows", ("near", _queue), ("low", _queue)),
            Relation("cycle time grows", ("near", _cycle), ("low", _cycle)),
        ),
    ),
    RealismCase(
        "RV-05",
        "Sustained overload",
        ("flow", "queueing"),
        {"overload": facility(spaced(10))},
        (
            Relation(
                "WIP grows while releases continue",
                ("overload", _window(195, 390)),
                ("overload", _window(0, 195)),
            ),
        ),
    ),
    RealismCase(
        "RV-06",
        "Increased variability",
        ("variability",),
        {"even": facility(spaced(24)), "bursty": facility(bursts(24, 4))},
        (Relation("queue time grows", ("bursty", _queue), ("even", _queue)),),
        limitations=(
            "Arrival variability only. The model draws processing time uniformly "
            "within 25% of the mean and has no dispersion parameter.",
        ),
    ),
    RealismCase(
        "RV-07",
        "Bottleneck capacity change",
        ("resource", "flow"),
        {
            "base": facility(spaced(18)),
            "more_mills": facility(spaced(18), mills=("M1", "M2", "M3")),
            "more_inspectors": facility(spaced(18), inspectors=("I1", "I2")),
        },
        (
            Relation(
                "relieving the bottleneck lowers cycle time",
                ("base", _cycle),
                ("more_mills", _cycle),
            ),
            Relation(
                "non-bottleneck capacity helps less",
                ("more_inspectors", _cycle),
                ("more_mills", _cycle),
            ),
        ),
    ),
    RealismCase(
        "RV-08",
        "Equipment failure and repair",
        ("failure", "resource"),
        {
            "reliable": facility(spaced(25)),
            "failing": facility(spaced(25), mtbf=200),
        },
        (
            Relation(
                "availability falls",
                ("reliable", _availability),
                ("failing", _availability),
            ),
            Relation("cycle time grows", ("failing", _cycle), ("reliable", _cycle)),
        ),
    ),
    RealismCase(
        "RV-09",
        "Maintenance",
        ("maintenance",),
        {
            "none": facility(spaced(25), degrade_after=10),
            "serviced": facility(
                spaced(25), degrade_after=10, maintenance=_service_windows()
            ),
        },
        (
            Relation(
                "maintenance consumes availability",
                ("none", _availability),
                ("serviced", _availability),
            ),
            Relation(
                "restored health shortens processing",
                ("none", _processing),
                ("serviced", _processing),
            ),
        ),
        limitations=(
            "Maintenance restores health only; failure arrival does not depend "
            "on health, so no failure-risk benefit is modelled.",
        ),
    ),
    RealismCase(
        "RV-10",
        "Inspection and rework",
        ("inspection/rework", "routing"),
        {"control": _reworked(directives=False), "rework": _reworked(directives=True)},
        (Relation("processing work grows", ("rework", _work), ("control", _work)),),
        hard=_rework_work,
        limitations=(
            "Rework runs only from an injected directive; a failed inspection "
            "does not create rework.",
        ),
    ),
    RealismCase(
        "RV-11",
        "Dispatch comparison",
        ("scheduling", "decision"),
        {"fifo": _dispatch_case(), "edd": _dispatch_case()},
        providers={"fifo": fifo, "edd": edd},
        stochastic=False,
        hard=_dominance,
        limitations=(
            "Simulator baselines only; no scheduler-service plan or "
            "ScheduleValidator is exercised.",
        ),
    ),
    RealismCase(
        "RV-12",
        "Snapshot counterfactual fork",
        ("decision", "state"),
        {"parent": _due_reversed(facility(spaced(18)))},
    ),
    RealismCase(
        "RV-13",
        "Product mix change",
        ("resource", "routing"),
        {
            "only_a": facility(spaced(22)),
            "mixed": facility(spaced(22), product_b_every=2),
        },
        (
            Relation(
                "lighter mix shortens product A queueing",
                ("only_a", _product_a_queue),
                ("mixed", _product_a_queue),
            ),
        ),
    ),
    RealismCase(
        "RV-14",
        "Rare excursion",
        ("causal",),
        {},
        unsupported=(
            "Needs an injected latent cause that reaches AI/Vision observations. "
            "The defect draw uses only the inspecting machine's health, so a process "
            "tool cannot cause a later inspection failure, and no Oracle or Vision "
            "observation consumer contract exists for this run. Owner: Batuhan Kaya "
            "(simulator causal model, ground truth) with Selman Özdemir (inspection "
            "observation input)."
        ),
    ),
    RealismCase(
        "RV-15",
        "Recovery dynamics",
        ("failure", "flow"),
        {
            "disrupted": facility(
                spaced(30),
                maintenance=(
                    MaintenanceSpec("M1", 400, 200),
                    MaintenanceSpec("M2", 400, 200),
                ),
            ),
        },
        (
            Relation(
                "backlog builds in the disruption",
                ("disrupted", _window(400, 650)),
                ("disrupted", _window(150, 400)),
            ),
            Relation(
                "backlog drains after it",
                ("disrupted", _window(400, 650)),
                ("disrupted", _window(1000, 1170)),
            ),
        ),
        limitations=("Disruption is a planned outage of both mills, not a failure.",),
    ),
)
