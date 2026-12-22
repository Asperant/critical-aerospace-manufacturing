from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from operations_bff.actor import ActorContext, Authenticated
from operations_bff.approval_center import ApprovalDecision, ApprovalQuery
from operations_bff.config import SessionConfig
from operations_bff.delegation import HITL_AUDIENCE
from operations_bff.errors import Conflict, PermissionDenied, Unavailable
from operations_bff.hitl_http import HitlApprovalHTTPClient
from operations_bff.session import (
    AuthenticatedIdentity,
    InMemorySessionStore,
    SessionManager,
)

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
SCOPE = {"world_id": "world-1", "run_id": "run-1", "branch_id": "branch-1"}


class Credentials:
    def __init__(self, expected_scope: str) -> None:
        self.expected_scope = expected_scope
        self.calls: list[tuple[str, str]] = []

    def access_token(self, *, audience: str, scope: str) -> str:
        self.calls.append((audience, scope))
        assert audience == HITL_AUDIENCE
        assert scope == self.expected_scope
        return "service-token"


class Signer:
    def issue(self, **claims: Any) -> str:
        assert claims["audience"] == HITL_AUDIENCE
        assert claims["world_id"] == SCOPE["world_id"]
        assert claims["run_id"] == SCOPE["run_id"]
        assert claims["branch_id"] == SCOPE["branch_id"]
        assert claims["subject"] == "human-7"
        return "signed-session-actor"


def authenticated() -> Authenticated:
    manager = SessionManager(InMemorySessionStore(), SessionConfig())
    session = manager.create(
        AuthenticatedIdentity("human-7", "Operator", ("quality-approver",), "ENV-1"),
        NOW,
    )
    return Authenticated(
        session,
        ActorContext("human-7", ("quality-approver",), "ENV-1", "world-1"),
    )


def binding() -> dict[str, Any]:
    return {
        "action_proposal_id": "proposal-1",
        "proposal_revision": "proposal-rev-4",
        "recovery_plan_id": None,
        "recovery_plan_content_digest": None,
        "schedule_candidate_id": None,
        "target": "lot-9",
        "target_revision": "core-rev-16",
        "target_scope": {"target_id": "lot-9", "lot_id": "lot-9"},
        **SCOPE,
        "base_revision": "core-rev-16",
        "expected_revision": "core-rev-16",
        "decision_context_version": "context-3",
        "policy_version": "policy-v5",
        "authority": {
            "risk_class": "L3",
            "policy_id": "policy-1",
            "policy_version": "policy-v5",
            "action_id": "hold-lot",
            "action_version": 2,
            "variant": None,
            "authority_level": "L3",
            "decision": "HUMAN_REQUIRED",
            "reason_code": "quality-excursion",
            "hard_human_required": True,
            "dual_approval_required": False,
            "required_approver_roles": ["quality-approver"],
            "required_approval_count": 1,
        },
    }


def hitl_summary() -> dict[str, Any]:
    return {
        "approval_request_id": "approval-1",
        "request_revision": 1,
        "requester_id": "automation-7",
        "created_at": "2026-12-11T08:00:00Z",
        "expires_at": "2026-12-11T10:00:00Z",
        "status": "PENDING",
        "binding_sha256": "a" * 64,
        "binding": binding(),
    }


def adapter(
    handler, *, decide: bool = False
) -> tuple[HitlApprovalHTTPClient, list[httpx.Request], Credentials, Credentials]:
    requests: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    read = Credentials("hitl:approval:read")
    write = Credentials("hitl:approval:decide")
    client = HitlApprovalHTTPClient(
        base_url="http://hitl-approval:8080",
        **SCOPE,
        read_credentials=read,
        decide_credentials=write,
        actor_signer=Signer(),
        http_client=httpx.Client(transport=httpx.MockTransport(wrapped)),
        clock=lambda: NOW,
    )
    return client, requests, read, write


def test_list_uses_exact_service_scope_and_signed_session_context() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "schema_version": "approval-requests-page.v1",
                "actor_id": "human-7",
                "scope": SCOPE,
                "status_filter": "PENDING",
                "items": [hitl_summary()],
                "page": {"limit": 10, "next_cursor": None},
                "generated_at": "2026-12-11T09:00:00Z",
                "correlation_id": "corr-1",
            },
        )

    reader, requests, read, _ = adapter(handler)
    actor = ActorContext("human-7", ("quality-approver",), "ENV-1", "world-1")
    query = ApprovalQuery("PENDING", 10, None, actor, authenticated(), "corr-1")
    result = reader.list_approvals(query)
    assert result["items"][0]["binding"] == binding()
    request = requests[0]
    assert request.headers["Authorization"] == "Bearer service-token"
    assert request.headers["X-Cap-Actor-Context"] == "signed-session-actor"
    assert request.headers["X-Correlation-ID"] == "corr-1"
    assert read.calls == [(HITL_AUDIENCE, "hitl:approval:read")]


def test_list_rejects_cross_world_response_and_forbidden_scope() -> None:
    def wrong_world(request: httpx.Request) -> httpx.Response:
        del request
        page = {
            "schema_version": "approval-requests-page.v1",
            "actor_id": "human-7",
            "scope": {**SCOPE, "world_id": "world-other"},
            "status_filter": "PENDING",
            "items": [],
            "page": {"limit": 10, "next_cursor": None},
            "generated_at": "2026-12-11T09:00:00Z",
            "correlation_id": "corr-1",
        }
        return httpx.Response(200, json=page)

    reader, _, _, _ = adapter(wrong_world)
    query = ApprovalQuery(
        "PENDING",
        10,
        None,
        ActorContext("human-7", ("quality-approver",), "ENV-1", "world-1"),
        authenticated(),
        "corr-1",
    )
    with pytest.raises(Unavailable):
        reader.list_approvals(query)

    denied, _, _, _ = adapter(lambda request: httpx.Response(403))
    with pytest.raises(PermissionDenied):
        denied.list_approvals(query)


def test_decision_reloads_binding_and_sends_request_revision_digest_and_reason() -> (
    None
):
    seen_command: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "schema_version": "approval-request.v1",
                    **hitl_summary(),
                    "binding": {
                        **binding(),
                        "expires_at": "2026-12-11T10:00:00Z",
                    },
                    "presentation": {
                        "summary": "Hold lot",
                        "reason": "Quality event",
                        "evidence_refs": [],
                        "counter_evidence_refs": [],
                        "alternatives": [],
                        "unknowns": [],
                        "risk_summary": "L3",
                        "reversibility": "COMPENSATABLE",
                    },
                    "decisions": [],
                },
            )
        import json

        seen_command.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "schema_version": "approval-decision.v1",
                "approval_request_id": "approval-1",
                "request_revision": 1,
                "binding_sha256": "a" * 64,
                "decision_id": "9fa8f81c-3043-4ea8-8ef6-939b7f4d5807",
                "decision": "APPROVED",
                "reason": "Reviewed exact binding",
                "idempotency_key": "decision-1",
                "approver_id": "human-7",
                "approver_role": "quality-approver",
                "policy_version": "policy-v5",
                "decided_at": "2026-12-11T09:00:00Z",
            },
        )

    reader, _, _, decide = adapter(handler)
    command = ApprovalDecision(
        "approval-1",
        "APPROVE",
        1,
        "a" * 64,
        "core-rev-16",
        "policy-v5",
        "decision-1",
        "Reviewed exact binding",
        ActorContext("human-7", ("quality-approver",), "ENV-1", "world-1"),
        authenticated(),
        "corr-2",
        NOW,
    )
    receipt = reader.decide(command)
    assert seen_command == {
        "schema_version": "approval-decision-command.v1",
        "request_revision": 1,
        "binding_sha256": "a" * 64,
        "policy_version": "policy-v5",
        "decision": "APPROVED",
        "reason": "Reviewed exact binding",
        "idempotency_key": "decision-1",
    }
    assert decide.calls == [(HITL_AUDIENCE, "hitl:approval:decide")]
    assert receipt["outcome"] == "RECORDED"
    assert receipt["decision_id"] == "9fa8f81c-3043-4ea8-8ef6-939b7f4d5807"


def test_decision_rejects_stale_binding_before_posting() -> None:
    post_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal post_called
        if request.method == "POST":
            post_called = True
        return httpx.Response(
            200,
            json={
                "schema_version": "approval-request.v1",
                **{
                    **hitl_summary(),
                    "binding_sha256": "b" * 64,
                    "binding": {
                        **binding(),
                        "expires_at": "2026-12-11T10:00:00Z",
                    },
                },
                "presentation": {},
                "decisions": [],
            },
        )

    reader, _, _, _ = adapter(handler)
    command = ApprovalDecision(
        "approval-1",
        "APPROVE",
        1,
        "a" * 64,
        "core-rev-16",
        "policy-v5",
        "decision-1",
        "Reviewed exact binding",
        ActorContext("human-7", ("quality-approver",), "ENV-1", "world-1"),
        authenticated(),
        "corr-2",
        NOW,
    )
    with pytest.raises(Conflict):
        reader.decide(command)
    assert not post_called
