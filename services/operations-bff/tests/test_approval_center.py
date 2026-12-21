from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from operations_bff.api import create_app
from operations_bff.approval_center import (
    ApprovalCenterService,
    ApprovalDecision,
    ApprovalQuery,
)
from operations_bff.config import COOKIE_NAME, CSRF_HEADER, CookieSettings
from operations_bff.session import (
    AuthenticatedIdentity,
    InMemorySessionStore,
    SessionManager,
)

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
IDENTITY = AuthenticatedIdentity("human-7", "Operator", ("quality-approver",), "ENV-1")


def binding() -> dict[str, Any]:
    return {
        "action_proposal_id": "proposal-1",
        "proposal_revision": "proposal-rev-4",
        "recovery_plan_id": "plan-2",
        "recovery_plan_content_digest": "sha256-2",
        "schedule_candidate_id": None,
        "target": "lot-9",
        "target_revision": "core-rev-16",
        "target_scope": {"target_id": "lot-9", "lot_id": "lot-9"},
        "world_id": "world-1",
        "run_id": "run-1",
        "branch_id": "branch-1",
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
            "decision": "DUAL_APPROVAL_REQUIRED",
            "reason_code": "quality-excursion",
            "hard_human_required": True,
            "dual_approval_required": True,
            "required_approver_roles": ["quality-approver", "quality-lead"],
            "required_approval_count": 2,
        },
    }


def summary() -> dict[str, Any]:
    return {
        "approval_request_id": "approval-1",
        "request_revision": 1,
        "binding_sha256": "a" * 64,
        "status": "PENDING",
        "requester_id": "requester-3",
        "created_at": "2026-12-11T08:00:00Z",
        "expires_at": "2026-12-11T10:00:00Z",
        "binding": binding(),
    }


class Reader:
    def __init__(self) -> None:
        self.query: ApprovalQuery | None = None
        self.decision: ApprovalDecision | None = None
        self.fail = False

    def list_approvals(self, query: ApprovalQuery):
        self.query = query
        if self.fail:
            raise RuntimeError("unavailable")
        return {
            "contract_version": "bff.approvals-query.v1",
            "status_filter": query.status,
            "items": [summary()],
            "page": {"limit": query.limit, "next_cursor": None},
            "generated_at": "2026-12-11T09:00:00Z",
            "correlation_id": query.correlation_id,
        }

    def get_approval(self, approval_request_id: str, query: ApprovalQuery):
        del query
        if approval_request_id != "approval-1":
            return None
        return {
            **summary(),
            "presentation": {
                "summary": "Place the lot on hold",
                "reason": "Quality excursion requires review",
                "evidence_refs": ["quality-event-1"],
                "counter_evidence_refs": [],
                "alternatives": [],
                "unknowns": [],
                "risk_summary": "L3 quality action",
                "reversibility": "COMPENSATABLE",
            },
            "audit_records": [
                {
                    "record_id": "audit-1",
                    "decision": "APPROVED",
                    "actor_id": "requester-3",
                    "actor_type": "HUMAN",
                    "role": "quality-approver",
                    "recorded_at": "2026-12-11T08:00:00Z",
                    "binding_sha256": "a" * 64,
                    "reason": "Reviewed the bound context",
                }
            ],
        }

    def decide(self, decision: ApprovalDecision):
        self.decision = decision
        if self.fail:
            raise RuntimeError("unavailable")
        return {
            "contract_version": "bff.approval-decision-receipt.v1",
            "approval_request_id": decision.approval_request_id,
            "outcome": "RECORDED",
            "request_revision": decision.request_revision,
            "binding_sha256": decision.binding_sha256,
            "decision_id": "decision-1",
            "decision": "APPROVED" if decision.decision == "APPROVE" else "REJECTED",
            "reason": decision.reason,
            "idempotency_key": decision.idempotency_key,
            "acted_as": {
                "actor_id": decision.actor.actor_id,
                "derived_from": "SESSION",
            },
            "policy_version": "policy-v5",
            "recorded_at": "2026-12-11T09:00:00Z",
            "correlation_id": decision.correlation_id,
        }


class Rig:
    def __init__(self) -> None:
        self.reader = Reader()
        self.manager = SessionManager(InMemorySessionStore())
        self.app = create_app(
            self.manager,
            cookie=CookieSettings(same_site="lax"),
            clock=lambda: NOW,
            approval_center=ApprovalCenterService(self.reader),
        )
        self.client = TestClient(self.app, base_url="https://testserver")
        self.session = self.manager.create(IDENTITY, NOW)
        self.client.cookies.set(COOKIE_NAME, self.session.session_id)


def test_list_and_detail_preserve_exact_binding_risk_and_audit_context() -> None:
    rig = Rig()
    response = rig.client.get("/v1/approvals?status=PENDING&limit=10")
    assert response.status_code == 200
    assert response.json()["items"][0]["binding"] == binding()
    assert (
        rig.reader.query is not None
        and rig.reader.query.actor.actor_id == IDENTITY.subject
    )
    assert rig.reader.query.actor.derived_from == "SESSION"
    detail = rig.client.get("/v1/approvals/approval-1")
    assert detail.status_code == 200
    assert detail.json()["item"]["binding"] == binding()
    assert detail.json()["audit_records"][0]["binding_sha256"] == "a" * 64


def test_decision_uses_session_actor_and_exact_expected_revision_with_csrf() -> None:
    rig = Rig()
    body = {
        "contract_version": "bff.approval-decision.v1",
        "decision": "APPROVE",
        "request_revision": 1,
        "binding_sha256": "a" * 64,
        "expected_revision": "core-rev-16",
        "policy_version": "policy-v5",
        "idempotency_key": "request-key-1",
        "reason": "Reviewed the bound evidence",
    }
    response = rig.client.post(
        "/v1/approvals/approval-1/decision",
        json=body,
        headers={CSRF_HEADER: rig.session.csrf_token},
    )
    assert response.status_code == 200
    assert rig.reader.decision is not None
    assert rig.reader.decision.actor.actor_id == IDENTITY.subject
    assert rig.reader.decision.expected_revision == "core-rev-16"
    assert rig.reader.decision.request_revision == 1
    assert rig.reader.decision.binding_sha256 == "a" * 64
    assert rig.reader.decision.policy_version == "policy-v5"
    assert rig.reader.decision.idempotency_key == "request-key-1"
    assert response.json()["outcome"] == "RECORDED"


def test_reject_requires_reason_and_client_cannot_supply_identity() -> None:
    rig = Rig()
    body = {
        "contract_version": "bff.approval-decision.v1",
        "decision": "REJECT",
        "request_revision": 1,
        "binding_sha256": "a" * 64,
        "expected_revision": "core-rev-16",
        "policy_version": "policy-v5",
        "idempotency_key": "request-key-2",
        "reason": "",
    }
    assert (
        rig.client.post(
            "/v1/approvals/approval-1/decision",
            json=body,
            headers={CSRF_HEADER: rig.session.csrf_token},
        ).status_code
        == 400
    )
    body["reason"] = "Insufficient evidence"
    body["actor_id"] = "spoofed"
    assert (
        rig.client.post(
            "/v1/approvals/approval-1/decision",
            json=body,
            headers={CSRF_HEADER: rig.session.csrf_token},
        ).status_code
        == 400
    )
    assert rig.reader.decision is None


def test_missing_or_incomplete_approval_backend_fails_closed() -> None:
    rig = Rig()
    rig.reader.fail = True
    assert rig.client.get("/v1/approvals").status_code == 503
    rig.reader.fail = False
    rig.reader.list_approvals = lambda query: {
        "contract_version": "bff.approvals-query.v1",
        "status_filter": query.status,
        "items": [{"approval_request_id": "approval-1"}],
    }
    assert rig.client.get("/v1/approvals").status_code == 503
