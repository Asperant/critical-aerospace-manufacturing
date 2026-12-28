from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from cap_demo_runtime import core_api
from cap_service_auth import ServiceAuthError
from fastapi.testclient import TestClient
from manufacturing_core.rca_operational_context import (
    RcaOperationalContextRequestV1,
    RcaOperationalContextResultV1,
)

ROOT = Path(__file__).resolve().parents[3]
CONTRACT_FIXTURE = json.loads(
    (
        ROOT
        / "services/manufacturing-core/contracts/v1/rca-operational-context.contract-test.json"
    ).read_text(encoding="utf-8")
)
SCOPE = "core.rca-operational-context.read"
URL = "/internal/v1/rca-operational-context/query"


def _request_body() -> dict[str, Any]:
    return {
        "contract_version": "core.rca-operational-context.v1",
        "incident_id": "fixture-incident-1",
        "world_id": "fixture-primary-world",
        "simulation_run_id": "fixture-run-1",
        "branch_id": "fixture-main-branch",
        "base_revision": "fixture-core-revision-1",
    }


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
    def __init__(self, principal: _Principal | Exception) -> None:
        self.principal = principal

    def verify(self, _token: str) -> _Principal:
        if isinstance(self.principal, Exception):
            raise self.principal
        return self.principal


def _setup_api(
    monkeypatch: pytest.MonkeyPatch,
    *,
    principal: _Principal | Exception,
    seen_permissions: list[frozenset[str]] | None = None,
) -> TestClient:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_SERVICE_AUTH_ISSUER", "http://keycloak.invalid/issuer")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    monkeypatch.setattr(core_api, "_connect", lambda _settings: nullcontext(object()))

    def fake_query(
        _conn: object,
        request: RcaOperationalContextRequestV1,
        *,
        trusted_permissions: frozenset[str],
    ) -> RcaOperationalContextResultV1:
        assert request.incident_id == "fixture-incident-1"
        if seen_permissions is not None:
            seen_permissions.append(trusted_permissions)
        return RcaOperationalContextResultV1.model_validate(CONTRACT_FIXTURE)

    monkeypatch.setattr(core_api, "query_rca_operational_context_v1", fake_query)
    return TestClient(core_api.create_app())


def test_core_rca_context_http_accepts_exact_reader_client_and_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_permissions: list[frozenset[str]] = []
    client = _setup_api(
        monkeypatch,
        principal=_Principal("cap-ai-core-reader", frozenset({SCOPE})),
        seen_permissions=seen_permissions,
    )
    response = client.post(
        URL,
        json=_request_body(),
        headers={"Authorization": "Bearer valid-token"},
    )
    assert response.status_code == 200
    assert response.json() == CONTRACT_FIXTURE
    assert seen_permissions == [frozenset({SCOPE})]


def test_core_rca_context_http_rejects_missing_or_invalid_bearer_with_401(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _setup_api(
        monkeypatch,
        principal=_Principal("cap-ai-core-reader", frozenset({SCOPE})),
    )
    missing = client.post(URL, json=_request_body())
    assert missing.status_code == 401

    invalid_client = _setup_api(
        monkeypatch,
        principal=ServiceAuthError("INVALID_TOKEN"),
    )
    invalid = invalid_client.post(
        URL,
        json=_request_body(),
        headers={"Authorization": "Bearer bad-token"},
    )
    assert invalid.status_code == 401


@pytest.mark.parametrize(
    ("client_id", "scopes"),
    [
        ("cap-operations-bff", frozenset({SCOPE})),
        ("cap-ai-intelligence", frozenset({SCOPE})),
        ("cap-ai-core-reader", frozenset({"core:order-query:read"})),
        (
            "cap-ai-core-reader",
            frozenset({SCOPE, "core:order-query:read"}),
        ),
    ],
)
def test_core_rca_context_http_rejects_wrong_client_or_scope_with_403(
    monkeypatch: pytest.MonkeyPatch,
    client_id: str,
    scopes: frozenset[str],
) -> None:
    client = _setup_api(
        monkeypatch,
        principal=_Principal(client_id, scopes),
    )
    response = client.post(
        URL,
        json=_request_body(),
        headers={"Authorization": "Bearer valid-token"},
    )
    assert response.status_code == 403


def test_core_rca_context_http_rejects_invalid_payload_with_422(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _setup_api(
        monkeypatch,
        principal=_Principal("cap-ai-core-reader", frozenset({SCOPE})),
    )
    bad_body = _request_body()
    bad_body["extra_field"] = "forbidden"
    response = client.post(
        URL,
        json=bad_body,
        headers={"Authorization": "Bearer valid-token"},
    )
    assert response.status_code == 422
