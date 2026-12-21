from contextlib import suppress
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from operations_bff.backend_context import CORE_ORDER_QUERY_HTTP_CONTEXT
from operations_bff.config import COOKIE_NAME, SessionConfig
from operations_bff.core_order_query import CoreOrderQueryHTTPClient
from operations_bff.core_query_route import mount_core_order_query_route
from operations_bff.errors import BffError
from operations_bff.session import (
    AuthenticatedIdentity,
    InMemorySessionStore,
    SessionManager,
)


class _Tokens:
    def token(self) -> str:
        return "opaque-bff-token"


@pytest.fixture
def rig():
    with suppress(Exception):
        trace.set_tracer_provider(TracerProvider())
    now = datetime(2026, 12, 21, 12, tzinfo=UTC)
    sessions = SessionManager(InMemorySessionStore(), SessionConfig())
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"X-Core-Processed-At": "2026-12-21T12:00:01Z"},
            json={
                "contract_version": "core.order-query.v1",
                "order": {"id": "ORDER-1"},
                "request_context": {
                    "context_version": CORE_ORDER_QUERY_HTTP_CONTEXT,
                    "world_id": "WORLD-1",
                    "correlation_id": request.headers["x-correlation-id"],
                    "causation_id": None,
                    "trace_id": request.headers["traceparent"].split("-")[1],
                    "traceparent": request.headers["traceparent"],
                    "source_timestamp": request.headers["x-source-timestamp"],
                    "core_processed_at": "2026-12-21T12:00:01Z",
                },
            },
        )

    outbound = httpx.Client(transport=httpx.MockTransport(handle))
    app = FastAPI()

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        request.state.correlation_id = "corr-bff-1"
        return await call_next(request)

    @app.exception_handler(BffError)
    def bff_error(_request: Request, error: BffError):
        from fastapi.responses import JSONResponse

        return JSONResponse(error.envelope("corr-bff-1"), status_code=error.status)

    mount_core_order_query_route(
        app,
        sessions=sessions,
        client=CoreOrderQueryHTTPClient(
            base_url="http://demo-core:8081",
            token_provider=_Tokens(),
            client=outbound,
        ),
        core_world_id="WORLD-1",
        clock=lambda: now,
    )
    client = TestClient(app)
    identity = AuthenticatedIdentity("USER-1", "Operator", ("ops-controller",), "ENV-1")
    record = sessions.create(identity, now)
    client.cookies.set(COOKIE_NAME, record.session_id)
    return client, requests, sessions, now


def test_authorized_session_calls_core_with_separate_trace_correlation_and_time(
    rig,
) -> None:
    client, requests, _sessions, _now = rig
    response = client.get("/v1/core/worlds/WORLD-1/orders/ORDER-1")

    assert response.status_code == 200
    assert response.json()["context"]["correlation_id"] == "corr-bff-1"
    assert response.json()["context"]["trace_id"] != "corr-bff-1"
    assert response.json()["context"]["source_timestamp"] == "2026-12-21T12:00:00Z"
    assert response.json()["context"]["core_processed_at"] == "2026-12-21T12:00:01Z"
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == "Bearer opaque-bff-token"
    assert (
        requests[0].headers["traceparent"].split("-")[1]
        == response.json()["context"]["trace_id"]
    )
    assert "x-actor" not in requests[0].headers
    assert "x-user-id" not in requests[0].headers


@pytest.mark.parametrize(
    "role",
    [(), ("platform-admin",), ("unknown-role",)],
)
def test_anonymous_and_unauthorized_sessions_do_not_reach_core(rig, role) -> None:
    client, requests, sessions, now = rig
    if role:
        record = sessions.create(
            AuthenticatedIdentity("USER-2", "Other", role, "ENV-1"), now
        )
        client.cookies.set(COOKIE_NAME, record.session_id)
    else:
        client.cookies.clear()

    response = client.get("/v1/core/worlds/WORLD-1/orders/ORDER-1")
    assert response.status_code in {401, 403}
    assert requests == []


def test_spoofed_actor_header_and_cross_world_are_rejected(rig) -> None:
    client, requests, _sessions, _now = rig
    spoofed = client.get(
        "/v1/core/worlds/WORLD-1/orders/ORDER-1",
        headers={"X-Actor-ID": "USER-ADMIN"},
    )
    wrong_world = client.get("/v1/core/worlds/WORLD-2/orders/ORDER-1")
    assert spoofed.status_code == 400
    assert wrong_world.status_code == 400
    assert requests == []
