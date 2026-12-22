from __future__ import annotations

from contextlib import nullcontext

import pytest
from cap_demo_runtime import core_api
from fastapi.testclient import TestClient

SCOPE = "core:event-history:read"
URL = "/internal/v1/worlds/DEMO-WORLD/event-history/query"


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
        "contract_version": "core.event-history.v1",
        "world_id": "DEMO-WORLD",
        "simulation_run_id": "run-1",
        "branch_id": "PRIMARY",
        "limit": 10,
    }


def _test_client(monkeypatch, principal):
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    monkeypatch.setattr(
        core_api, "_connect", lambda _settings: nullcontext(_Connection())
    )
    return TestClient(core_api.create_app())


def test_authenticated_twin_reads_one_bounded_event_history_page(monkeypatch):
    client = _test_client(monkeypatch, _Principal("cap-twin", frozenset({SCOPE})))
    calls = []

    class _Query:
        def __init__(self, _connection):
            pass

        def read(self, request):
            calls.append(request)
            return {
                "contract_version": "core.event-history.v1",
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "run-1",
                "branch_id": "PRIMARY",
                "records": [],
                "has_more": False,
                "replay_boundary": None,
            }

    monkeypatch.setattr(core_api, "EventHistoryQueryV1", _Query)
    response = client.post(URL, json=_body(), headers={"Authorization": "Bearer twin"})
    assert response.status_code == 200
    assert response.json()["contract_version"] == "core.event-history.v1"
    assert calls[0].simulation_run_id == "run-1"
    assert calls[0].branch_id == "PRIMARY"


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

    monkeypatch.setattr(core_api, "EventHistoryQueryV1", _Query)
    response = client.post(URL, json=_body(), headers={"Authorization": "Bearer token"})
    assert response.status_code == 403
    assert calls == []


def test_wrong_world_and_untrusted_identity_headers_never_select_other_world(
    monkeypatch,
):
    client = _test_client(monkeypatch, _Principal("cap-twin", frozenset({SCOPE})))
    calls = []

    class _Query:
        def __init__(self, _connection):
            pass

        def read(self, _request):
            calls.append(True)
            return {}

    monkeypatch.setattr(core_api, "EventHistoryQueryV1", _Query)
    mismatch = client.post(
        URL,
        json={**_body(), "world_id": "OTHER"},
        headers={"Authorization": "Bearer token"},
    )
    assert mismatch.status_code == 409
    response = client.post(
        URL,
        json=_body(),
        headers={
            "Authorization": "Bearer token",
            "X-Client-Id": "cap-ai-intelligence",
            "X-Scopes": "core:lot:dispatch",
        },
    )
    assert response.status_code == 200
    assert calls == [True]
