from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from cap_demo_runtime import core_api
from cap_service_auth import ServiceAuthError
from fastapi.testclient import TestClient
from manufacturing_core.http_context import BoundCoreOrderQueryV1
from manufacturing_core.query_v1 import QueryReferenceError

SCOPE = "core:order-query:read"
URL = "/internal/v1/worlds/DEMO-WORLD/orders/ORDER-001"
TRACE_ID = "0123456789abcdef0123456789abcdef"
TRACEPARENT = f"00-{TRACE_ID}-0123456789abcdef-01"


def context_headers(**overrides: str) -> dict[str, str]:
    result = {
        "X-CAP-Context-Version": "bff.core-order-query-context.v1",
        "X-Correlation-ID": "corr-order-query-1",
        "traceparent": TRACEPARENT,
        "X-Source-Timestamp": "2026-12-21T10:00:00Z",
    }
    result.update(overrides)
    return result


class _Principal:
    def __init__(self, client_id: str, scopes: frozenset[str]) -> None:
        self.client_id = client_id
        self.scopes = scopes

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            raise ServiceAuthError("SCOPE_REQUIRED")

    def require_exact_scopes(self, scopes: frozenset[str]) -> None:
        if self.scopes != scopes:
            raise ServiceAuthError("SCOPE_SET_MISMATCH")


class _Verifier:
    def __init__(self, principal: _Principal) -> None:
        self.principal = principal

    def verify(self, _token: str) -> _Principal:
        return self.principal


class _Connection:
    def transaction(self):
        return nullcontext()


@pytest.fixture
def order_query_api(monkeypatch: pytest.MonkeyPatch, request):
    client_id = getattr(request, "param", "cap-ai-core-reader")
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_SERVICE_AUTH_ISSUER", "http://keycloak.invalid/issuer")
    monkeypatch.setattr(
        core_api,
        "core_service_verifier",
        lambda: _Verifier(_Principal(client_id, frozenset({SCOPE}))),
    )
    monkeypatch.setattr(
        core_api, "_connect", lambda _settings: nullcontext(_Connection())
    )
    monkeypatch.setattr(core_api, "CoreRepository", lambda _connection: object())
    bound_requests: list[BoundCoreOrderQueryV1] = []

    def execute(_repository: object, bound: BoundCoreOrderQueryV1):
        bound_requests.append(bound)
        return SimpleNamespace(
            model_dump=lambda *, mode: {
                "contract_version": "core.order-query.v1",
                "order": {"id": "ORDER-001", "revision": "order-r4"},
                "route": {"id": "ROUTE-001", "revision": "route-r2"},
                "lots": [],
                "components": [],
                "equipment": [],
            }
        )

    monkeypatch.setattr(core_api, "execute_core_order_query_v1", execute)
    return TestClient(core_api.create_app()), bound_requests


def test_authenticated_exact_capability_queries_core_order_closure(
    order_query_api,
) -> None:
    client, accepted = order_query_api

    response = client.get(
        URL,
        headers={"Authorization": "Bearer ai-order-reader", **context_headers()},
    )

    assert response.status_code == 200
    assert response.json()["contract_version"] == "core.order-query.v1"
    assert response.json()["order"] == {"id": "ORDER-001", "revision": "order-r4"}
    assert len(accepted) == 1
    assert accepted[0].request.order_id == "ORDER-001"
    assert accepted[0].context.world_id == "DEMO-WORLD"
    assert accepted[0].context.correlation_id == "corr-order-query-1"
    assert accepted[0].context.trace_id == TRACE_ID
    assert (
        accepted[0].context.source_timestamp.isoformat() == "2026-12-21T10:00:00+00:00"
    )
    assert accepted[0].context.received_at is not None
    assert response.json()["request_context"]["trace_id"] == TRACE_ID
    assert response.json()["request_context"]["correlation_id"] != TRACE_ID
    assert response.headers["x-core-processed-at"]


@pytest.mark.parametrize("order_query_api", ["cap-operations-bff"], indirect=True)
def test_bff_exact_capability_queries_order_and_preserves_causation(
    order_query_api,
) -> None:
    client, accepted = order_query_api
    response = client.get(
        URL,
        headers={
            "Authorization": "Bearer bff-order-reader",
            **context_headers(**{"X-Causation-ID": "command-42"}),
        },
    )
    assert response.status_code == 200
    assert accepted[0].context.causation_id == "command-42"


@pytest.mark.parametrize("order_query_api", ["cap-operations-bff"], indirect=True)
def test_bff_order_query_capability_cannot_dispatch(order_query_api) -> None:
    client, _accepted = order_query_api
    response = client.post(
        "/v1/commands",
        headers={"Authorization": "Bearer bff-order-reader"},
        json={
            "command_type": "DispatchLot",
            "command_version": 1,
            "command_id": "33333333-3333-4333-8333-333333333333",
            "idempotency_key": "must-not-dispatch",
            "world_id": "DEMO-WORLD",
            "correlation_id": "corr-1",
            "causation_id": None,
            "target": {"entity_type": "Lot", "entity_id": "LOT-001"},
            "expected": {"expected_revision": "lot-r1"},
            "operation_id": "OP-001",
            "resource_id": "CNC-001",
        },
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    "principal",
    [
        _Principal("cap-twin", frozenset({SCOPE})),
        _Principal("cap-ai-intelligence", frozenset({SCOPE})),
        _Principal("cap-ai-intelligence", frozenset()),
        _Principal(
            "cap-ai-intelligence",
            frozenset({SCOPE, "core:lot:dispatch"}),
        ),
        _Principal("cap-operations-bff", frozenset({SCOPE, "core:lot:dispatch"})),
    ],
)
def test_other_client_missing_or_overbroad_capability_is_denied(
    monkeypatch: pytest.MonkeyPatch, principal: _Principal
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    queried: list[bool] = []
    monkeypatch.setattr(
        core_api,
        "execute_core_order_query_v1",
        lambda *_: queried.append(True),
    )
    client = TestClient(core_api.create_app())

    response = client.get(
        URL, headers={"Authorization": "Bearer token", **context_headers()}
    )

    assert response.status_code == 403
    assert queried == []


@pytest.mark.parametrize(
    "headers",
    [
        {"X-CAP-Context-Version": "bff.core-order-query-context.v1"},
        {"X-Correlation-ID": "corr-1"},
        {"traceparent": TRACEPARENT},
        {"X-Source-Timestamp": "2026-12-21T10:00:00Z"},
        context_headers(**{"X-CAP-Context-Version": "bff.context.v0"}),
        context_headers(
            **{"traceparent": "00-00000000000000000000000000000000-0123456789abcdef-01"}
        ),
        context_headers(**{"X-Source-Timestamp": "2026-12-21T13:00:00+03:00"}),
    ],
)
def test_missing_or_invalid_http_context_is_rejected(
    order_query_api, headers: dict[str, str]
) -> None:
    client, accepted = order_query_api
    response = client.get(
        URL, headers={"Authorization": "Bearer ai-order-reader", **headers}
    )
    assert response.status_code == 422
    assert accepted == []


def test_missing_auth_and_world_mismatch_never_query_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(
        core_api,
        "core_service_verifier",
        lambda: _Verifier(_Principal("cap-ai-core-reader", frozenset({SCOPE}))),
    )
    queried: list[bool] = []
    monkeypatch.setattr(
        core_api,
        "execute_core_order_query_v1",
        lambda *_: queried.append(True),
    )
    client = TestClient(core_api.create_app())

    unauthenticated = client.get(URL)
    wrong_world = client.get(
        "/internal/v1/worlds/OTHER/orders/ORDER-001",
        headers={"Authorization": "Bearer token"},
    )

    assert unauthenticated.status_code == 401
    assert wrong_world.status_code == 409
    assert queried == []


def test_incomplete_core_order_closure_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(
        core_api,
        "core_service_verifier",
        lambda: _Verifier(_Principal("cap-ai-core-reader", frozenset({SCOPE}))),
    )
    monkeypatch.setattr(
        core_api,
        "_connect",
        lambda _settings: nullcontext(_Connection()),
    )
    monkeypatch.setattr(core_api, "CoreRepository", lambda _connection: object())

    def missing_order(*_args):
        raise QueryReferenceError("ORDER_NOT_FOUND")

    monkeypatch.setattr(core_api, "execute_core_order_query_v1", missing_order)
    client = TestClient(core_api.create_app())

    response = client.get(
        URL, headers={"Authorization": "Bearer token", **context_headers()}
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Core order query unavailable"}
