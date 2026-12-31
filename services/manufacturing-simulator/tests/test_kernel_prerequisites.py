"""TEST-SIM-KERNEL: the Kernel primitives that DEP-044 and DEP-046 name (CHG-157).

DEP-044 consumes the existing world-state, queue/clock, named-RNG and execution
export/restore primitives. DEP-046 consumes Kernel event execution and the
``ExecutionContext`` simulation state and named simulation streams. These tests pin
only those primitive shapes. They are not snapshot persistence, restore/fork
acceptance or world-isolation evidence (WP-SIM-004), and the absence of an Oracle
port or stream asserted here is an interface fact, not Oracle isolation (WP-SIM-005,
DEP-047).
"""

from __future__ import annotations

import json
from typing import cast

import pytest
from manufacturing_simulator import (
    STREAM_IDS,
    EventSpec,
    ExecutionContext,
    FutureEventQueue,
    InitialEventSpec,
    InvalidConfigurationError,
    InvalidTimeError,
    Kernel,
    KernelScenarioConfig,
    RandomnessManager,
    RunStatus,
    ScenarioEngine,
    ScheduledEvent,
    SimulationClock,
    StreamName,
    TimeUnit,
    UnknownStreamError,
    WorldState,
)

SEED = 7
LAST_TICK = 6


def tick(event: ScheduledEvent, context: ExecutionContext) -> None:
    """Mutate state, draw from a named stream and schedule the next event."""
    count = cast(int, context.state.get("count", 0)) + 1
    context.state["count"] = count
    draw = context.stream(StreamName.PROCESSING).integers(0, 1_000_000)
    context.state[f"draw-{count}"] = int(draw)
    if count < LAST_TICK:
        context.schedule(EventSpec(context.now + 10, "tick"))


def build_kernel() -> Kernel:
    config = KernelScenarioConfig(
        scenario_id="kernel-prerequisites",
        scenario_version="1",
        seed=SEED,
        simulator_version="sim-0",
        horizon=200,
        initial_events=(InitialEventSpec("e0", 0, "tick"),),
    )
    world = ScenarioEngine(("tick",)).initialize(config)
    return Kernel(world, {"tick": tick})


def test_world_state_exposes_config_clock_queue_rng_and_state() -> None:
    kernel = build_kernel()
    world = kernel.world

    assert isinstance(world, WorldState)
    assert world.config.seed == SEED
    assert world.clock.unit is TimeUnit.MICROSECOND
    assert world.clock.now == 0
    assert world.rng.master_seed == SEED
    assert world.state == {}
    assert [(e.time, e.sequence, e.event_id) for e in world.queue.pending()] == [
        (0, 0, "e0")
    ]
    assert world.correlation_id == "kernel-prerequisites/1/seed-7"


def test_clock_restores_an_exact_position_and_stays_monotonic() -> None:
    clock = SimulationClock()
    clock.restore_now(42)
    assert clock.now == 42

    clock.advance_to(50)
    with pytest.raises(InvalidTimeError):
        clock.advance_to(49)
    assert clock.now == 50


def test_queue_export_restore_round_trips_order_and_sequence_counter() -> None:
    queue = FutureEventQueue()
    for time, kind in ((5, "b"), (1, "a"), (5, "c"), (3, "d")):
        queue.schedule(EventSpec(time, kind), now=0)
    queue.pop()

    exported = queue.export_state()
    assert queue.export_state() == exported
    next_sequence, pending = exported
    assert next_sequence == 4
    assert [(e.time, e.sequence) for e in pending] == [(3, 3), (5, 0), (5, 2)]

    restored = FutureEventQueue()
    restored.restore_state(next_sequence, pending)
    assert restored.export_state() == exported
    assert restored.scheduled_total == 4
    assert restored.schedule(EventSpec(5, "e"), now=3).sequence == 4

    order: list[tuple[int, int]] = []
    while (event := restored.pop()) is not None:
        order.append((event.time, event.sequence))
    assert order == [(3, 3), (5, 0), (5, 2), (5, 4)]


def test_queue_restore_rejects_inconsistent_state() -> None:
    event = ScheduledEvent(time=1, sequence=0, kind="a")
    queue = FutureEventQueue()

    with pytest.raises(InvalidConfigurationError):
        queue.restore_state(1, (event, event))
    with pytest.raises(InvalidConfigurationError):
        queue.restore_state(0, (event,))
    with pytest.raises(InvalidConfigurationError):
        queue.restore_state(-1, ())
    with pytest.raises(InvalidConfigurationError):
        queue.restore_state(True, ())


def test_rng_export_restore_continues_the_named_streams() -> None:
    manager = RandomnessManager(12345)
    assert manager.master_seed == 12345
    manager.stream("arrival").integers(0, 1000, size=3)
    manager.stream(StreamName.PROCESSING).integers(0, 1000, size=2)

    exported = manager.export_states()
    assert list(exported) == ["arrival", "processing"]
    assert json.loads(json.dumps(exported)) == exported

    expected = {
        name: manager.stream(name).integers(0, 1_000_000, size=4).tolist()
        for name in ("arrival", "processing")
    }
    restored = RandomnessManager(12345)
    restored.restore_states(exported)
    assert restored.export_states() == exported
    actual = {
        name: restored.stream(name).integers(0, 1_000_000, size=4).tolist()
        for name in ("arrival", "processing")
    }
    assert actual == expected

    untouched = restored.stream("failure").integers(0, 1_000_000, size=4).tolist()
    fresh = RandomnessManager(12345).stream("failure").integers(0, 1_000_000, size=4)
    assert untouched == fresh.tolist()
    with pytest.raises(UnknownStreamError):
        restored.restore_states({"unregistered": exported["arrival"]})


def test_kernel_runtime_export_is_a_copy_with_status_history_and_state() -> None:
    kernel = build_kernel()
    for _ in range(3):
        kernel.step()

    status, termination, processed, records, state = kernel.export_runtime_state()

    assert status is RunStatus.READY
    assert termination is None
    assert processed == 3
    assert [record.time for record in records] == [0, 10, 20]
    assert state["count"] == 3
    state["injected"] = 1
    assert "injected" not in kernel.world.state


def test_exported_primitives_resume_the_uninterrupted_run() -> None:
    reference = build_kernel()
    reference.run_to_horizon(100)

    original = build_kernel()
    for _ in range(3):
        original.step()
    next_sequence, pending = original.world.queue.export_state()
    status, termination, processed, records, state = original.export_runtime_state()

    rebuilt = build_kernel()
    rebuilt.world.clock.restore_now(original.world.clock.now)
    rebuilt.world.queue.restore_state(next_sequence, pending)
    rebuilt.world.rng.restore_states(original.world.rng.export_states())
    rebuilt.restore_runtime_state(
        status=status,
        last_termination=termination,
        processed=processed,
        records=records,
        world_state=state,
    )
    assert rebuilt.status() == original.status()

    original.run_to_horizon(100)
    rebuilt.run_to_horizon(100)

    assert rebuilt.records() == original.records() == reference.records()
    assert rebuilt.world.state == original.world.state == reference.world.state
    assert rebuilt.world.clock.now == reference.world.clock.now
    assert rebuilt.world.queue.export_state() == reference.world.queue.export_state()
    assert rebuilt.world.rng.export_states() == reference.world.rng.export_states()


def test_execution_context_gives_handlers_time_state_streams_and_scheduling() -> None:
    public = {name for name in dir(ExecutionContext) if not name.startswith("_")}

    assert {"now", "state", "stream", "schedule"} <= public


def test_kernel_interface_has_no_oracle_port_or_stream() -> None:
    interface = (
        [name for name in dir(Kernel) if not name.startswith("_")]
        + [name for name in dir(ExecutionContext) if not name.startswith("_")]
        + [name for name in dir(WorldState) if not name.startswith("_")]
        + [name for name in dir(RandomnessManager) if not name.startswith("_")]
    )

    assert not [name for name in interface if "oracle" in name.lower()]
    assert not [name for name in StreamName if "oracle" in name.value.lower()]
    assert not [name for name in STREAM_IDS if "oracle" in name.value.lower()]
    with pytest.raises(UnknownStreamError):
        RandomnessManager(SEED).stream("oracle")
