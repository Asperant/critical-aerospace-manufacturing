from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from cap_demo_runtime import core_api
from fastapi.testclient import TestClient
from manufacturing_core.identity_snapshot_v1 import SimulatorIdentitySnapshotRequestV1

REQUEST = {
    "contract_version": "core.simulator-identity-snapshot.v1",
    "order_id": "ORDER-001",
    "world_id": "DEMO-WORLD",
    "simulation_run_id": "simrun-001",
    "branch_id": "PRIMARY",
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


class _Connection:
    def transaction(self):
        raise AssertionError(
            "identity snapshot query owns its consistent-read transaction"
        )


@pytest.fixture
def configured_core_identity_api(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, list[SimulatorIdentitySnapshotRequestV1]]:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_SERVICE_AUTH_ISSUER", "http://keycloak.invalid/issuer")
    accepted: list[SimulatorIdentitySnapshotRequestV1] = []
    monkeypatch.setattr(
        core_api,
        "core_service_verifier",
        lambda: _Verifier(
            _Principal(
                "cap-simulator-history", frozenset({"core:simulator-identity:read"})
            )
        ),
    )
    monkeypatch.setattr(
        core_api, "_connect", lambda _settings: nullcontext(_Connection())
    )
    monkeypatch.setattr(core_api, "CoreRepository", lambda _connection: object())

    def query(
        _repository: object, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimpleNamespace:
        accepted.append(request)
        return SimpleNamespace(
            model_dump=lambda *, mode: {
                "contract_version": "core.simulator-identity-snapshot.v1",
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "simrun-001",
                "branch_id": "PRIMARY",
                "core_snapshot_digest": "sha256:" + "0" * 64,
            }
        )

    monkeypatch.setattr(core_api, "query_simulator_identity_snapshot_v1", query)
    return TestClient(core_api.create_app()), accepted


def test_exact_simulator_identity_capability_reads_requested_core_snapshot(
    configured_core_identity_api: tuple[
        TestClient, list[SimulatorIdentitySnapshotRequestV1]
    ],
) -> None:
    client, accepted = configured_core_identity_api

    response = client.post(
        "/v1/simulator/identity-snapshot",
        json=REQUEST,
        headers={"Authorization": "Bearer simulator-history"},
    )

    assert response.status_code == 200
    assert response.json()["contract_version"] == "core.simulator-identity-snapshot.v1"
    assert len(accepted) == 1
    assert accepted[0].model_dump(mode="json") == REQUEST


@pytest.mark.parametrize(
    "principal",
    [
        _Principal("cap-ai-intelligence", frozenset({"core:simulator-identity:read"})),
        _Principal("cap-simulator-history", frozenset()),
        _Principal(
            "cap-simulator-history",
            frozenset(
                {
                    "core:simulator-identity:read",
                    "core:facility-state:read",
                }
            ),
        ),
    ],
)
def test_other_client_missing_scope_or_extra_scope_is_denied_without_query(
    monkeypatch: pytest.MonkeyPatch,
    principal: _Principal,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    called: list[bool] = []
    monkeypatch.setattr(
        core_api,
        "query_simulator_identity_snapshot_v1",
        lambda *_: called.append(True),
    )
    client = TestClient(core_api.create_app())

    response = client.post(
        "/v1/simulator/identity-snapshot",
        json=REQUEST,
        headers={"Authorization": "Bearer token"},
    )

    assert response.status_code == 403
    assert called == []


def test_missing_authentication_and_world_mismatch_have_no_query_effect(
    configured_core_identity_api: tuple[
        TestClient, list[SimulatorIdentitySnapshotRequestV1]
    ],
) -> None:
    client, accepted = configured_core_identity_api

    missing_auth = client.post("/v1/simulator/identity-snapshot", json=REQUEST)
    mismatch = client.post(
        "/v1/simulator/identity-snapshot",
        json={**REQUEST, "world_id": "OTHER-WORLD"},
        headers={"Authorization": "Bearer simulator-history"},
    )

    assert missing_auth.status_code == 401
    assert mismatch.status_code == 409
    assert accepted == []
