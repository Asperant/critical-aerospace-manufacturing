"""Bind trusted HTTP context to the existing Core order-query v1 operation.

This module is an internal adapter boundary. It declares no route, header, or
wire payload. The caller must supply context already derived by server-side
authentication/transport middleware; this value object does not authenticate
its caller. Context fields are metadata only: ``core.order-query.v1`` remains
the canonical Core read contract and is not a world-specific projection.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final, TypeAlias

from cap_contracts.envelope import SimulationTime

from manufacturing_core.query_v1 import (
    CONTRACT_VERSION,
    OrderQueryRequestV1,
    OrderQueryResultV1,
    query_order_v1,
)

if TYPE_CHECKING:
    from manufacturing_core.repository import CoreRepository

CORE_ORDER_QUERY_OPERATION: Final = "core.order-query"
CORE_ORDER_QUERY_VERSION: Final = 1
CORE_ORDER_QUERY_CONTRACT: Final = CONTRACT_VERSION
CORE_ORDER_QUERY_HTTP_CONTEXT: Final = "bff.core-order-query-context.v1"
_W3C_TRACEPARENT = re.compile(
    r"^(?!ff-)([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$"
)
RequestTimeContext: TypeAlias = datetime | SimulationTime


class CoreHttpContextError(ValueError):
    """Context rejection with a stable code and no echoed caller values."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def trace_id_from_traceparent(value: object) -> str:
    """Validate the supported W3C traceparent form and return its TraceID."""
    if not isinstance(value, str):
        raise CoreHttpContextError("TRACE_CONTEXT_REQUIRED")
    match = _W3C_TRACEPARENT.fullmatch(value)
    if (
        match is None
        or match.group(2) == "0" * 32
        or match.group(3) == "0" * 16
        or (match.group(1) == "00" and len(value.split("-")) != 4)
    ):
        raise CoreHttpContextError("TRACE_CONTEXT_INVALID")
    return match.group(2)


def _required_text(value: object, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise CoreHttpContextError(f"{field.upper()}_REQUIRED")


@dataclass(frozen=True)
class TrustedCoreHttpContext:
    """Server-derived request metadata; never construct this from raw headers.

    ``world_id`` is compared exactly to the HTTP request's explicit world
    selector. Correlation, causation, trace and clock values are retained as
    received. A UTC ``datetime`` must be aware at offset zero; simulation time
    uses the shared, run-bound ``SimulationTime`` contract. The object carries
    no actor, role or permission claims and does not grant authorization.
    """

    world_id: str
    correlation_id: str
    causation_id: str | None
    trace_id: str
    time_context: RequestTimeContext
    traceparent: str | None = None
    source_timestamp: datetime | None = None
    received_at: datetime | None = None

    def __post_init__(self) -> None:
        _required_text(self.world_id, "world_id")
        _required_text(self.correlation_id, "correlation_id")
        if self.causation_id is not None:
            _required_text(self.causation_id, "causation_id")
        _required_text(self.trace_id, "trace_id")
        if self.traceparent is not None and (
            trace_id_from_traceparent(self.traceparent) != self.trace_id
        ):
            raise CoreHttpContextError("TRACE_CONTEXT_MISMATCH")
        for name, value in (
            ("source_timestamp", self.source_timestamp),
            ("received_at", self.received_at),
        ):
            if value is not None and (
                value.utcoffset() is None or value.utcoffset() != timedelta(0)
            ):
                raise CoreHttpContextError(f"{name.upper()}_UTC_REQUIRED")
        if isinstance(self.time_context, datetime):
            if (
                self.time_context.utcoffset() is None
                or self.time_context.utcoffset() != timedelta(0)
            ):
                raise CoreHttpContextError("UTC_TIME_REQUIRED")
        elif not isinstance(self.time_context, SimulationTime):
            raise CoreHttpContextError("EXPLICIT_TIME_CONTEXT_REQUIRED")


@dataclass(frozen=True)
class BoundCoreOrderQueryV1:
    """Validated internal binding passed from HTTP ingress to Core query."""

    request: OrderQueryRequestV1
    context: TrustedCoreHttpContext


def bind_core_order_query_v1(
    *,
    operation_id: str,
    operation_version: int,
    request: OrderQueryRequestV1,
    request_world_id: str | None,
    trusted_context: TrustedCoreHttpContext,
) -> BoundCoreOrderQueryV1:
    """Fail closed unless the registered query and trusted world context match."""
    if not isinstance(request, OrderQueryRequestV1):
        raise CoreHttpContextError("QUERY_REQUEST_REQUIRED")
    if not isinstance(trusted_context, TrustedCoreHttpContext):
        raise CoreHttpContextError("TRUSTED_CONTEXT_REQUIRED")
    if (
        operation_id != CORE_ORDER_QUERY_OPERATION
        or type(operation_version) is not int
        or operation_version != CORE_ORDER_QUERY_VERSION
        or request.contract_version != CORE_ORDER_QUERY_CONTRACT
    ):
        raise CoreHttpContextError("OPERATION_VERSION_MISMATCH")
    _required_text(request_world_id, "world_id")
    if request_world_id != trusted_context.world_id:
        raise CoreHttpContextError("WORLD_SCOPE_MISMATCH")
    return BoundCoreOrderQueryV1(request=request, context=trusted_context)


def execute_core_order_query_v1(
    repository: CoreRepository, bound: BoundCoreOrderQueryV1
) -> OrderQueryResultV1:
    """Run the existing read-only query with trusted correlation telemetry."""
    return query_order_v1(
        repository,
        bound.request,
        correlation_id=bound.context.correlation_id,
    )
