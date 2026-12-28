from __future__ import annotations

from contextlib import nullcontext

import pytest
from cap_demo_runtime import core_api
from fastapi.testclient import TestClient

SCOPE = "core:scheduling-facts:read"
URL = "/internal/v1/worlds/DEMO-WORLD/scheduling-facts"


class _Principal:
    def __init__(self, client_id: str, scopes: frozenset[str]) -> None:
        self.client_id = client_id
        self.scopes = scopes


class _Verifier:
    def __init__(self, principal: _Principal) -> None:
        self.principal = principal

    def verify(self, _token: str) -> _Principal:
        return self.principal


class _Connection:
    def transaction(self):
        return nullcontext()

    def execute(self, *_args):
        return None


def _body():
    return {
        "contract_version": "core.scheduling-facts.v1",
        "world_id": "DEMO-WORLD",
        "branch_id": "PRIMARY",
        "simulation_run_id": "run-1",
        "lot_visit_ids": {"lot-1": "visit-1"},
        "equipment_ids": ["machine-1"],
    }


def _test_client(monkeypatch, principal):
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    monkeypatch.setattr(
        core_api, "_connect", lambda _settings: nullcontext(_Connection())
    )
    return TestClient(core_api.create_app())


def test_authenticated_twin_reads_exact_core_scheduling_facts(monkeypatch):
    principal = _Principal("cap-twin", frozenset({SCOPE}))
    client = _test_client(monkeypatch, principal)
    calls = []

    class _Query:
        def __init__(self, _connection):
            pass

        def read(self, request):
            calls.append(request)
            return {"contract_version": "core.scheduling-facts.v1", "lots": []}

    monkeypatch.setattr(core_api, "SchedulingFactsQueryV1", _Query)
    response = client.post(URL, json=_body(), headers={"Authorization": "Bearer twin"})
    assert response.status_code == 200
    assert response.json()["contract_version"] == "core.scheduling-facts.v1"
    assert calls[0].lot_visit_ids == {"lot-1": "visit-1"}


@pytest.mark.parametrize(
    "principal",
    [
        _Principal("cap-ai-intelligence", frozenset({SCOPE})),
        _Principal("cap-twin", frozenset()),
        _Principal("cap-twin", frozenset({SCOPE, "core:facility-state:read"})),
    ],
)
def test_wrong_client_missing_or_extra_scope_never_queries_core(monkeypatch, principal):
    client = _test_client(monkeypatch, principal)
    calls = []

    class _Query:
        def __init__(self, _connection):
            pass

        def read(self, _request):
            calls.append(True)
            return {}

    monkeypatch.setattr(core_api, "SchedulingFactsQueryV1", _Query)
    response = client.post(URL, json=_body(), headers={"Authorization": "Bearer token"})
    assert response.status_code == 403
    assert calls == []


def test_wrong_world_and_untrusted_identity_headers_are_not_authority(monkeypatch):
    client = _test_client(monkeypatch, _Principal("cap-twin", frozenset({SCOPE})))
    calls = []

    class _Query:
        def __init__(self, _connection):
            pass

        def read(self, _request):
            calls.append(True)
            return {}

    monkeypatch.setattr(core_api, "SchedulingFactsQueryV1", _Query)
    mismatch = client.post(
        URL,
        json={**_body(), "world_id": "OTHER"},
        headers={"Authorization": "Bearer token"},
    )
    assert mismatch.status_code == 409
    unauthorized = client.post(
        URL,
        json=_body(),
        headers={
            "Authorization": "Bearer token",
            "X-Client-Id": "cap-twin",
            "X-Scopes": SCOPE,
        },
    )
    assert unauthorized.status_code == 200
    assert calls == [True]
