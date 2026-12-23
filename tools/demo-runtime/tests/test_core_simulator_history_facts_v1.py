from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from cap_demo_runtime import core_api
from cap_demo_runtime.service_auth import (
    CORE_AUDIENCE,
    KEYCLOAK_TOKEN_URL,
    ServiceAuthConfigError,
    SimulatorHistoryCoreLifecycleCredentials,
    simulator_history_core_lifecycle_credentials,
)
from fastapi.testclient import TestClient
from manufacturing_core.simulator_history_facts_v1 import (
    SimulatorHistoryFactsRequestV1,
)

SCOPE = "core:simulator-history-lifecycle:read"
CLIENT_ID = "cap-simulator-history-core-lifecycle-reader"
REQUEST = {
    "contract_version": "core.simulator-history-facts.v1",
    "order_id": "ORDER-1",
    "order_revision": "order-r4",
    "lot_id": "LOT-1",
    "lot_revision": "lot-r8",
    "route_id": "ROUTE-1",
    "route_revision": "route-r3",
    "dispatch_id": "DISPATCH-1",
    "world_id": "DEMO-WORLD",
    "simulation_run_id": "simrun-sha256:" + "a" * 64,
    "branch_id": "PRIMARY",
}
LIFECYCLE_CREDENTIAL_ENV = {
    "CAP_CORE_HISTORY_FACTS_CLIENT_ID": CLIENT_ID,
    "CAP_CORE_HISTORY_FACTS_TOKEN_URL": KEYCLOAK_TOKEN_URL,
    "CAP_CORE_HISTORY_FACTS_SCOPE": SCOPE,
    "CAP_CORE_HISTORY_FACTS_CLIENT_SECRET": "test-secret",
}


class _Principal:
    def __init__(self, client_id: str, scopes: frozenset[str]) -> None:
        self.client_id = client_id
        self.scopes = scopes

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            from cap_service_auth import ServiceAuthError

            raise ServiceAuthError("SCOPE_REQUIRED")

    def require_exact_scopes(self, scopes: frozenset[str]) -> None:
        if self.scopes != scopes:
            from cap_service_auth import ServiceAuthError

            raise ServiceAuthError("SCOPE_SET_MISMATCH")


class _Verifier:
    def __init__(self, principal: _Principal) -> None:
        self.principal = principal

    def verify(self, _token: str) -> _Principal:
        return self.principal


def _client(monkeypatch: pytest.MonkeyPatch, principal: _Principal) -> TestClient:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_WORLD_ID", "DEMO-WORLD")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    monkeypatch.setattr(core_api, "_connect", lambda _settings: nullcontext(object()))
    return TestClient(core_api.create_app())


def test_authenticated_reader_gets_exact_bound_core_facts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(monkeypatch, _Principal(CLIENT_ID, frozenset({SCOPE})))
    calls: list[tuple[SimulatorHistoryFactsRequestV1, str]] = []

    def query(
        _connection: object,
        request: SimulatorHistoryFactsRequestV1,
        *,
        expected_world_id: str,
    ):
        calls.append((request, expected_world_id))
        return SimpleNamespace(
            model_dump=lambda **_kwargs: {
                "contract_version": "core.simulator-history-facts.v1"
            }
        )

    monkeypatch.setattr(core_api, "query_simulator_history_facts_v1", query)
    response = client.post(
        "/internal/v1/simulator-history/lifecycle-dispatch-facts",
        json=REQUEST,
        headers={"Authorization": "Bearer history-reader"},
    )
    assert response.status_code == 200
    assert response.json()["contract_version"] == "core.simulator-history-facts.v1"
    assert calls[0][0].model_dump(mode="json") == REQUEST
    assert calls[0][1] == "DEMO-WORLD"


@pytest.mark.parametrize(
    "principal",
    [
        _Principal("cap-simulator-history", frozenset({SCOPE})),
        _Principal(CLIENT_ID, frozenset()),
        _Principal(CLIENT_ID, frozenset({SCOPE, "core:simulator-identity:read"})),
    ],
)
def test_wrong_client_missing_or_extra_scope_fails_before_query(
    monkeypatch: pytest.MonkeyPatch, principal: _Principal
) -> None:
    client = _client(monkeypatch, principal)
    called: list[bool] = []
    monkeypatch.setattr(
        core_api,
        "query_simulator_history_facts_v1",
        lambda *_args, **_kwargs: called.append(True),
    )
    response = client.post(
        "/internal/v1/simulator-history/lifecycle-dispatch-facts",
        json=REQUEST,
        headers={"Authorization": "Bearer history-reader"},
    )
    assert response.status_code == 403
    assert called == []


def test_missing_auth_and_wrong_world_have_no_query_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(monkeypatch, _Principal(CLIENT_ID, frozenset({SCOPE})))
    called: list[bool] = []
    monkeypatch.setattr(
        core_api,
        "query_simulator_history_facts_v1",
        lambda *_args, **_kwargs: called.append(True),
    )
    missing_auth = client.post(
        "/internal/v1/simulator-history/lifecycle-dispatch-facts", json=REQUEST
    )
    mismatch = client.post(
        "/internal/v1/simulator-history/lifecycle-dispatch-facts",
        json={**REQUEST, "world_id": "OTHER-WORLD"},
        headers={"Authorization": "Bearer history-reader"},
    )
    assert missing_auth.status_code == 401
    assert mismatch.status_code == 409
    assert called == []


def test_client_credentials_factory_binds_only_the_dedicated_exact_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import cap_demo_runtime.service_auth as service_auth

    captured: dict[str, object] = {}

    class Provider:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

        def token(self) -> str:
            return "history-facts-token"

    monkeypatch.setattr(service_auth, "ClientCredentialsProvider", Provider)
    credentials = simulator_history_core_lifecycle_credentials(LIFECYCLE_CREDENTIAL_ENV)
    assert isinstance(credentials, SimulatorHistoryCoreLifecycleCredentials)
    assert captured["client_id"] == CLIENT_ID
    assert captured["token_url"] == KEYCLOAK_TOKEN_URL
    assert captured["scopes"] == frozenset({SCOPE})
    assert captured["secret_env"] == "CAP_CORE_HISTORY_FACTS_CLIENT_SECRET"
    assert credentials.access_token(audience=CORE_AUDIENCE, scope=SCOPE) == (
        "history-facts-token"
    )
    with pytest.raises(
        ServiceAuthConfigError, match="CORE_SIMULATOR_HISTORY_BINDING_REJECTED"
    ):
        credentials.access_token(audience=CORE_AUDIENCE, scope="core:lot:dispatch")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CAP_CORE_HISTORY_FACTS_CLIENT_ID", "cap-simulator-history"),
        ("CAP_CORE_HISTORY_FACTS_SCOPE", "core:*"),
        ("CAP_CORE_HISTORY_FACTS_TOKEN_URL", "http://attacker/token"),
        ("CAP_CORE_HISTORY_FACTS_CLIENT_SECRET", ""),
    ],
)
def test_client_credentials_factory_rejects_noncanonical_grant_bindings(
    name: str, value: str
) -> None:
    with pytest.raises(ServiceAuthConfigError):
        simulator_history_core_lifecycle_credentials(
            {**LIFECYCLE_CREDENTIAL_ENV, name: value}
        )
