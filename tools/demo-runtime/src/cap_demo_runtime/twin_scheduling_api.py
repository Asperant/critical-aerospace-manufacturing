"""Authenticated HTTP transport for Twin SchedulingSnapshot v1.

The transport accepts identity and scopes only from a verified bearer token.
Snapshot production remains injected from the current Twin projection; this
module neither creates manufacturing facts nor treats request headers as
authority.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Final
from uuid import uuid4

from cap_service_auth import (
    ServiceAuthError,
    ServiceTokenVerifier,
    bearer_token,
)
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from opentelemetry import metrics, trace
from operational_twin.scheduling_snapshot import (
    SCHEDULING_SNAPSHOT_READ,
    ReadScopeDenied,
    SnapshotQueryError,
    TwinQueryAPI,
)
from operational_twin.scheduling_snapshot_http import (
    CONTRACT_VERSION,
    OPERATION_ID,
    OPERATION_VERSION,
    ROUTE_PATH,
    TrustedTwinQueryContextV1,
    TwinQueryBindingError,
    TwinSchedulingSnapshotQueryRequestV1,
    bind_twin_scheduling_snapshot_query_v1,
    execute_twin_scheduling_snapshot_query_v1,
)
from starlette.types import Lifespan

SCHEDULING_SNAPSHOT_CLIENT_ID: Final = "cap-ai-intelligence"
CORRELATION_HEADER: Final = "X-Correlation-ID"
_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_LOGGER = logging.getLogger("digital-twin-service.scheduling-snapshot")
_HTTP_DURATION = metrics.get_meter("digital-twin-service").create_histogram(
    "twin.scheduling_snapshot.http.duration",
    unit="s",
    description="Twin SchedulingSnapshot HTTP request duration",
)


def _correlation_id(value: str | None) -> str:
    if isinstance(value, str) and _CORRELATION_ID.fullmatch(value):
        return value
    return uuid4().hex


def _trace_id(fallback: str) -> str:
    context = trace.get_current_span().get_span_context()
    return f"{context.trace_id:032x}" if context.is_valid else fallback


def _snapshot_is_current(snapshot: dict[str, object]) -> bool:
    freshness = snapshot.get("freshness")
    if not isinstance(freshness, dict) or freshness.get("status") != "FRESH":
        return False
    valid_until = freshness.get("valid_until")
    if not isinstance(valid_until, str):
        return False
    try:
        expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
    except ValueError:
        return False
    return expiry.tzinfo is not None and expiry > datetime.now(UTC)


def create_twin_scheduling_snapshot_app(
    *,
    api: TwinQueryAPI,
    token_verifier: ServiceTokenVerifier,
    expected_audience: str,
    lifespan: Lifespan[FastAPI] | None = None,
) -> FastAPI:
    """Create the internal read-only route around the approved query contract.

    ``expected_audience`` must be the resource audience provisioned for Twin by
    the service-client catalog. The verifier independently pins issuer,
    audience, signing keys, and its allowed-client set.
    """
    if not isinstance(expected_audience, str) or not expected_audience.strip():
        raise ValueError("Twin service audience is required")

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return JSONResponse({"status": "LIVE"}, headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def observe(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        correlation_id = _correlation_id(request.headers.get(CORRELATION_HEADER))
        request.state.correlation_id = correlation_id
        started = time.perf_counter()
        status = 500
        operation = "unmatched"
        try:
            response = await call_next(request)
            status = response.status_code
            route = request.scope.get("route")
            operation = getattr(route, "operation_id", None) or operation
            response.headers[CORRELATION_HEADER] = correlation_id
            response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            duration = max(0.0, time.perf_counter() - started)
            trace_id = _trace_id(correlation_id)
            _HTTP_DURATION.record(
                duration,
                {
                    "operation": operation,
                    "status": str(status),
                },
            )
            _LOGGER.info(
                "Twin scheduling snapshot request completed",
                extra={
                    "event_name": "twin.scheduling_snapshot.http.completed",
                    "correlation_id": correlation_id,
                    "trace_id": trace_id,
                    "operation": operation,
                    "http_status": status,
                    "duration_seconds": duration,
                },
            )

    @app.get(ROUTE_PATH, operation_id=OPERATION_ID)
    def get_scheduling_snapshot_v1(
        world_id: str,
        request: Request,
    ) -> JSONResponse:
        try:
            principal = token_verifier.verify(
                bearer_token(request.headers.get("authorization"))
            )
        except ServiceAuthError as exc:
            raise HTTPException(
                status_code=(503 if exc.code == "SIGNING_KEYS_UNAVAILABLE" else 401),
                detail="authenticated service required",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

        if principal.expires_at <= datetime.now(UTC):
            raise HTTPException(
                status_code=401,
                detail="authenticated service required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if (
            principal.client_id != SCHEDULING_SNAPSHOT_CLIENT_ID
            or principal.audience != expected_audience
            or principal.scopes != frozenset({SCHEDULING_SNAPSHOT_READ})
        ):
            raise HTTPException(
                status_code=403, detail="SchedulingSnapshot read denied"
            )

        trusted_context = TrustedTwinQueryContextV1(
            service_identity=principal.client_id,
            authorized_scopes=principal.scopes,
            world_id=world_id,
            correlation_id=request.state.correlation_id,
            trace_id=_trace_id(request.state.correlation_id),
        )
        query = TwinSchedulingSnapshotQueryRequestV1(
            contract_version=CONTRACT_VERSION,
            world_id=world_id,
        )
        try:
            bound = bind_twin_scheduling_snapshot_query_v1(
                query,
                operation_id=OPERATION_ID,
                operation_version=OPERATION_VERSION,
                path_world_id=world_id,
                trusted_context=trusted_context,
            )
            snapshot = execute_twin_scheduling_snapshot_query_v1(api, bound)
        except ReadScopeDenied as exc:
            raise HTTPException(
                status_code=403, detail="SchedulingSnapshot read denied"
            ) from exc
        except TwinQueryBindingError as exc:
            raise HTTPException(
                status_code=409, detail="SchedulingSnapshot query rejected"
            ) from exc
        except SnapshotQueryError as exc:
            raise HTTPException(
                status_code=503, detail="SchedulingSnapshot unavailable"
            ) from exc

        if not _snapshot_is_current(snapshot):
            raise HTTPException(
                status_code=503, detail="SchedulingSnapshot unavailable"
            )

        return JSONResponse(snapshot, headers={"Cache-Control": "no-store"})

    return app
