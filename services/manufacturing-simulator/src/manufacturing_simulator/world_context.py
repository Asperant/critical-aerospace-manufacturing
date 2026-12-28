"""Authoritative Simulator world-context registry and query producer (CHG-157).

Simulator owns immutable world identity and world_kind classification at world
creation. World kind is never inferred from branch names, caller roles, or
request headers, and REPLAY worlds can never inherit PRIMARY authority.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from .isolation import find_evaluator_field


class SimulatorWorldKind(StrEnum):
    """Canonical Simulator-owned world classification under CHG-157."""

    PRIMARY = "PRIMARY"
    WHAT_IF = "WHAT_IF"
    REPLAY = "REPLAY"
    EVALUATION = "EVALUATION"


SIMULATOR_WORLD_CONTEXT_READ_SCOPE = "simulator:world-context:read"


class WorldContextError(ValueError):
    """Base error with safe stable code for world-context failures."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class WorldContextNotFoundError(WorldContextError):
    def __init__(self) -> None:
        super().__init__("WORLD_CONTEXT_NOT_FOUND")


class WorldContextMismatchError(WorldContextError):
    def __init__(self) -> None:
        super().__init__("WORLD_CONTEXT_BINDING_MISMATCH")


class WorldContextConflictError(WorldContextError):
    def __init__(self) -> None:
        super().__init__("WORLD_CONTEXT_CONFLICT")


def _require_nonblank_ident(value: object, name: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or any(ch.isspace() for ch in value)
    ):
        raise WorldContextError(f"INVALID_{name.upper()}")
    return value


@dataclass(frozen=True, slots=True)
class WorldContextQueryV1:
    """Exact-context query payload for ``simulator.world-context.v1``."""

    world_id: str
    simulation_run_id: str
    branch_id: str

    def __post_init__(self) -> None:
        _require_nonblank_ident(self.world_id, "world_id")
        _require_nonblank_ident(self.simulation_run_id, "simulation_run_id")
        _require_nonblank_ident(self.branch_id, "branch_id")

    @classmethod
    def from_mapping(cls, payload: Mapping[str, object]) -> WorldContextQueryV1:
        if find_evaluator_field(payload) is not None:
            raise WorldContextError("ORACLE_FIELD_FORBIDDEN")
        expected = {"world_id", "simulation_run_id", "branch_id"}
        if set(payload) != expected:
            raise WorldContextError("WORLD_CONTEXT_REQUEST_SCHEMA_MISMATCH")
        return cls(
            world_id=_require_nonblank_ident(payload["world_id"], "world_id"),
            simulation_run_id=_require_nonblank_ident(
                payload["simulation_run_id"], "simulation_run_id"
            ),
            branch_id=_require_nonblank_ident(payload["branch_id"], "branch_id"),
        )


@dataclass(frozen=True, slots=True)
class WorldContextRecord:
    """Immutable creation-time world identity and classification."""

    world_id: str
    world_kind: SimulatorWorldKind
    simulation_run_id: str
    branch_id: str
    parent_world_id: str | None = None

    def __post_init__(self) -> None:
        _require_nonblank_ident(self.world_id, "world_id")
        _require_nonblank_ident(self.simulation_run_id, "simulation_run_id")
        _require_nonblank_ident(self.branch_id, "branch_id")
        if not isinstance(self.world_kind, SimulatorWorldKind):
            object.__setattr__(
                self, "world_kind", SimulatorWorldKind(str(self.world_kind))
            )
        if self.parent_world_id is not None:
            _require_nonblank_ident(self.parent_world_id, "parent_world_id")
            if self.parent_world_id == self.world_id:
                raise WorldContextError("WORLD_CANNOT_BE_OWN_PARENT")
        if (
            self.world_kind is SimulatorWorldKind.PRIMARY
            and self.parent_world_id is not None
        ):
            raise WorldContextError("PRIMARY_WORLD_CANNOT_HAVE_PARENT")

    def to_v1_dict(self) -> dict[str, object]:
        return {
            "world_id": self.world_id,
            "world_kind": self.world_kind.value,
            "simulation_run_id": self.simulation_run_id,
            "branch_id": self.branch_id,
            "parent_world_id": self.parent_world_id,
        }


class WorldContextRegistry(Protocol):
    def resolve(
        self,
        *,
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
    ) -> WorldContextRecord: ...


class InMemoryWorldContextRegistry:
    """Write-once creation-time world classification registry."""

    def __init__(self) -> None:
        self._worlds: dict[str, WorldContextRecord] = {}

    def register_world(self, record: WorldContextRecord) -> WorldContextRecord:
        """Persist immutable world identity and kind at creation; exact replay is idempotent."""
        existing = self._worlds.get(record.world_id)
        if existing is not None:
            if existing == record:
                return existing
            raise WorldContextConflictError()
        if (
            record.parent_world_id is not None
            and record.parent_world_id not in self._worlds
        ):
            raise WorldContextNotFoundError()
        self._worlds[record.world_id] = record
        return record

    def fork_world(
        self,
        *,
        parent_world_id: str,
        world_id: str,
        world_kind: SimulatorWorldKind,
        simulation_run_id: str,
        branch_id: str,
    ) -> WorldContextRecord:
        """Fork an isolated child world; forked worlds can never be PRIMARY."""
        if parent_world_id not in self._worlds:
            raise WorldContextNotFoundError()
        if world_kind is SimulatorWorldKind.PRIMARY:
            raise WorldContextError("FORKED_WORLD_CANNOT_BE_PRIMARY")
        record = WorldContextRecord(
            world_id=world_id,
            world_kind=world_kind,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            parent_world_id=parent_world_id,
        )
        return self.register_world(record)

    def resolve(
        self,
        *,
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
    ) -> WorldContextRecord:
        """Fail closed unless world_id, simulation_run_id, and branch_id all match."""
        record = self._worlds.get(world_id)
        if record is None:
            raise WorldContextNotFoundError()
        if (
            record.simulation_run_id != simulation_run_id
            or record.branch_id != branch_id
        ):
            raise WorldContextMismatchError()
        return record

    def query_v1(self, payload: Mapping[str, object]) -> dict[str, object]:
        """Validate a v1 query payload and return the exact ``simulator.world-context.v1`` response."""
        query = WorldContextQueryV1.from_mapping(payload)
        record = self.resolve(
            world_id=query.world_id,
            simulation_run_id=query.simulation_run_id,
            branch_id=query.branch_id,
        )
        return record.to_v1_dict()
