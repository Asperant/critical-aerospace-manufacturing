"""Bind session-derived BFF context to the existing Core order-query v1.

This is the typed application boundary immediately before an HTTP transport.
It accepts no browser headers and defines no wire schema, endpoint, or service
credential. Those transport details are deliberately not inferred here. The
returned immutable value preserves context for the approved transport binding.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Generic, Protocol, TypeAlias, TypeVar, runtime_checkable

from cap_contracts.envelope import SimulationTime

from .actor import ActorContext

CORE_ORDER_QUERY_OPERATION: Final = "core.order-query"
CORE_ORDER_QUERY_VERSION: Final = 1
CORE_ORDER_QUERY_CONTRACT: Final = "core.order-query.v1"
CORE_ORDER_QUERY_HTTP_CONTEXT: Final = "bff.core-order-query-context.v1"
_TRACEPARENT = re.compile(
    r"^(?!ff-)([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$"
)

RequestTimeContext: TypeAlias = datetime | SimulationTime
RequestT = TypeVar("RequestT", bound="CoreOrderQueryRequestV1")


class BackendContextError(ValueError):
    """Stable context rejection code that never echoes supplied values."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _required_text(value: object, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise BackendContextError(f"{field.upper()}_REQUIRED")


@dataclass(frozen=True)
class CoreRequestContextV1:
    """Metadata passed to the Core boundary, separate from human authority.

    The BFF actor is carried alongside this object in
    :class:`BoundCoreOrderQueryV1`; it is not copied into Core's metadata-only
    trusted context. A GET with no direct predecessor uses ``causation_id=None``.
    """

    world_id: str
    correlation_id: str
    causation_id: str | None
    trace_id: str
    time_context: RequestTimeContext
    traceparent: str | None = None

    def __post_init__(self) -> None:
        _required_text(self.world_id, "world_id")
        _required_text(self.correlation_id, "correlation_id")
        if self.causation_id is not None:
            _required_text(self.causation_id, "causation_id")
        _required_text(self.trace_id, "trace_id")
        if self.traceparent is not None:
            match = _TRACEPARENT.fullmatch(self.traceparent)
            if (
                match is None
                or match.group(2) == "0" * 32
                or match.group(3) == "0" * 16
                or match.group(1) == "00"
                and len(self.traceparent.split("-")) != 4
                or match.group(2) != self.trace_id
            ):
                raise BackendContextError("TRACE_CONTEXT_INVALID")
        if isinstance(self.time_context, datetime):
            if (
                self.time_context.utcoffset() is None
                or self.time_context.utcoffset() != timedelta(0)
            ):
                raise BackendContextError("UTC_TIME_REQUIRED")
        elif not isinstance(self.time_context, SimulationTime):
            raise BackendContextError("EXPLICIT_TIME_CONTEXT_REQUIRED")


@dataclass(frozen=True)
class TrustedBackendContextV1:
    """Session-derived actor plus typed metadata; never built from raw headers."""

    actor: ActorContext
    metadata: CoreRequestContextV1

    def __post_init__(self) -> None:
        if not isinstance(self.actor, ActorContext):
            raise BackendContextError("SESSION_ACTOR_REQUIRED")
        if not isinstance(self.metadata, CoreRequestContextV1):
            raise BackendContextError("TRUSTED_CONTEXT_REQUIRED")
        _required_text(self.actor.actor_id, "actor_id")
        _required_text(self.actor.environment_id, "environment_id")
        if self.actor.derived_from != "SESSION":
            raise BackendContextError("SESSION_ACTOR_REQUIRED")
        if self.actor.world_id != self.metadata.world_id:
            raise BackendContextError("ACTOR_WORLD_SCOPE_MISMATCH")


@runtime_checkable
class CoreOrderQueryRequestV1(Protocol):
    """Structural view of the canonical Core request; BFF does not copy schema."""

    @property
    def contract_version(self) -> str: ...

    @property
    def order_id(self) -> str: ...


@dataclass(frozen=True)
class BoundCoreOrderQueryV1(Generic[RequestT]):
    """Exact operation/request/context binding for a backend transport adapter."""

    operation_id: str
    operation_version: int
    request: RequestT
    context: TrustedBackendContextV1


def bind_core_order_query_v1(
    request: RequestT,
    *,
    request_world_id: str | None,
    trusted_context: TrustedBackendContextV1,
    operation_id: str = CORE_ORDER_QUERY_OPERATION,
    operation_version: int = CORE_ORDER_QUERY_VERSION,
) -> BoundCoreOrderQueryV1[RequestT]:
    """Fail closed unless request, operation and trusted world context agree."""
    if not isinstance(trusted_context, TrustedBackendContextV1):
        raise BackendContextError("TRUSTED_CONTEXT_REQUIRED")
    if not isinstance(request, CoreOrderQueryRequestV1):
        raise BackendContextError("QUERY_REQUEST_REQUIRED")
    if (
        operation_id != CORE_ORDER_QUERY_OPERATION
        or type(operation_version) is not int
        or operation_version != CORE_ORDER_QUERY_VERSION
        or request.contract_version != CORE_ORDER_QUERY_CONTRACT
    ):
        raise BackendContextError("OPERATION_VERSION_MISMATCH")
    _required_text(request_world_id, "world_id")
    if request_world_id != trusted_context.metadata.world_id:
        raise BackendContextError("WORLD_SCOPE_MISMATCH")
    if trusted_context.metadata.traceparent is None:
        raise BackendContextError("TRACE_CONTEXT_REQUIRED")
    return BoundCoreOrderQueryV1(
        operation_id=CORE_ORDER_QUERY_OPERATION,
        operation_version=CORE_ORDER_QUERY_VERSION,
        request=request,
        context=trusted_context,
    )
