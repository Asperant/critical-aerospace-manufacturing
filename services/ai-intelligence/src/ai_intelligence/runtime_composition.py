"""Explicit composition for the authenticated read-only AI producer clients.

This module wires the existing Core and Twin HTTP adapters into the fixed AI
tool catalog. Authentication credentials and receiver-side authorization stay
owned by the application composition; no default provider, identity, scope,
or authorizer is created here.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from .clients import (
    CounterfactualSimulationClient,
    RecoveryProposalClient,
    ToolClientPorts,
)
from .http_clients import (
    CoreOrderQueryHttpClient,
    ScopedTokenIssuer,
    TwinSchedulingSnapshotHttpClient,
)
from .tool_registry import Authorizer, ToolRegistry


class _ClosableClient(Protocol):
    async def aclose(self) -> None: ...


TraceHeaders = Callable[[], Mapping[str, str]]


@dataclass
class AuthenticatedAiToolRuntime:
    """Fixed registry and owned HTTP adapters for an AI service runtime."""

    registry: ToolRegistry
    _clients: tuple[_ClosableClient, ...]

    async def aclose(self) -> None:
        """Close adapters; injected HTTP clients remain caller-owned."""
        await asyncio.gather(*(client.aclose() for client in self._clients))


async def compose_authenticated_ai_tool_runtime(
    repo_root: Path,
    *,
    core_base_url: str,
    twin_base_url: str,
    twin_audience: str,
    core_credentials: ScopedTokenIssuer,
    twin_credentials: ScopedTokenIssuer,
    trace_headers: TraceHeaders,
    authorizer: Authorizer,
    simulator: CounterfactualSimulationClient | None = None,
    proposals: RecoveryProposalClient | None = None,
    core_http_client: httpx.AsyncClient | None = None,
    twin_http_client: httpx.AsyncClient | None = None,
) -> AuthenticatedAiToolRuntime:
    """Build the immutable tool catalog with authenticated Core/Twin adapters.

    The authorizer and token issuer are mandatory trusted dependencies. Optional
    simulator and proposal ports are injected without altering the two read
    adapters. The fixed registry remains the only dispatch surface.
    """
    clients: list[_ClosableClient] = []
    try:
        core = CoreOrderQueryHttpClient(
            base_url=core_base_url,
            credentials=core_credentials,
            http_client=core_http_client,
        )
        clients.append(core)
        twin = TwinSchedulingSnapshotHttpClient(
            base_url=twin_base_url,
            audience=twin_audience,
            credentials=twin_credentials,
            trace_headers=trace_headers,
            http_client=twin_http_client,
        )
        clients.append(twin)
        ports = ToolClientPorts(
            core=core,
            twin=twin,
            simulator=simulator,
            proposals=proposals,
        )
        registry = ToolRegistry.load(
            repo_root,
            handlers=ports.handlers(),
            authorizer=authorizer,
        )
    except Exception:
        await asyncio.gather(*(client.aclose() for client in clients))
        raise
    return AuthenticatedAiToolRuntime(registry=registry, _clients=tuple(clients))
