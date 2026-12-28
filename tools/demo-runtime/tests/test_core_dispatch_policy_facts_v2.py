from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from cap_demo_runtime import core_api
from fastapi.testclient import TestClient

SCOPE = "core:dispatch-policy-facts:read"
URL = "/internal/v2/worlds/world-1/dispatch-policy-facts"
SELECTORS = {
    "world_id": "world-1",
    "environment_id": "demo",
    "proposal_id": "proposal-1",
    "proposal_revision": "proposal-r4",
    "plan_id": "plan-1",
    "plan_digest": "sha256:" + "a" * 64,
    "lot_id": "lot-1",
}


class _Principal:
    def __init__(self, client_id, scopes):
        self.client_id = client_id
        self.scopes = scopes

    def require_scope(self, scope):
        if scope not in self.scopes:
            from cap_service_auth import ServiceAuthError

            raise ServiceAuthError("SCOPE_REQUIRED")

    def require_exact_scopes(self, scopes):
        if self.scopes != scopes:
            from cap_service_auth import ServiceAuthError

            raise ServiceAuthError("SCOPE_SET_MISMATCH")


class _Verifier:
    def __init__(self, principal):
        self.principal = principal

    def verify(self, _token):
        return self.principal


def _client(monkeypatch, principal):
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_ENVIRONMENT", "demo")
    monkeypatch.setenv("CAP_WORLD_ID", "world-1")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    connection = SimpleNamespace(transaction=lambda: nullcontext())
    monkeypatch.setattr(core_api, "_connect", lambda _settings: nullcontext(connection))
    return TestClient(core_api.create_app())


def test_authenticated_policy_reader_gets_exact_core_fact_cut(monkeypatch):
    principal = _Principal("cap-automation-policy-reader", frozenset({SCOPE}))
    client = _client(monkeypatch, principal)
    calls = []

    def query(_connection, request, *, deployment_environment_id):
        calls.append((request, deployment_environment_id))
        return SimpleNamespace(
            model_dump=lambda **_kwargs: {
                "contract_version": "core.dispatch-policy-facts.v2"
            }
        )

    monkeypatch.setattr(core_api, "query_core_dispatch_policy_facts_v2", query)
    response = client.get(
        URL, params=SELECTORS, headers={"Authorization": "Bearer reader"}
    )
    assert response.status_code == 200
    assert response.json()["contract_version"] == "core.dispatch-policy-facts.v2"
    assert calls[0][0].model_dump() == SELECTORS
    assert calls[0][1] == "demo"


@pytest.mark.parametrize(
    "principal",
    [
        _Principal("cap-automation-dispatch", frozenset({SCOPE})),
        _Principal("cap-ai-intelligence", frozenset({SCOPE})),
        _Principal("cap-automation-policy-reader", frozenset()),
        _Principal(
            "cap-automation-policy-reader", frozenset({SCOPE, "core:lot:dispatch"})
        ),
    ],
)
def test_wrong_identity_or_scope_never_queries_core(monkeypatch, principal):
    client = _client(monkeypatch, principal)
    calls = []
    monkeypatch.setattr(
        core_api,
        "query_core_dispatch_policy_facts_v2",
        lambda *_args, **_kwargs: calls.append(True),
    )
    response = client.get(
        URL, params=SELECTORS, headers={"Authorization": "Bearer token"}
    )
    assert response.status_code == 403
    assert calls == []


def test_wrong_world_and_extra_selectors_are_rejected_before_query(monkeypatch):
    client = _client(
        monkeypatch,
        _Principal("cap-automation-policy-reader", frozenset({SCOPE})),
    )
    calls = []
    monkeypatch.setattr(
        core_api,
        "query_core_dispatch_policy_facts_v2",
        lambda *_args, **_kwargs: calls.append(True),
    )
    wrong_world = client.get(
        URL,
        params={**SELECTORS, "world_id": "world-other"},
        headers={"Authorization": "Bearer reader"},
    )
    extra = client.get(
        URL,
        params={**SELECTORS, "operation_id": "op-1"},
        headers={"Authorization": "Bearer reader"},
    )
    assert wrong_world.status_code == 422
    assert extra.status_code == 422
    assert calls == []
