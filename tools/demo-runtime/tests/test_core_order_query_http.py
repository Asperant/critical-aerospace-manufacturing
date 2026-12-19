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
def order_query_api(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_SERVICE_AUTH_ISSUER", "http://keycloak.invalid/issuer")
    monkeypatch.setattr(
        core_api,
        "core_service_verifier",
        lambda: _Verifier(_Principal("cap-ai-intelligence", frozenset({SCOPE}))),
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
        headers={
            "Authorization": "Bearer ai-order-reader",
            "X-Correlation-ID": "trace-order-query-1",
        },
    )

    assert response.status_code == 200
    assert response.json()["contract_version"] == "core.order-query.v1"
    assert response.json()["order"] == {"id": "ORDER-001", "revision": "order-r4"}
    assert len(accepted) == 1
    assert accepted[0].request.order_id == "ORDER-001"
    assert accepted[0].context.world_id == "DEMO-WORLD"
    assert accepted[0].context.correlation_id == "trace-order-query-1"


@pytest.mark.parametrize(
    "principal",
    [
        _Principal("cap-twin", frozenset({SCOPE})),
        _Principal("cap-ai-intelligence", frozenset()),
        _Principal(
            "cap-ai-intelligence",
            frozenset({SCOPE, "core:lot:dispatch"}),
        ),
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

    response = client.get(URL, headers={"Authorization": "Bearer token"})

    assert response.status_code == 403
    assert queried == []


def test_missing_auth_and_world_mismatch_never_query_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(
        core_api,
        "core_service_verifier",
        lambda: _Verifier(_Principal("cap-ai-intelligence", frozenset({SCOPE}))),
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
        lambda: _Verifier(_Principal("cap-ai-intelligence", frozenset({SCOPE}))),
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

    response = client.get(URL, headers={"Authorization": "Bearer token"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Core order query unavailable"}
