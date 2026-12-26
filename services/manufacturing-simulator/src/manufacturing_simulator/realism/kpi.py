"""IndependentKPIRecalculator: KPIs from raw operational events only (WP-SIM-009).

This module imports nothing from the operational model. Its input is the exposed
event documents (``kind``, ``time``, ``attributes``), so stored raw artifacts can be
recalculated without the simulator that produced them. An impossible trace raises
:class:`KpiTraceError`; it is never repaired.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

Interval = tuple[int, int]


class KpiTraceError(ValueError):
    """The raw events cannot describe a legal run."""


@dataclass(frozen=True)
class Execution:
    lot_id: str
    machine_id: str
    visit_id: str
    started_at: int
    ended_at: int | None


@dataclass(frozen=True)
class LotKpi:
    lot_id: str
    released_at: int
    completed_at: int | None
    scrapped_at: int | None
    queue_time: int
    completed_visits: tuple[str, ...]
    rework_count: int
    tardiness: int | None

    @property
    def cycle_time(self) -> int | None:
        done = self.completed_at
        return None if done is None else done - self.released_at


@dataclass(frozen=True)
class MachineKpi:
    machine_id: str
    busy_time: int
    downtime: int
    utilization: float
    availability: float


@dataclass(frozen=True)
class KpiReport:
    """Observation window ``[0, end]``, cold start, every released lot."""

    end: int
    lots: tuple[LotKpi, ...]
    machines: tuple[MachineKpi, ...]
    executions: tuple[Execution, ...]
    released: int
    completed: int
    scrapped: int
    in_system: int
    throughput: float
    mean_wip: float
    peak_wip: int
    wip_steps: tuple[tuple[int, int], ...]
    inspection_failures: int
    reworks: int

    def mean_wip_between(self, start: int, stop: int) -> float:
        """Time-average WIP over ``[start, stop)``."""
        if not 0 <= start < stop:
            raise KpiTraceError("a WIP window needs 0 <= start < stop")
        area, level, last = 0, 0, start
        for time, value in self.wip_steps:
            if time >= stop:
                break
            if time > last:
                area += level * (time - last)
                last = time
            level = value
        return (area + level * (stop - last)) / (stop - start)

    def mean_cycle_time(self) -> float:
        values = [t for lot in self.lots if (t := lot.cycle_time) is not None]
        if not values:
            raise KpiTraceError("no completed lot, so there is no cycle time")
        return sum(values) / len(values)

    def mean_queue_time(self) -> float:
        if not self.lots:
            raise KpiTraceError("no released lot, so there is no queue time")
        return sum(lot.queue_time for lot in self.lots) / len(self.lots)

    def summary(self) -> dict[str, float]:
        values: dict[str, float] = {
            "end": self.end,
            "completed": self.completed,
            "throughput": self.throughput,
            "mean_wip": self.mean_wip,
            "peak_wip": self.peak_wip,
            "mean_utilization": _mean([m.utilization for m in self.machines]),
            "mean_availability": _mean([m.availability for m in self.machines]),
            "downtime": sum(m.downtime for m in self.machines),
            "reworks": self.reworks,
            "tardiness": sum(lot.tardiness or 0 for lot in self.lots),
        }
        times = sorted(t for lot in self.lots if (t := lot.cycle_time) is not None)
        if self.lots:
            values["mean_queue_time"] = self.mean_queue_time()
        if times:
            values["mean_cycle_time"] = _mean(times)
            values["median_cycle_time"] = _quantile(times, 0.5)
            values["p95_cycle_time"] = _quantile(times, 0.95)
        return values


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _quantile(ordered: Sequence[int], fraction: float) -> float:
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _overlap(first: Interval, others: Sequence[Interval]) -> int:
    return sum(max(0, min(first[1], b) - max(first[0], a)) for a, b in others)


@dataclass
class _Lot:
    released_at: int
    queued_at: int | None = None
    queue_time: int = 0
    completed_at: int | None = None
    scrapped_at: int | None = None
    visits: tuple[str, ...] = ()
    reworks: int = 0
    running: tuple[str, str, int] | None = None


# Every kind a trace may carry, with the attributes it must name. Declared here, not
# imported, so the recalculator does not depend on the producer's allow-list.
_MACHINE = ("machine_id",)
_LOT = ("lot_id",)
REQUIRED_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "DISPATCH_ACCEPTED": ("lot_id", "machine_id", "route_step"),
    "DISPATCH_REJECTED": ("reason_code",),
    "DISPATCH_STARTED": ("lot_id", "machine_id", "route_step"),
    "DISPATCH_START_REJECTED": ("lot_id", "machine_id", "reason_code"),
    "LOT_RELEASED": _LOT,
    "LOT_QUEUED": ("lot_id", "route_step"),
    "PROCESS_COMPLETED": ("lot_id", "machine_id", "route_step"),
    "LOT_COMPLETED": _LOT,
    "LOT_SCRAPPED": _LOT,
    "LOT_SCRAP_REJECTED": ("lot_id", "reason_code"),
    "INSPECTION_FAILED": ("lot_id", "route_step"),
    "REWORK_REQUESTED": ("lot_id", "route_step"),
    "REWORK_STARTED": ("lot_id", "directive_id"),
    "REWORK_REJECTED": ("lot_id", "directive_id", "reason_code"),
    "HOLD_PLACED": _LOT,
    "HOLD_RELEASED": _LOT,
    "EQUIPMENT_FAILED": _MACHINE,
    "EQUIPMENT_REPAIRED": _MACHINE,
    "EQUIPMENT_AVAILABLE": _MACHINE,
    "EQUIPMENT_DEGRADED": _MACHINE,
    "MAINTENANCE_STARTED": _MACHINE,
    "MAINTENANCE_COMPLETED": _MACHINE,
    "MAINTENANCE_SKIPPED": _MACHINE,
}


@dataclass(frozen=True)
class RawEvent:
    kind: str
    time: int
    attributes: Mapping[str, str]


def parse_events(events: Sequence[object]) -> tuple[RawEvent, ...]:
    """Validate every raw event; nothing is coerced, defaulted or skipped."""
    parsed: list[RawEvent] = []
    previous = 0
    for index, event in enumerate(events):
        if not isinstance(event, Mapping):
            raise KpiTraceError(f"event {index} is not a mapping")
        document = cast(Mapping[object, object], event)
        missing = [k for k in ("kind", "time", "attributes") if k not in document]
        if missing:
            raise KpiTraceError(f"event {index} lacks {missing}")
        kind, time, raw = document["kind"], document["time"], document["attributes"]
        if not isinstance(kind, str) or kind not in REQUIRED_ATTRIBUTES:
            raise KpiTraceError(f"event {index} has unknown kind {kind!r}")
        if type(time) is not int or time < 0:
            raise KpiTraceError(f"event {index} has invalid time {time!r}")
        if time < previous:
            raise KpiTraceError("event times go backwards")
        previous = time
        if not isinstance(raw, Mapping):
            raise KpiTraceError(f"event {index} attributes are not a mapping")
        attributes: dict[str, str] = {}
        for name, value in cast(Mapping[object, object], raw).items():
            if not isinstance(name, str) or not isinstance(value, str) or not value:
                raise KpiTraceError(f"event {index} has a malformed attribute")
            attributes[name] = value
        absent = [n for n in REQUIRED_ATTRIBUTES[kind] if n not in attributes]
        if absent:
            raise KpiTraceError(f"event {index} {kind} lacks attributes {absent}")
        parsed.append(RawEvent(kind, time, attributes))
    return tuple(parsed)


def recalculate(
    events: Sequence[object],
    *,
    machine_ids: Sequence[str],
    due_at: Mapping[str, int],
    end: int,
) -> KpiReport:
    """Recalculate every KPI of one run over ``[0, end]`` from its event documents."""
    if end <= 0:
        raise KpiTraceError("the observation window must be positive")
    lots: dict[str, _Lot] = {}
    down_since: dict[str, int] = {}
    down: dict[str, list[Interval]] = {name: [] for name in machine_ids}
    occupied: dict[str, str] = {}
    runs: list[tuple[str, str, str, int, int]] = []  # stop -1: still running
    steps: list[tuple[int, int]] = []
    wip = failures = 0

    def lot_of(attributes: Mapping[str, str]) -> tuple[str, _Lot]:
        name = attributes["lot_id"]
        if name not in lots:
            raise KpiTraceError(f"event for unreleased lot {name}")
        state = lots[name]
        if state.completed_at is not None or state.scrapped_at is not None:
            raise KpiTraceError(f"event for finished lot {name}")
        return name, state

    def machine_of(attributes: Mapping[str, str]) -> str:
        name = attributes["machine_id"]
        if name not in down:
            raise KpiTraceError(f"unknown machine {name}")
        return name

    for event in parse_events(events):
        kind, time, attributes = event.kind, event.time, event.attributes
        if time > end:
            break
        if kind == "LOT_RELEASED":
            name = attributes["lot_id"]
            if name in lots:
                raise KpiTraceError(f"lot {name} released twice")
            lots[name] = _Lot(time)
            wip += 1
            steps.append((time, wip))
        elif kind == "LOT_QUEUED":
            _, lot = lot_of(attributes)
            lot.queued_at = time
        elif kind == "DISPATCH_STARTED":
            name, lot = lot_of(attributes)
            machine = machine_of(attributes)
            if lot.queued_at is None or lot.running is not None:
                raise KpiTraceError(f"lot {name} started without being queued")
            if machine in occupied or machine in down_since:
                raise KpiTraceError(f"machine {machine} capacity exceeded")
            lot.queue_time += time - lot.queued_at
            lot.queued_at = None
            lot.running = (machine, attributes["route_step"], time)
            occupied[machine] = name
        elif kind == "PROCESS_COMPLETED":
            name, lot = lot_of(attributes)
            machine = machine_of(attributes)
            if lot.running is None or lot.running[0] != machine:
                raise KpiTraceError(f"lot {name} completed without a start")
            if lot.running[1] != attributes["route_step"]:
                raise KpiTraceError(f"lot {name} completed another visit")
            if machine in down_since:
                raise KpiTraceError(f"machine {machine} completed while down")
            runs.append((name, machine, lot.running[1], lot.running[2], time))
            lot.visits = (*lot.visits, lot.running[1])
            lot.running = None
            del occupied[machine]
        elif kind in {"LOT_COMPLETED", "LOT_SCRAPPED"}:
            name, lot = lot_of(attributes)
            if lot.running is not None:
                raise KpiTraceError(f"lot {name} finished while processing")
            if kind == "LOT_COMPLETED":
                lot.completed_at = time
            else:
                if lot.queued_at is not None:
                    lot.queue_time += time - lot.queued_at
                lot.scrapped_at = time
            lot.queued_at = None
            wip -= 1
            steps.append((time, wip))
        elif kind in {"EQUIPMENT_FAILED", "MAINTENANCE_STARTED"}:
            machine = machine_of(attributes)
            # A scheduled failure may hit a machine still in qualification: the
            # downtime it is already in simply continues.
            if machine in down_since and kind == "MAINTENANCE_STARTED":
                raise KpiTraceError(f"machine {machine} is already down")
            down_since.setdefault(machine, time)
        elif kind in {"EQUIPMENT_REPAIRED", "MAINTENANCE_COMPLETED"}:
            machine = machine_of(attributes)
            if machine not in down_since:
                raise KpiTraceError(f"machine {machine} returned without being down")
            down[machine].append((down_since.pop(machine), time))
        elif kind == "REWORK_STARTED":
            _, lot = lot_of(attributes)
            lot.reworks += 1
        elif kind == "INSPECTION_FAILED":
            failures += 1

    for machine, since in down_since.items():
        down[machine].append((since, end))
    for name, lot in lots.items():
        if lot.queued_at is not None:
            lot.queue_time += end - lot.queued_at
        if lot.running is not None:
            runs.append((name, lot.running[0], lot.running[1], lot.running[2], -1))

    machines: list[MachineKpi] = []
    for machine in sorted(down):
        busy = 0
        for _, used, _, start, stop in runs:
            if used == machine:
                interval = (start, end if stop == -1 else stop)
                busy += interval[1] - interval[0] - _overlap(interval, down[machine])
        lost = sum(b - a for a, b in down[machine])
        machines.append(MachineKpi(machine, busy, lost, busy / end, (end - lost) / end))

    rows = tuple(
        LotKpi(
            name,
            lot.released_at,
            lot.completed_at,
            lot.scrapped_at,
            lot.queue_time,
            lot.visits,
            lot.reworks,
            None
            if lot.completed_at is None or name not in due_at
            else max(0, lot.completed_at - due_at[name]),
        )
        for name, lot in sorted(lots.items())
    )
    completed = sum(1 for row in rows if row.completed_at is not None)
    scrapped = sum(1 for row in rows if row.scrapped_at is not None)
    area, level, last = 0, 0, 0
    for time, value in steps:
        area += level * (time - last)
        level, last = value, time
    area += level * (end - last)
    return KpiReport(
        end=end,
        lots=rows,
        machines=tuple(machines),
        executions=tuple(
            Execution(a, b, c, d, None if e == -1 else e) for a, b, c, d, e in runs
        ),
        released=len(rows),
        completed=completed,
        scrapped=scrapped,
        in_system=wip,
        throughput=completed / end,
        mean_wip=area / end,
        peak_wip=max((value for _, value in steps), default=0),
        wip_steps=tuple(steps),
        inspection_failures=failures,
        reworks=sum(row.rework_count for row in rows),
    )
