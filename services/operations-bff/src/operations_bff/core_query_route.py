"""Authenticated BFF route for the exact read-only Core Order Query."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import propagate, trace

from .actor import authenticate_request, derive_actor_context
from .backend_context import (
    CoreRequestContextV1,
    TrustedBackendContextV1,
    bind_core_order_query_v1,
)
from .core_order_query import CoreOrderQueryHTTPClient
from .errors import BadRequest, PermissionDenied, Unavailable
from .session import SessionManager

ORDER_QUERY_ROLES = frozenset(
    {
        "ops-controller",
        "scheduling-engineer",
        "quality-engineer",
        "maintenance-engineer",
        "process-engineer",
        "ops-manager",
        "auditor",
    }
)


@dataclass(frozen=True)
class CoreOrderQueryRequest:
    contract_version: str
    order_id: str


def mount_core_order_query_route(
    app: FastAPI,
    *,
    sessions: SessionManager,
    client: CoreOrderQueryHTTPClient,
    core_world_id: str,
    clock: Callable[[], datetime],
) -> None:
    """Mount a session-gated, exact-world proxy; browser identity is never forwarded."""
    if not core_world_id.strip():
        raise ValueError("Core world id is required")

    def get_core_order(world_id: str, order_id: str, request: Request) -> JSONResponse:
        if world_id != core_world_id:
            raise BadRequest("World is not available to this BFF deployment")
        authenticated = authenticate_request(
            sessions,
            method="GET",
            cookies=request.cookies,
            headers=request.headers,
            now=clock(),
            world_id=world_id,
        )
        actor = derive_actor_context(authenticated.session, world_id)
        if not set(actor.roles).intersection(ORDER_QUERY_ROLES):
            raise PermissionDenied("User is not authorized for Core Order Query")
        correlation_id = getattr(request.state, "correlation_id", None)
        if not isinstance(correlation_id, str) or not correlation_id.strip():
            raise Unavailable("BFF correlation context is unavailable")
        source_timestamp = clock()
        if source_timestamp.utcoffset() != UTC.utcoffset(source_timestamp):
            raise Unavailable("BFF clock is not UTC")

        tracer = trace.get_tracer("operations-bff.core-order-query")
        with tracer.start_as_current_span("bff.core-order-query") as span:
            carrier: dict[str, str] = {}
            propagate.inject(carrier)
            traceparent = carrier.get("traceparent")
            span_context = span.get_span_context()
            if not traceparent or not span_context.is_valid:
                raise Unavailable("BFF trace context is unavailable")
            trace_id = f"{span_context.trace_id:032x}"
            trusted = TrustedBackendContextV1(
                actor=actor,
                metadata=CoreRequestContextV1(
                    world_id=world_id,
                    correlation_id=correlation_id,
                    causation_id=None,
                    trace_id=trace_id,
                    traceparent=traceparent,
                    time_context=source_timestamp,
                ),
            )
            request_contract = CoreOrderQueryRequest(
                contract_version="core.order-query.v1",
                order_id=order_id,
            )
            try:
                bound = bind_core_order_query_v1(
                    request_contract,
                    request_world_id=world_id,
                    trusted_context=trusted,
                )
                result = client.query(bound)
            except ValueError as exc:
                raise BadRequest("Core query context is invalid") from exc
            except Exception as exc:
                raise Unavailable("Core Order Query is unavailable") from exc

        return JSONResponse(
            {
                "contract_version": "bff.core-order-query-response.v1",
                "data": result.payload,
                "context": {
                    "world_id": world_id,
                    "correlation_id": correlation_id,
                    "causation_id": None,
                    "trace_id": trace_id,
                    "traceparent": result.traceparent,
                    "source_timestamp": result.source_timestamp.isoformat().replace(
                        "+00:00", "Z"
                    ),
                    "core_processed_at": result.core_processed_at.isoformat().replace(
                        "+00:00", "Z"
                    ),
                },
            },
            headers={"Cache-Control": "no-store"},
        )

    app.add_api_route(
        "/v1/core/worlds/{world_id}/orders/{order_id}",
        get_core_order,
        methods=["GET"],
        name="getCoreOrderQuery",
        operation_id="getCoreOrderQuery",
        response_class=JSONResponse,
    )
