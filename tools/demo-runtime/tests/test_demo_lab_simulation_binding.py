from __future__ import annotations

import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from cap_demo_runtime import demo_lab
from cap_demo_runtime.demo_lab import _quality_simulator, _simulator_run
from manufacturing_simulator import TimeUnit
from manufacturing_simulator.operations import (
    ModelObservation,
    ObservationScope,
    OperationalFacility,
)

DEMO_FLOW = Path(__file__).resolve().parents[1] / "scripts" / "demo_flow.py"


class _RecordingFacility(OperationalFacility):
    """The real facility, remembering what each caller constructed it with."""

    built: list[_RecordingFacility] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        scope = kwargs.get("observation")
        assert isinstance(scope, ObservationScope), "the caller gave no model scope"
        self.scope: ObservationScope = scope
        _RecordingFacility.built.append(self)


def _demo_flow() -> Any:
    spec = importlib.util.spec_from_file_location("demo_flow_under_test", DEMO_FLOW)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_simulation_run_has_unique_primary_binding_and_binds_state() -> None:
    first = _simulator_run(
        world_id="DEMO-WORLD",
        seed=42,
        horizon=12,
        max_events=100,
        lot_count=2,
        defect_per_mille=0,
        failure_at=None,
    )
    second = _simulator_run(
        world_id="DEMO-WORLD",
        seed=42,
        horizon=12,
        max_events=100,
        lot_count=2,
        defect_per_mille=0,
        failure_at=None,
    )

    first_binding = first["simulation_context"]
    second_binding = second["simulation_context"]
    assert first_binding["world_id"] == "DEMO-WORLD"
    assert first_binding["branch_id"] == "PRIMARY"
    assert first_binding["simulation_run_id"] != second_binding["simulation_run_id"]
    assert (
        first["state"]["initial"]["simulation_run_id"]
        == first_binding["simulation_run_id"]
    )
    assert (
        first["state"]["final"]["simulation_run_id"]
        == first_binding["simulation_run_id"]
    )
    assert first["state"]["final"]["branch_id"] == "PRIMARY"
    final_view = first["state"]["final"]["physical_view"]
    assert final_view["world_id"] == first_binding["world_id"]
    assert final_view["simulation_run_id"] == first_binding["simulation_run_id"]
    assert final_view["branch_id"] == first_binding["branch_id"]


def test_quality_simulation_run_has_unique_primary_binding_and_event_ref() -> None:
    first = _quality_simulator("DEMO-WORLD", "DEMO-LOT-1", 42)
    second = _quality_simulator("DEMO-WORLD", "DEMO-LOT-1", 42)

    assert first["simulation_context"]["world_id"] == "DEMO-WORLD"
    assert first["simulation_context"]["branch_id"] == "PRIMARY"
    assert (
        first["simulation_context"]["simulation_run_id"]
        != second["simulation_context"]["simulation_run_id"]
    )
    assert first["event_ref"] != second["event_ref"]
    assert (
        first["physical_view"]["simulation_run_id"]
        == first["simulation_context"]["simulation_run_id"]
    )
    assert first["physical_view"]["branch_id"] == "PRIMARY"


def test_physical_snapshot_run_preserves_canonical_hold_and_route_position() -> None:
    current = _quality_simulator(
        "DEMO-WORLD",
        "DEMO-LOT-1",
        42,
        held=True,
        horizon=0,
        require_anomaly=False,
    )

    lot = current["physical_view"]["lots"][0]
    assert current["event_type"] is None
    assert current["simulation_context"]["branch_id"] == "PRIMARY"
    assert lot["held"] is True
    assert lot["route_position"] == {
        "route_id": "DEMO-ROUTE",
        "route_revision": "route-rev-1",
        "visit_id": "DEMO-VISIT-1",
        "position": 0,
        "operation_class": "ROUGH-MACHINING",
    }


def _built_once() -> _RecordingFacility:
    assert len(_RecordingFacility.built) == 1
    return _RecordingFacility.built[0]


@pytest.fixture(autouse=True)
def _forget_built_facilities() -> None:
    _RecordingFacility.built.clear()


def _scope_matches(facility: _RecordingFacility, context: dict[str, Any]) -> None:
    """The model scope is exactly the run and branch the caller reports and binds."""
    assert facility.scope == ObservationScope(
        context["simulation_run_id"], context["branch_id"]
    )
    assert facility.scope.branch_id == "PRIMARY"
    observation: ModelObservation = facility.observe(0, TimeUnit.MICROSECOND)
    assert observation.simulation_run_id == context["simulation_run_id"]
    assert observation.branch_id == context["branch_id"]


def test_demo_lab_simulation_run_initialises_the_model_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(demo_lab, "OperationalFacility", _RecordingFacility)

    run = _simulator_run(
        world_id="DEMO-WORLD",
        seed=42,
        horizon=12,
        max_events=100,
        lot_count=2,
        defect_per_mille=0,
        failure_at=None,
    )

    facility = _built_once()
    _scope_matches(facility, run["simulation_context"])
    assert (
        facility.scope.simulation_run_id
        == run["state"]["final"]["physical_view"]["simulation_run_id"]
    )


def test_quality_simulation_run_initialises_the_model_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(demo_lab, "OperationalFacility", _RecordingFacility)

    run = _quality_simulator("DEMO-WORLD", "DEMO-LOT-1", 42)

    facility = _built_once()
    _scope_matches(facility, run["simulation_context"])
    assert facility.scope.simulation_run_id == run["physical_view"]["simulation_run_id"]


def test_demo_flow_simulator_initialises_the_model_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = _demo_flow()
    monkeypatch.setattr(flow, "OperationalFacility", _RecordingFacility)

    run = flow._run_simulator()

    facility = _built_once()
    _scope_matches(facility, run["simulation_context"])
    assert facility.scope.simulation_run_id == run["physical_view"]["simulation_run_id"]


@pytest.mark.parametrize("which", ["lab", "quality", "flow"])
def test_every_execution_gets_its_own_model_scope(
    monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    run: Callable[[], dict[str, Any]]
    if which == "flow":
        flow = _demo_flow()
        monkeypatch.setattr(flow, "OperationalFacility", _RecordingFacility)
        run = flow._run_simulator
    else:
        monkeypatch.setattr(demo_lab, "OperationalFacility", _RecordingFacility)
        run = (
            (lambda: _quality_simulator("DEMO-WORLD", "DEMO-LOT-1", 42))
            if which == "quality"
            else (
                lambda: _simulator_run(
                    world_id="DEMO-WORLD",
                    seed=42,
                    horizon=12,
                    max_events=100,
                    lot_count=1,
                    defect_per_mille=0,
                    failure_at=None,
                )
            )
        )

    run()
    run()

    first, second = _RecordingFacility.built
    assert first.scope.simulation_run_id != second.scope.simulation_run_id
    assert first.scope.branch_id == second.scope.branch_id == "PRIMARY"


class _Unscoped(OperationalFacility):
    """The facility as callers built it before: no observation scope."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.pop("observation", None)
        super().__init__(*args, **kwargs)


def _lab() -> dict[str, Any]:
    return _simulator_run(
        world_id="DEMO-WORLD",
        seed=42,
        horizon=12,
        max_events=100,
        lot_count=2,
        defect_per_mille=0,
        failure_at=None,
    )


def test_model_scope_does_not_change_events_digests_or_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scope is bookkeeping only: the same run with and without it is identical."""
    scoped_quality = _quality_simulator("DEMO-WORLD", "DEMO-LOT-1", 42)
    scoped_lab = _lab()
    monkeypatch.setattr(demo_lab, "OperationalFacility", _Unscoped)
    plain_quality = _quality_simulator("DEMO-WORLD", "DEMO-LOT-1", 42)
    plain_lab = _lab()

    def without_run(run: dict[str, Any]) -> str:
        run_id = run["simulation_context"]["simulation_run_id"]
        return str(run["event_ref"]).replace(run_id, "RUN")

    assert without_run(scoped_quality) == without_run(plain_quality)
    for key in (
        "event_sequence_digest",
        "final_state_digest",
        "event_type",
        "event_time",
        "correlation_id",
        "processed_events",
        "provenance",
    ):
        assert scoped_quality[key] == plain_quality[key], key
    assert scoped_lab["result"] == plain_lab["result"]
    assert scoped_lab["records"] == plain_lab["records"]
    assert scoped_lab["operational_events"] == plain_lab["operational_events"]
