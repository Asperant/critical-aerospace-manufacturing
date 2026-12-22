"""Model-local run identity, revisions and ordering (CHG-145; TEST-SIM-KERNEL)."""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from itertools import pairwise
from typing import Any

import pytest
from manufacturing_simulator import (
    PROVENANCE,
    InvalidConfigurationError,
    InvalidTimeError,
    Kernel,
    ListPublisher,
    OperationalEvent,
    ScenarioEngine,
    SimulatorError,
    TimeUnit,
    fifo,
    replay,
)
from manufacturing_simulator.kernel import ExecutionContext, StepOutcome
from manufacturing_simulator.operations import (
    KINDS,
    PRIMARY_BRANCH,
    EquipmentSpec,
    FacilityConfig,
    FailureSpec,
    HoldSpec,
    MaintenanceSpec,
    ModelObservation,
    ObservationScope,
    ObservedEquipment,
    OperationalFacility,
    PhysicalFacilityView,
    ReworkDirectiveSpec,
    ScrapSpec,
    scenario_config,
)
from manufacturing_simulator.operations.states import Health
from ops_fixtures import config
from test_ops_replay import rich, spec

UNIT = TimeUnit.MICROSECOND
SCOPE = ObservationScope("run-1", PRIMARY_BRANCH)


@dataclass(frozen=True)
class Step:
    kind: str
    observation: ModelObservation
    view: PhysicalFacilityView


def build(
    cfg: FacilityConfig, scope: ObservationScope | None = SCOPE
) -> tuple[Kernel, OperationalFacility, ListPublisher]:
    publisher = ListPublisher()
    facility = OperationalFacility(
        cfg, provider=fifo(), publisher=publisher, observation=scope
    )
    world = ScenarioEngine(KINDS).initialize(scenario_config(cfg, seed=7, horizon=3000))
    return Kernel(world, facility.handlers()), facility, publisher


def view(facility: OperationalFacility, now: int) -> PhysicalFacilityView:
    return facility.physical_view(
        now, simulation_run_id=SCOPE.simulation_run_id, branch_id=SCOPE.branch_id
    )


def trace(cfg: FacilityConfig) -> list[Step]:
    kernel, facility, _ = build(cfg)
    steps = [Step("start", facility.observe(0, UNIT), view(facility, 0))]
    while (result := kernel.step()).outcome is StepOutcome.EXECUTED:
        assert result.record is not None
        now = result.record.time
        steps.append(
            Step(
                result.record.kind,
                facility.observe(now, UNIT),
                view(facility, now),
            )
        )
    return steps


def machine(step: Step, name: str = "M1") -> ObservedEquipment:
    return next(e for e in step.observation.equipment if e.equipment_id == name)


def revision(item: ObservedEquipment) -> int:
    return int(item.local_revision.removeprefix(f"{item.equipment_id}-r"))


def facts(item: Any) -> tuple[Any, ...]:
    """What an observed machine and a viewed machine have in common."""
    return (
        item.equipment_id,
        item.operational_state,
        item.maintenance_activity,
        item.assigned_lot_id,
    )


def mixed() -> FacilityConfig:
    return config(
        lots=4,
        equipment=(
            EquipmentSpec(
                "M1", ("MILL",), qualification=4, degrade_after=1, critical_after=2
            ),
            EquipmentSpec("M2", ("MILL",)),
            EquipmentSpec("INS1", ("INSPECT",), mttr=60),
        ),
        failures=(FailureSpec("M1", 5), FailureSpec("INS1", 40)),
        maintenance=(MaintenanceSpec("M2", 3, 10), MaintenanceSpec("M1", 90, 15)),
        holds=(HoldSpec("L3", 0, 60),),
        reworks=(ReworkDirectiveSpec("D1", "L1", 70, "V1", "V1", "RW"),),
        scraps=(ScrapSpec("L4", 1),),
    )


def test_every_exposed_change_is_numbered_once_and_nothing_else_is() -> None:
    steps = trace(mixed())
    assert {s.kind for s in steps} >= {
        "equipment.fail",
        "equipment.repair_done",
        "equipment.qualified",
        "maintenance.start",
        "maintenance.done",
        "hold.release",
        "rework.inject",
        "lot.scrap",
        "dispatch.start",
        "process.complete",
    }
    changed = unchanged = 0
    for old, new in pairwise(steps):
        a, b = old.observation, new.observation
        # The observation follows the model: no mutation path escapes the tracking.
        assert b.lots == new.view.lots
        assert [facts(e) for e in b.equipment] == [facts(e) for e in new.view.equipment]
        moved = 0
        for before, after in zip(a.equipment, b.equipment, strict=True):
            same = replace(before, local_revision=after.local_revision) == after
            assert revision(after) - revision(before) == (0 if same else 1)
            moved += 0 if same else 1
        if (a.lots, moved) == (b.lots, 0):
            assert b.observation_sequence == a.observation_sequence
            unchanged += 1
        else:
            assert b.observation_sequence == a.observation_sequence + 1
            changed += 1
    assert changed and unchanged


def test_a_waiting_window_is_numbered_when_set_and_consumed_but_not_replaced() -> None:
    cfg = config(
        lots=1,
        maintenance=(MaintenanceSpec("M1", 3, 10), MaintenanceSpec("M1", 4, 25)),
    )
    steps = trace(cfg)
    opened = [
        (old, new) for old, new in pairwise(steps) if new.kind == "maintenance.start"
    ]
    (before, first), (_, second) = opened
    assert machine(before).operational_state == "BUSY"
    assert not machine(before).planned_window_waiting
    assert machine(first).planned_window_waiting
    assert revision(machine(first)) == revision(machine(before)) + 1
    # Setting the window does not move the dispatch revision decisions are bound to.
    assert first.view.state_revision == before.view.state_revision
    # A second window changes only a hidden duration.
    assert machine(second) == machine(first)
    assert (
        second.observation.observation_sequence
        == first.observation.observation_sequence
    )
    consumed = next(s for s in steps if s.kind == "process.complete")
    assert machine(consumed).maintenance_activity == "PLANNED"
    assert not machine(consumed).planned_window_waiting


def test_a_waiting_window_survives_a_failure_and_a_skipped_one_changes_nothing() -> (
    None
):
    cfg = config(
        lots=1,
        failures=(FailureSpec("M1", 5),),
        maintenance=(MaintenanceSpec("M1", 3, 10), MaintenanceSpec("M1", 6, 10)),
    )
    steps = trace(cfg)
    down = [s for s in steps if machine(s).maintenance_activity == "CORRECTIVE"]
    assert down and all(machine(s).planned_window_waiting for s in down)
    assert {machine(s).assigned_lot_id for s in down} == {"L1"}
    skipped = [
        (old, new)
        for old, new in pairwise(steps)
        if new.kind == "maintenance.start" and new.view.simulation_time == 6
    ]
    ((before, after),) = skipped
    assert after.observation.equipment == before.observation.equipment
    assert (
        after.observation.observation_sequence
        == before.observation.observation_sequence
    )


def test_a_hidden_health_change_alone_is_not_numbered() -> None:
    _, facility, _ = build(config(lots=1))
    before, revision_before = facility.observe(0, UNIT), facility.state_revision
    with facility._changing():  # pyright: ignore[reportPrivateUsage]
        item = facility._equipment["M1"]  # pyright: ignore[reportPrivateUsage]
        item.health = Health.CRITICAL
        facility._touch()  # pyright: ignore[reportPrivateUsage]
    assert facility.state_revision != revision_before
    assert facility.observe(0, UNIT) == before


def test_a_directive_applied_directly_is_numbered_once() -> None:
    cfg = config(
        lots=1,
        failures=(FailureSpec("INS1", 1),),
        equipment=(
            EquipmentSpec("M1", ("MILL",)),
            EquipmentSpec("M2", ("MILL",)),
            EquipmentSpec("INS1", ("INSPECT",), mttr=4000),
        ),
    )
    kernel, facility, _ = build(cfg)
    kernel.run(200, 1000)
    before = facility.observe(200, UNIT)
    directive = ReworkDirectiveSpec("D1", "L1", 0, "V1", "V2", "RW")
    assert facility.apply_rework(directive, ExecutionContext(kernel)) is None
    after = facility.observe(200, UNIT)
    assert after.observation_sequence == before.observation_sequence + 1
    assert after.lots[0].rework_count == 1


def test_a_state_restore_is_numbered_once_and_never_leaves_stale_facts() -> None:
    kernel, facility, _ = build(mixed())
    kernel.run(2, 1000)
    saved = facility.export_runtime_state()
    earlier = facility.observe(2, UNIT)
    kernel.run_to_horizon(100_000)
    later = facility.observe(3000, UNIT)
    assert later.lots != earlier.lots
    facility.restore_runtime_state(saved)
    restored = facility.observe(2, UNIT)
    assert restored.observation_sequence == later.observation_sequence + 1
    assert restored.lots == earlier.lots
    assert [facts(e) for e in restored.equipment] == [
        facts(e) for e in earlier.equipment
    ]
    facility.restore_runtime_state(saved)
    assert facility.observe(2, UNIT) == restored


def test_observing_and_having_a_scope_leave_the_run_unchanged() -> None:
    cfg = rich()
    watched_kernel, watched, watched_events = build(cfg)
    plain_kernel, plain, plain_events = build(cfg, scope=None)
    # Random failures re-arm forever, so both runs are bounded by an event count.
    for _ in range(400):
        assert watched_kernel.step().outcome is plain_kernel.step().outcome
        first = watched.observe(watched_kernel.status().now, UNIT)
        assert watched.observe(watched_kernel.status().now, UNIT) == first
    assert watched_events.events == plain_events.events
    assert watched.lot_reports() == plain.lot_reports()
    assert watched.state_revision == plain.state_revision
    without = replay(
        spec(cfg, 3), lambda: OperationalFacility(cfg, provider=fifo()).handlers()
    )
    with_scope = replay(
        spec(cfg, 3),
        lambda: OperationalFacility(cfg, provider=fifo(), observation=SCOPE).handlers(),
    )
    assert (with_scope.events, with_scope.final_state) == (
        without.events,
        without.final_state,
    )


def test_runs_and_worlds_are_numbered_independently() -> None:
    first = trace(config(lots=2))
    kernel, other, _ = build(
        replace(config(lots=2), world_id="world-other"),
        ObservationScope("run-2", PRIMARY_BRANCH),
    )
    assert other.observe(0, UNIT).observation_sequence == 1
    kernel.run_to_horizon(100_000)
    last = other.observe(kernel.status().now, UNIT)
    reference = first[-1].observation
    assert (last.world_id, last.simulation_run_id) == ("world-other", "run-2")
    assert (reference.simulation_run_id, reference.branch_id) == ("run-1", "PRIMARY")
    assert replace(
        last, world_id=reference.world_id, simulation_run_id="run-1"
    ) == replace(reference, simulation_time=last.simulation_time)


@pytest.mark.parametrize(
    ("run", "branch"),
    [
        ("", "PRIMARY"),
        ("run 1", "PRIMARY"),
        (None, "PRIMARY"),
        (1, "PRIMARY"),
        ("run-1", ""),
        ("run-1", None),
        ("run-1", "primary"),
        ("run-1", "what-if-1"),
    ],
)
def test_a_malformed_identity_or_another_branch_is_refused(
    run: Any, branch: Any
) -> None:
    with pytest.raises(InvalidConfigurationError):
        ObservationScope(run, branch)


def test_without_an_explicit_scope_there_is_no_observation() -> None:
    with pytest.raises(TypeError):
        ObservationScope("run-1")  # pyright: ignore[reportCallIssue]
    with pytest.raises(InvalidConfigurationError):
        OperationalFacility(
            config(lots=1),
            observation="run-1",  # pyright: ignore[reportArgumentType]
        )
    with pytest.raises(SimulatorError, match="no observation scope"):
        OperationalFacility(config(lots=1)).observe(0, UNIT)


@pytest.mark.parametrize(
    ("now", "unit"), [(-1, UNIT), (1.5, UNIT), (True, UNIT), (0, "us"), (0, None)]
)
def test_a_malformed_time_or_unit_is_refused(now: Any, unit: Any) -> None:
    _, facility, _ = build(config(lots=1))
    with pytest.raises(InvalidTimeError):
        facility.observe(now, unit)


def test_a_half_applied_event_cannot_be_observed() -> None:
    refused: list[str] = []

    class Probe:
        def publish(self, event: OperationalEvent) -> None:
            try:
                facility.observe(event.time, UNIT)
            except SimulatorError:
                refused.append(event.kind)

    facility = OperationalFacility(
        config(lots=1), provider=fifo(), publisher=Probe(), observation=SCOPE
    )
    cfg = scenario_config(config(lots=1), seed=7, horizon=100)
    Kernel(ScenarioEngine(KINDS).initialize(cfg), facility.handlers()).run(100, 100)
    assert "LOT_RELEASED" in refused


def test_the_observation_has_no_health_or_dispatch_revision() -> None:
    names = {f.name for f in fields(ModelObservation)} | {
        f.name for f in fields(ObservedEquipment)
    }
    assert not names & {"state_revision", "health", "usage", "remaining", "ends_at"}
    assert trace(config(lots=1))[0].observation.provenance == PROVENANCE
