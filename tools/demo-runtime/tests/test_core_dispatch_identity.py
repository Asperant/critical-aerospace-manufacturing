from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from cap_demo_runtime import core_api
from fastapi.testclient import TestClient

DISPATCH = {
    "command_type": "DispatchLot",
    "command_version": 1,
    "command_id": "33333333-3333-4333-8333-333333333333",
    "idempotency_key": "dispatch-001",
    "world_id": "DEMO-WORLD",
    "correlation_id": "corr-003",
    "causation_id": "plan-003",
    "target": {"entity_type": "Lot", "entity_id": "LOT-001"},
    "expected": {"expected_revision": "lot-r3"},
    "operation_id": "OP-001",
    "resource_id": "CNC-001",
}


class _Principal:
    def __init__(self, client_id: str, scopes: frozenset[str]) -> None:
        self.client_id = client_id
        self.scopes = scopes

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            from cap_service_auth import ServiceAuthError

            raise ServiceAuthError("SCOPE_REQUIRED")


class _Verifier:
    def verify(self, token: str) -> _Principal:
        principals = {
            "dispatch": _Principal(
                "cap-automation-dispatch", frozenset({"core:lot:dispatch"})
            ),
            "dispatch-no-scope": _Principal("cap-automation-dispatch", frozenset()),
            "dispatch-extra-scope": _Principal(
                "cap-automation-dispatch",
                frozenset({"core:lot:dispatch", "core:facility-state:read"}),
            ),
            "twin": _Principal("cap-twin", frozenset({"core:lot:dispatch"})),
            "ai-dispatch-scope": _Principal(
                "cap-ai-intelligence", frozenset({"core:lot:dispatch"})
            ),
        }
        if token not in principals:
            from cap_service_auth import ServiceAuthError

            raise ServiceAuthError("INVALID_TOKEN")
        return principals[token]


@pytest.fixture
def core_test_client(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, list[tuple[str, ...]]]:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_CORE_PERMISSIONS", "core.lot.place_hold")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier())
    permissions: list[tuple[str, ...]] = []

    class _TransitionService:
        def __init__(self, _connection: object) -> None:
            pass

        def dispatch_lot(
            self,
            supplied: tuple[str, ...],
            _command: object,
            *,
            resource_available: bool,
            expected_world_id: str,
        ) -> SimpleNamespace:
            permissions.append(supplied)
            assert resource_available is True
            assert expected_world_id == "DEMO-WORLD"
            return SimpleNamespace(
                command_id="33333333-3333-4333-8333-333333333333",
                outcome_id="outcome-1",
                status=SimpleNamespace(value="ACCEPTED"),
                world_id="DEMO-WORLD",
                correlation_id="corr-003",
                effect_verification=SimpleNamespace(value="VERIFIED"),
                error_code=None,
                detail="accepted",
            )

    monkeypatch.setattr(core_api, "CoreTransitionService", _TransitionService)
    monkeypatch.setattr(core_api, "_connect", lambda _settings: nullcontext(object()))
    monkeypatch.setattr(
        core_api, "_event_id", lambda _connection, _command_id: "event-1"
    )
    return TestClient(core_api.create_app()), permissions


def test_dispatch_permission_is_derived_from_exact_authenticated_client_and_scope(
    core_test_client: tuple[TestClient, list[tuple[str, ...]]],
) -> None:
    client, permissions = core_test_client
    response = client.post(
        "/v1/commands", json=DISPATCH, headers={"Authorization": "Bearer dispatch"}
    )

    assert response.status_code == 200
    assert permissions == [("core.lot.dispatch",)]


def test_wp_ai_006_ai_principal_cannot_dispatch_even_with_the_exact_capability_scope(
    core_test_client: tuple[TestClient, list[tuple[str, ...]]],
) -> None:
    client, permissions = core_test_client

    response = client.post(
        "/v1/commands",
        json=DISPATCH,
        headers={"Authorization": "Bearer ai-dispatch-scope"},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Core authorization denied"}
    assert permissions == []


@pytest.mark.parametrize(
    ("token", "status"),
    [
        (None, 401),
        ("Bearer dispatch-no-scope", 403),
        ("Bearer dispatch-extra-scope", 403),
        ("Bearer twin", 403),
    ],
)
def test_dispatch_authentication_denial_has_no_core_call_or_caller_grant(
    core_test_client: tuple[TestClient, list[tuple[str, ...]]],
    token: str | None,
    status: int,
) -> None:
    client, permissions = core_test_client
    headers = {} if token is None else {"Authorization": token}

    response = client.post("/v1/commands", json=DISPATCH, headers=headers)

    assert response.status_code == status
    assert permissions == []


def test_caller_supplied_permission_fields_are_rejected(
    core_test_client: tuple[TestClient, list[tuple[str, ...]]],
) -> None:
    client, permissions = core_test_client
    response = client.post(
        "/v1/commands",
        json={**DISPATCH, "permissions": ["core.lot.dispatch", "*"]},
        headers={"Authorization": "Bearer dispatch"},
    )

    assert response.status_code == 400
    assert permissions == []
