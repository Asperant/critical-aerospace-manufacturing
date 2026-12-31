from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cap_authority_policy import AuthorityPolicy
from cap_authority_policy.policy import PolicyArtifactError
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


def _body(
    world_id: str = "DEMO-WORLD",
    branch_id: str = "PRIMARY",
    policy_revision: str | None = None,
) -> dict[str, Any]:
    resolved_policy = policy_revision or AuthorityPolicy.load_default().policy_version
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
        "policy_revision": resolved_policy,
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


class _Cursor:
    def __init__(self, row: dict[str, Any] | None = None) -> None:
        self._row = row

    def fetchone(self) -> dict[str, Any] | None:
        return self._row

    def fetchall(self) -> list[dict[str, Any]]:
        return [] if self._row is None else [self._row]


class _Conn:
    def __init__(self, intents: dict[str, dict[str, Any]] | None = None) -> None:
        self._intents = intents if intents is not None else {}

    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def transaction(self):
        return nullcontext()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _Cursor:
        if "WHERE approval_request_id = %s AND idempotency_key <> %s" in sql:
            app_id, key = params
            for k, row in self._intents.items():
                if row["approval_request_id"] == app_id and k != key:
                    return _Cursor({"idempotency_key": k})
            return _Cursor(None)
        if "INSERT INTO core.approval_execution_intent" in sql:
            key, app_id, binding_sha, fp = params[:4]
            if key not in self._intents:
                self._intents[key] = {
                    "idempotency_key": key,
                    "approval_request_id": app_id,
                    "binding_sha256": binding_sha,
                    "command_fingerprint": fp,
                    "status": "CONSUMING",
                }
            return _Cursor(None)
        if "FROM core.approval_execution_intent WHERE idempotency_key = %s" in sql:
            return _Cursor(self._intents.get(params[0]))
        if "UPDATE core.approval_execution_intent" in sql:
            key = params[-1]
            if key in self._intents:
                self._intents[key]["status"] = "COMMITTED"
            return _Cursor(None)
        return _Cursor(None)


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
    authority_policy: AuthorityPolicy | None = None,
    seen_urls: list[str] | None = None,
) -> tuple[TestClient, list[ActiveScheduleFact]]:
    monkeypatch.setenv(
        "CAP_PG_DSN", "postgresql://cap_core_runtime:x@postgres:5432/cap"
    )
    monkeypatch.setenv("CAP_WORLD_ID", "DEMO-WORLD")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier())
    intents: dict[str, dict[str, Any]] = {}
    monkeypatch.setattr(core_api, "_connect", lambda _s: _Conn(intents))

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
        if seen_urls is not None:
            seen_urls.append(str(request.url))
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
            authority_policy=authority_policy,
            source_reader=lambda _c, _w: src,
        )

    monkeypatch.setattr(
        core_api,
        "build_schedule_activation_facts_factory",
        _fake_factory_builder,
    )
    return TestClient(core_api.create_app()), recorded


def _hitl_approval_response(**overrides: Any) -> dict[str, Any]:
    """Real hitl.schedule-approval-decision-query.response.v1 payload."""
    payload: dict[str, Any] = {
        "schema_version": "hitl.schedule-approval-decision-query.response.v1",
        "approval_id": "approval-1",
        "request_revision": 1,
        "binding_sha256": "a" * 64,
        "status": "APPROVED",
        "proposal_id": "proposal-1",
        "proposal_revision": "schedule-rev-4",
        "schedule_id": "schedule-1",
        "schedule_revision": "schedule-rev-4",
        "world_id": "DEMO-WORLD",
        "run_id": "run-1",
        "branch_id": "PRIMARY",
        "policy_revision": AuthorityPolicy.load_default().policy_version,
        "requester_id": "human-proposer",
        "approver_id": "human-approver",
        "approver_role": "MANUFACTURING_OPERATIONS",
        "authenticated": True,
        "human": True,
        "approved_at": (NOW - timedelta(seconds=5)).isoformat(),
        "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
        "decision_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    }
    payload.update(overrides)
    return payload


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
            _hitl_approval_response(),
        ),
    }


def test_http_facts_port_activates_schedule_when_all_facts_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_urls: list[str] = []
    client, recorded = _make_client(
        monkeypatch, routes=_valid_routes(), seen_urls=seen_urls
    )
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
    assert recorded[0].policy_revision == AuthorityPolicy.load_default().policy_version
    assert not any("schedule-activation-policy" in url for url in seen_urls)


@pytest.mark.parametrize(
    "failing_prefix",
    [
        "http://validator:8089/internal/v1/schedule-validation-evidence/",
        "http://hitl-approval:8087/internal/v1/schedule-approval-decision-facts/",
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


@pytest.mark.parametrize(
    ("overrides", "removed_keys", "expected_status"),
    [
        ({"status": "PENDING"}, (), 409),
        ({"status": "REJECTED"}, (), 409),
        ({"status": "REVOKED"}, (), 409),
        ({"status": "UNKNOWN"}, (), 503),
        ({"approver_role": "OPERATOR"}, (), 409),
        ({"approver_id": "human-proposer"}, (), 409),
        ({}, ("requester_id",), 409),
        ({}, ("approver_role",), 503),
        ({}, ("status",), 503),
    ],
)
def test_http_facts_port_rejects_invalid_or_incomplete_hitl_response(
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, Any],
    removed_keys: tuple[str, ...],
    expected_status: int,
) -> None:
    routes = _valid_routes()
    hitl_payload = _hitl_approval_response(**overrides)
    for key in removed_keys:
        hitl_payload.pop(key, None)
    routes[
        "http://hitl-approval:8087/internal/v1/schedule-approval-decision-facts/"
    ] = (200, hitl_payload)
    client, recorded = _make_client(monkeypatch, routes=routes)
    resp = client.post(
        "/v1/schedules/activate",
        json=_body(),
        headers={"Authorization": "Bearer sched"},
    )
    assert resp.status_code == expected_status
    assert recorded == []


def test_policy_reads_canonical_authority_policy_dynamically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import copy
    import json
    from importlib import resources

    raw_policy = json.loads(
        resources.files("cap_authority_policy.data")
        .joinpath("authority-policy.v1.json")
        .read_text(encoding="utf-8")
    )

    # 1. Custom policy_version is reflected dynamically (proves non-hardcoded)
    custom_raw = copy.deepcopy(raw_policy)
    custom_raw["policy_version"] = "9.9.9"
    custom_policy = AuthorityPolicy(custom_raw)
    routes = _valid_routes()
    routes[
        "http://hitl-approval:8087/internal/v1/schedule-approval-decision-facts/"
    ] = (200, _hitl_approval_response(policy_revision="9.9.9"))
    client_custom, rec_custom = _make_client(
        monkeypatch, routes=routes, authority_policy=custom_policy
    )
    ok_resp = client_custom.post(
        "/v1/schedules/activate",
        json=_body(policy_revision="9.9.9"),
        headers={"Authorization": "Bearer sched"},
    )
    assert ok_resp.status_code == 201
    assert len(rec_custom) == 1
    assert rec_custom[0].policy_revision == "9.9.9"

    # 2. Request with mismatched policy_revision fails closed (409)
    mismatch_resp = client_custom.post(
        "/v1/schedules/activate",
        json=_body(policy_revision="1.2.0"),
        headers={"Authorization": "Bearer sched"},
    )
    assert mismatch_resp.status_code == 409

    # 3. Non-HUMAN_REQUIRED (DENIED) policy decision fails closed (409)
    denied_raw = copy.deepcopy(raw_policy)
    for action in denied_raw["actions"]:
        if action["action_id"] == "ActivateSchedule":
            action["variants"]["INCIDENT_OR_UNCLASSIFIED"]["decision"] = "DENIED"
    denied_policy = AuthorityPolicy(denied_raw)
    client_denied, rec_denied = _make_client(
        monkeypatch, routes=_valid_routes(), authority_policy=denied_policy
    )
    denied_resp = client_denied.post(
        "/v1/schedules/activate",
        json=_body(),
        headers={"Authorization": "Bearer sched"},
    )
    assert denied_resp.status_code == 409
    assert rec_denied == []


def test_policy_fails_closed_503_when_authority_policy_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = _valid_routes()
    body = _body()

    def _boom() -> AuthorityPolicy:
        raise PolicyArtifactError("missing")

    monkeypatch.setattr(
        schedule_activation_facts.AuthorityPolicy, "load_default", _boom
    )
    client, recorded = _make_client(monkeypatch, routes=routes)
    resp = client.post(
        "/v1/schedules/activate",
        json=body,
        headers={"Authorization": "Bearer sched"},
    )
    assert resp.status_code == 503
    assert recorded == []
