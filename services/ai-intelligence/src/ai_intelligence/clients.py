"""Typed ports for the fixed AI tool catalog.

These interfaces bind the versioned registry to service-owned capabilities.
Transport implementations belong in the service composition layer so this
package does not invent endpoints or bypass each producer's authorization.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .tool_registry import (
    ToolContext,
    ToolHandler,
    ToolHandlerResult,
    ToolInvocation,
    ToolResultStatus,
)


@dataclass(frozen=True)
class CoreOrderReadRequest:
    order_id: str


@dataclass(frozen=True)
class TwinSnapshotReadRequest:
    snapshot_revision: str


@dataclass(frozen=True)
class CounterfactualRecoveryRequest:
    scenario_id: str
    change_set: tuple[str, ...]


@dataclass(frozen=True)
class RecoveryProposalRequest:
    action_kind: str
    base_revision: str
    evidence_refs: tuple[str, ...]


class CoreOrderQueryClient(Protocol):
    async def read_order(
        self, request: CoreOrderReadRequest, context: ToolContext
    ) -> Mapping[str, Any]: ...


class TwinSchedulingSnapshotClient(Protocol):
    async def read_snapshot(
        self, request: TwinSnapshotReadRequest, context: ToolContext
    ) -> Mapping[str, Any]: ...


class CounterfactualSimulationClient(Protocol):
    async def simulate_recovery(
        self, request: CounterfactualRecoveryRequest, context: ToolContext
    ) -> Mapping[str, Any]: ...


class RecoveryProposalClient(Protocol):
    async def create_proposal(
        self, request: RecoveryProposalRequest, context: ToolContext
    ) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class ToolClientPorts:
    """Injected typed service clients; no client is discovered dynamically."""

    core: CoreOrderQueryClient | None = None
    twin: TwinSchedulingSnapshotClient | None = None
    simulator: CounterfactualSimulationClient | None = None
    proposals: RecoveryProposalClient | None = None

    def handlers(self) -> Mapping[str, ToolHandler]:
        handlers: dict[str, ToolHandler] = {}
        if self.core is not None:
            handlers["core.order.read"] = _CoreOrderHandler(self.core)
        if self.twin is not None:
            handlers["twin.scheduling_snapshot.read"] = _TwinSnapshotHandler(self.twin)
        if self.simulator is not None:
            handlers["sim.recovery.counterfactual"] = _CounterfactualHandler(
                self.simulator
            )
        if self.proposals is not None:
            handlers["ai.recovery.propose"] = _RecoveryProposalHandler(self.proposals)
        return handlers


class _CoreOrderHandler:
    def __init__(self, client: CoreOrderQueryClient) -> None:
        self._client = client

    async def __call__(
        self, invocation: ToolInvocation, context: ToolContext
    ) -> ToolHandlerResult:
        request = CoreOrderReadRequest(order_id=str(invocation.input["order_id"]))
        payload = await self._client.read_order(request, context)
        return ToolHandlerResult(ToolResultStatus.SUCCESS, payload)


class _TwinSnapshotHandler:
    def __init__(self, client: TwinSchedulingSnapshotClient) -> None:
        self._client = client

    async def __call__(
        self, invocation: ToolInvocation, context: ToolContext
    ) -> ToolHandlerResult:
        request = TwinSnapshotReadRequest(
            snapshot_revision=str(invocation.input["snapshot_revision"])
        )
        payload = await self._client.read_snapshot(request, context)
        return ToolHandlerResult(ToolResultStatus.SUCCESS, payload)


class _CounterfactualHandler:
    def __init__(self, client: CounterfactualSimulationClient) -> None:
        self._client = client

    async def __call__(
        self, invocation: ToolInvocation, context: ToolContext
    ) -> ToolHandlerResult:
        request = CounterfactualRecoveryRequest(
            scenario_id=str(invocation.input["scenario_id"]),
            change_set=tuple(str(item) for item in invocation.input["change_set"]),
        )
        payload = await self._client.simulate_recovery(request, context)
        return ToolHandlerResult(ToolResultStatus.SUCCESS, payload)


class _RecoveryProposalHandler:
    def __init__(self, client: RecoveryProposalClient) -> None:
        self._client = client

    async def __call__(
        self, invocation: ToolInvocation, context: ToolContext
    ) -> ToolHandlerResult:
        request = RecoveryProposalRequest(
            action_kind=str(invocation.input["action_kind"]),
            base_revision=str(invocation.input["base_revision"]),
            evidence_refs=tuple(
                str(item) for item in invocation.input["evidence_refs"]
            ),
        )
        payload = await self._client.create_proposal(request, context)
        return ToolHandlerResult(ToolResultStatus.SUCCESS, payload)
