"""Model-local run identity, revisions and ordering for physical facts (CHG-147).

A facility given an :class:`ObservationScope` can be observed: it numbers the changes
of what it exposes so two observations of one world, run and branch can be ordered.
The identity is model metadata chosen by the caller. It does not enter the scenario,
configuration digest or events, authenticates nobody and authorizes nothing. This
model keeps no run registry: whoever launches executions must not reuse a run id.
Nothing here is a published contract.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from manufacturing_simulator.clock import TimeUnit
from manufacturing_simulator.decision import PROVENANCE
from manufacturing_simulator.errors import InvalidConfigurationError, SimulatorError
from manufacturing_simulator.operations.physical import (
    MaintenanceActivity,
    PhysicalEquipment,
    PhysicalLot,
)
from manufacturing_simulator.operations.states import EquipmentState

PRIMARY_BRANCH = "PRIMARY"


@dataclass(frozen=True)
class ObservationScope:
    """The execution a facility belongs to. Both values are always explicit.

    Only ``PRIMARY`` is accepted: where a fork's parent record lives is not settled,
    so a fork cannot be represented.
    """

    simulation_run_id: str
    branch_id: str

    def __post_init__(self) -> None:
        run = self.simulation_run_id
        if not isinstance(run, str) or not run or any(c.isspace() for c in run):
            raise InvalidConfigurationError(
                "simulation_run_id must be a nonblank string without spaces"
            )
        if self.branch_id != PRIMARY_BRANCH:
            raise InvalidConfigurationError("only the PRIMARY branch is supported")


@dataclass(frozen=True)
class ObservedEquipment:
    """One machine with its own revision, comparable for equality only."""

    equipment_id: str
    local_revision: str
    operational_state: EquipmentState
    maintenance_activity: MaintenanceActivity
    assigned_lot_id: str | None
    planned_window_waiting: bool


@dataclass(frozen=True)
class ModelObservation:
    """An immutable observation of one world, run and branch.

    ``observation_sequence`` orders observations of that scope only. The facility's
    dispatch ``state_revision`` is left out on purpose: it also moves on hidden
    health changes.
    """

    world_id: str
    simulation_run_id: str
    branch_id: str
    observation_sequence: int
    simulation_time: int
    time_unit: TimeUnit
    lots: tuple[PhysicalLot, ...]
    equipment: tuple[ObservedEquipment, ...]
    provenance: str = PROVENANCE


@dataclass(frozen=True)
class Exposed:
    """What an observation shows. A change of this value is a new sequence."""

    lots: tuple[PhysicalLot, ...]
    equipment: tuple[tuple[PhysicalEquipment, bool], ...]  # (facts, window waiting)


class ObservationTracker:
    """Numbers the changes of the exposed facts, once per applied event."""

    def __init__(self, scope: ObservationScope, read: Callable[[], Exposed]) -> None:
        self._scope = scope
        self._read = read
        self._seen = read()
        self._sequence = 1
        self._revisions = {item.equipment_id: 1 for item, _ in self._seen.equipment}
        self._depth = 0

    @contextmanager
    def change(self) -> Iterator[None]:
        """Wrap anything that may change the model; nested uses count once."""
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1
            if self._depth == 0:
                self._commit()

    def _commit(self) -> None:
        current = self._read()
        if current == self._seen:
            return
        for new, old in zip(current.equipment, self._seen.equipment, strict=True):
            if new != old:
                self._revisions[new[0].equipment_id] += 1
        self._seen = current
        self._sequence += 1

    def observe(self, world_id: str, now: int, unit: TimeUnit) -> ModelObservation:
        if self._depth:
            raise SimulatorError("observe between events, not while one is applied")
        return ModelObservation(
            world_id=world_id,
            simulation_run_id=self._scope.simulation_run_id,
            branch_id=self._scope.branch_id,
            observation_sequence=self._sequence,
            simulation_time=now,
            time_unit=unit,
            lots=self._seen.lots,
            equipment=tuple(
                ObservedEquipment(
                    equipment_id=item.equipment_id,
                    local_revision=(
                        f"{item.equipment_id}-r{self._revisions[item.equipment_id]}"
                    ),
                    operational_state=item.operational_state,
                    maintenance_activity=item.maintenance_activity,
                    assigned_lot_id=item.assigned_lot_id,
                    planned_window_waiting=waiting,
                )
                for item, waiting in self._seen.equipment
            ),
        )
