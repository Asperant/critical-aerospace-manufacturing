"""Fail-closed consumer mapping for the Simulator-owned world-context v1 read."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from cap_service_auth.actor_context import VerifiedActorContext

from .tool_registry import WorldKind


class SimulatorWorldContextError(ValueError):
    """Safe stable failure code; never includes provider or payload data."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class SimulatorWorldContextRequestV1:
    world_id: str
    simulation_run_id: str
    branch_id: str

    def __post_init__(self) -> None:
        if not all(
            value.strip()
            for value in (self.world_id, self.simulation_run_id, self.branch_id)
        ):
            raise ValueError("world context request identities must be nonblank")


@dataclass(frozen=True, slots=True)
class SimulatorWorldContextV1:
    world_id: str
    world_kind: str
    simulation_run_id: str
    branch_id: str
    parent_world_id: str | None

    def __post_init__(self) -> None:
        if not all(
            value.strip()
            for value in (
                self.world_id,
                self.world_kind,
                self.simulation_run_id,
                self.branch_id,
            )
        ):
            raise ValueError(
                "world context identities and classification must be nonblank"
            )
        if self.parent_world_id is not None and not self.parent_world_id.strip():
            raise ValueError("parent_world_id must be null or nonblank")


class SimulatorWorldContextReader(Protocol):
    def __call__(
        self, request: SimulatorWorldContextRequestV1
    ) -> Mapping[str, object]: ...


def parse_simulator_world_context_v1(
    value: Mapping[str, object],
) -> SimulatorWorldContextV1:
    expected = {
        "world_id",
        "world_kind",
        "simulation_run_id",
        "branch_id",
        "parent_world_id",
    }
    if set(value) != expected:
        raise SimulatorWorldContextError("WORLD_CONTEXT_SCHEMA_MISMATCH")
    try:
        world_id = value["world_id"]
        world_kind = value["world_kind"]
        simulation_run_id = value["simulation_run_id"]
        branch_id = value["branch_id"]
        parent = value["parent_world_id"]
        if (
            not isinstance(world_id, str)
            or not isinstance(world_kind, str)
            or not isinstance(simulation_run_id, str)
            or not isinstance(branch_id, str)
            or (parent is not None and not isinstance(parent, str))
        ):
            raise TypeError
        return SimulatorWorldContextV1(
            world_id=world_id,
            world_kind=world_kind,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            parent_world_id=parent,
        )
    except (TypeError, ValueError):
        raise SimulatorWorldContextError("WORLD_CONTEXT_SCHEMA_MISMATCH") from None


def map_simulator_world_context_v1(
    context: SimulatorWorldContextV1,
    *,
    expected_world_id: str,
    expected_simulation_run_id: str,
    expected_branch_id: str,
) -> WorldKind:
    if (context.world_id, context.simulation_run_id, context.branch_id) != (
        expected_world_id,
        expected_simulation_run_id,
        expected_branch_id,
    ):
        raise SimulatorWorldContextError("WORLD_CONTEXT_BINDING_MISMATCH")
    if context.world_kind == "PRIMARY":
        if context.parent_world_id is not None:
            raise SimulatorWorldContextError("WORLD_CONTEXT_INCONSISTENT_PARENT")
        return WorldKind.PRIMARY
    if context.world_kind == "WHAT_IF":
        return WorldKind.WHAT_IF
    if context.world_kind == "REPLAY":
        return WorldKind.REPLAY
    if context.world_kind == "EVALUATION":
        return WorldKind.EVALUATION
    raise SimulatorWorldContextError("WORLD_KIND_UNSUPPORTED")


@dataclass(frozen=True, slots=True)
class SimulatorWorldKindResolverV1:
    """Resolve only server-returned classification bound to verified actor claims."""

    read: SimulatorWorldContextReader

    def __call__(self, actor: VerifiedActorContext) -> WorldKind:
        request = SimulatorWorldContextRequestV1(
            world_id=actor.world_id,
            simulation_run_id=actor.run_id,
            branch_id=actor.branch_id,
        )
        try:
            raw = self.read(request)
            context = parse_simulator_world_context_v1(raw)
            return map_simulator_world_context_v1(
                context,
                expected_world_id=request.world_id,
                expected_simulation_run_id=request.simulation_run_id,
                expected_branch_id=request.branch_id,
            )
        except SimulatorWorldContextError:
            raise
        except Exception:
            raise SimulatorWorldContextError("WORLD_CONTEXT_UNAVAILABLE") from None


__all__ = [
    "SimulatorWorldContextError",
    "SimulatorWorldContextRequestV1",
    "SimulatorWorldContextReader",
    "SimulatorWorldContextV1",
    "SimulatorWorldKindResolverV1",
    "map_simulator_world_context_v1",
    "parse_simulator_world_context_v1",
]
