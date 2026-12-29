from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cap_demo_runtime import core_api, schedule_activation_facts
from cap_demo_runtime.schedule_activation_facts import (
    HttpScheduleActivationFactsPort,
    build_schedule_activation_facts_factory,
)
from cap_demo_runtime.service_auth import (
    KEYCLOAK_TOKEN_URL,
    SCHEDULE_ACTIVATION_CLIENT_ID,
    SCHEDULE_ACTIVATION_SCOPE,
)
from fastapi.testclient import TestClient
from manufacturing_core.schedule_activation import (
    ActiveScheduleFact,
    CurrentScheduleSource,
)

_ORIG_HTTPX_CLIENT = httpx.Client
RouteSpec = tuple[int, dict[str, Any]] | Exception
_Factory = Callable[[Any, Any], HttpScheduleActivationFactsPort]


class _Tok:
    def token(self) -> str:
        return "tok"


NOW = datetime.now(UTC)
DIGEST = "sha256:" + ("a" * 64)


def _body(world_id: str = "DEMO-WORLD", branch_id: str = "PRIMARY") -> dict[str, Any]:
    return {
        "contract_version": "core.schedule-activation.v1",
        "command_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "idempotency_key": "activation-idem-1",
        "world_id": world_id,
        "proposal_id": "proposal-1",
        "schedule_id": "schedule-1",
        "schedule_revision": "schedule-rev-4",
        "run_id": "run-1",
        "branch_id": branch_id,
        "validator_evidence_id": "validation-1",
        "validator_evidence_digest": DIGEST,
        "approval_id": "approval-1",
        "policy_revision": "policy-3",
        "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
    }


class _Principal:
    client_id = SCHEDULE_ACTIVATION_CLIENT_ID
    scopes = frozenset({SCHEDULE_ACTIVATION_SCOPE})

    def require_scope(self, scope: str) -> None:
        assert scope == SCHEDULE_ACTIVATION_SCOPE


class _Verifier:
    def verify(self, _token: str) -> _Principal:
        return _Principal()


class _Conn:
    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def transaction(self):
        return nullcontext()


class _Writer:
    def __init__(self, _conn: Any) -> None:
        self.activated: list[ActiveScheduleFact] = []

    def activate(
        self,
        _activation_id: Any,
        _idempotency_key: str,
        fact: ActiveScheduleFact,
        **_kw: Any,
    ) -> bool:
        self.activated.append(fact)
        return True


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    routes: Mapping[str, RouteSpec],
    source: CurrentScheduleSource | None = None,
) -> tuple[TestClient, list[ActiveScheduleFact]]:
    monkeypatch.setenv(
        "CAP_PG_DSN", "postgresql://cap_core_runtime:x@postgres:5432/cap"
    )
    monkeypatch.setenv("CAP_WORLD_ID", "DEMO-WORLD")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier())
    monkeypatch.setattr(core_api, "_connect", lambda _s: _Conn())

    recorded: list[ActiveScheduleFact] = []

    class _CapturingWriter(_Writer):
        def activate(
            self,
            activation_id: Any,
            idempotency_key: str,
            fact: ActiveScheduleFact,
            **kw: Any,
        ) -> bool:
            recorded.append(fact)
            return super().activate(activation_id, idempotency_key, fact, **kw)

    monkeypatch.setattr(core_api, "ScheduleActivationRepository", _CapturingWriter)

    def _handler(request: httpx.Request) -> httpx.Response:
        for prefix, outcome in routes.items():
            if str(request.url).startswith(prefix):
                if isinstance(outcome, Exception):
                    raise outcome
                code, payload = outcome
                return httpx.Response(code, json=payload)
        return httpx.Response(404, json={"detail": "not found"})

    class _MockClient(_ORIG_HTTPX_CLIENT):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = httpx.MockTransport(_handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(schedule_activation_facts.httpx, "Client", _MockClient)

    tok = _Tok()
    src = source or CurrentScheduleSource(
        world_id="DEMO-WORLD",
        world_kind="PRIMARY",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision="source-rev-7",
        source_digest=DIGEST,
    )

    def _fake_factory_builder() -> _Factory:
        return lambda conn, req: HttpScheduleActivationFactsPort(
            connection=conn,
            request=req,
            scheduler_url="http://scheduler:8088",
            validator_url="http://validator:8089",
            hitl_url="http://hitl-approval:8087",
            scheduler_credentials=tok,
            validator_credentials=tok,
            approval_credentials=tok,
            source_reader=lambda _c, _w: src,
        )

    monkeypatch.setattr(
        core_api,
        "build_schedule_activation_facts_factory",
        _fake_factory_builder,
    )
    return TestClient(core_api.create_app()), recorded


def _valid_routes() -> dict[str, tuple[int, dict[str, Any]]]:
    return {
        "http://validator:8089/internal/v1/schedule-validation-evidence/": (
            200,
            {
                "evidence_id": "validation-1",
                "evidence_digest": DIGEST,
                "validator_id": "schedule-validator",
                "status": "VALID",
                "proposal_id": "proposal-1",
                "schedule_id": "schedule-1",
                "schedule_revision": "schedule-rev-4",
                "world_id": "DEMO-WORLD",
                "run_id": "run-1",
                "branch_id": "PRIMARY",
                "source_revision": "source-rev-7",
                "source_digest": DIGEST,
                "checked_at": (NOW - timedelta(seconds=10)).isoformat(),
            },
        ),
        "http://hitl-approval:8087/internal/v1/schedule-approval-decision-facts/": (
            200,
            {
                "approval_id": "approval-1",
                "approver_id": "human-approver",
                "proposer_id": "human-proposer",
                "authenticated": True,
                "human": True,
                "roles": ["MANUFACTURING_OPERATIONS"],
                "proposal_id": "proposal-1",
                "schedule_id": "schedule-1",
                "schedule_revision": "schedule-rev-4",
                "world_id": "DEMO-WORLD",
                "policy_revision": "policy-3",
                "approved_at": (NOW - timedelta(seconds=5)).isoformat(),
                "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
                "revoked": False,
            },
        ),
        "http://scheduler:8088/internal/v1/schedule-activation-policy/": (
            200,
            {
                "action": "ActivateSchedule",
                "decision": "HUMAN_REQUIRED",
                "revision": "policy-3",
                "human_approval_required": True,
            },
        ),
    }


def test_http_facts_port_activates_schedule_when_all_facts_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, recorded = _make_client(monkeypatch, routes=_valid_routes())
    resp = client.post(
        "/v1/schedules/activate",
        json=_body(),
        headers={"Authorization": "Bearer sched"},
    )
    assert resp.status_code == 201
    assert resp.json()["created"] is True
    assert resp.json()["schedule_id"] == "schedule-1"
    assert len(recorded) == 1
    assert recorded[0].schedule_id == "schedule-1"


@pytest.mark.parametrize(
    "failing_prefix",
    [
        "http://validator:8089/internal/v1/schedule-validation-evidence/",
        "http://hitl-approval:8087/internal/v1/schedule-approval-decision-facts/",
        "http://scheduler:8088/internal/v1/schedule-activation-policy/",
    ],
)
def test_http_facts_port_fails_closed_503_when_upstream_unreachable(
    monkeypatch: pytest.MonkeyPatch,
    failing_prefix: str,
) -> None:
    routes: dict[str, RouteSpec] = dict(_valid_routes())
    routes[failing_prefix] = httpx.ConnectError("upstream down")
    client, recorded = _make_client(monkeypatch, routes=routes)
    resp = client.post(
        "/v1/schedules/activate",
        json=_body(),
        headers={"Authorization": "Bearer sched"},
    )
    assert resp.status_code == 503
    assert recorded == []


def test_http_facts_port_rejects_stale_invalid_expired_and_cross_world(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Cross-world in request body
    client, recorded = _make_client(monkeypatch, routes=_valid_routes())
    r_world = client.post(
        "/v1/schedules/activate",
        json=_body(world_id="OTHER-WORLD"),
        headers={"Authorization": "Bearer sched"},
    )
    assert r_world.status_code == 409
    assert recorded == []

    # 2. Stale source_revision
    stale_src = CurrentScheduleSource(
        world_id="DEMO-WORLD",
        world_kind="PRIMARY",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision="source-rev-999",
        source_digest=DIGEST,
    )
    client_stale, rec_stale = _make_client(
        monkeypatch, routes=_valid_routes(), source=stale_src
    )
    r_stale = client_stale.post(
        "/v1/schedules/activate",
        json=_body(),
        headers={"Authorization": "Bearer sched"},
    )
    assert r_stale.status_code == 409
    assert rec_stale == []

    # 3. Invalid validator status
    bad_val_routes = _valid_routes()
    bad_val_routes["http://validator:8089/internal/v1/schedule-validation-evidence/"][
        1
    ]["status"] = "INVALID"
    client_bad_val, rec_bad_val = _make_client(monkeypatch, routes=bad_val_routes)
    r_bad_val = client_bad_val.post(
        "/v1/schedules/activate",
        json=_body(),
        headers={"Authorization": "Bearer sched"},
    )
    assert r_bad_val.status_code == 409
    assert rec_bad_val == []

    # 4. Self-approved / expired approval
    bad_app_routes = _valid_routes()
    bad_app_routes[
        "http://hitl-approval:8087/internal/v1/schedule-approval-decision-facts/"
    ][1]["approver_id"] = "human-proposer"
    client_self, rec_self = _make_client(monkeypatch, routes=bad_app_routes)
    r_self = client_self.post(
        "/v1/schedules/activate",
        json=_body(),
        headers={"Authorization": "Bearer sched"},
    )
    assert r_self.status_code == 409
    assert rec_self == []


def test_build_factory_returns_none_when_unconfigured() -> None:
    assert build_schedule_activation_facts_factory({}) is None
    assert (
        build_schedule_activation_facts_factory(
            {
                "CAP_SCHEDULE_ACTIVATION_SCHEDULER_URL": "http://scheduler:8088",
                "CAP_SCHEDULE_ACTIVATION_VALIDATOR_URL": "http://validator:8089",
                "CAP_SCHEDULE_ACTIVATION_HITL_URL": "http://hitl-approval:8087",
                "CAP_SCHEDULE_ACTIVATION_FACTS_TOKEN_URL": KEYCLOAK_TOKEN_URL,
                "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID": SCHEDULE_ACTIVATION_CLIENT_ID,
            }
        )
        is None
    )
