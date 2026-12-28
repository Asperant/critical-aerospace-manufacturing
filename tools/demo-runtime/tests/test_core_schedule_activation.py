from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from cap_demo_runtime import core_api
from cap_service_auth import ServiceAuthError
from fastapi.testclient import TestClient
from manufacturing_core.schedule_activation import (
    ActiveScheduleFact,
    BoundHumanApproval,
    CurrentScheduleSource,
    IndependentValidation,
    ScheduleActivationPolicyFact,
)

NOW = datetime.now(UTC)
DIGEST = "sha256:" + "a" * 64
BODY = {
    "contract_version": "core.schedule-activation.v1",
    "command_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    "idempotency_key": "activation-idem-1",
    "world_id": "DEMO-WORLD",
    "proposal_id": "proposal-1",
    "schedule_id": "schedule-1",
    "schedule_revision": "schedule-rev-4",
    "run_id": "run-1",
    "branch_id": "PRIMARY",
    "validator_evidence_id": "validation-1",
    "validator_evidence_digest": DIGEST,
    "approval_id": "approval-1",
    "policy_revision": "policy-3",
    "expires_at": (NOW + timedelta(minutes=5)).isoformat(),
}


class _Principal:
    def __init__(self, client_id: str, scopes: frozenset[str]) -> None:
        self.client_id = client_id
        self.scopes = scopes

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            raise ServiceAuthError("SCOPE_REQUIRED")


class _Verifier:
    def __init__(self, principal: _Principal) -> None:
        self.principal = principal

    def verify(self, _token: str) -> _Principal:
        return self.principal


class _Connection:
    def transaction(self):
        return nullcontext()


class _Facts:
    def current_source(self, world_id: str) -> CurrentScheduleSource:
        assert world_id == "DEMO-WORLD"
        return CurrentScheduleSource(
            world_id="DEMO-WORLD",
            world_kind="PRIMARY",
            run_id="run-1",
            branch_id="PRIMARY",
            source_revision="source-rev-7",
            source_digest=DIGEST,
        )

    def validation(self, evidence_id: str) -> IndependentValidation:
        assert evidence_id == "validation-1"
        return IndependentValidation(
            evidence_id="validation-1",
            evidence_digest=DIGEST,
            validator_id="schedule-validator",
            status="VALID",
            proposal_id="proposal-1",
            schedule_id="schedule-1",
            schedule_revision="schedule-rev-4",
            world_id="DEMO-WORLD",
            run_id="run-1",
            branch_id="PRIMARY",
            source_revision="source-rev-7",
            source_digest=DIGEST,
            checked_at=NOW - timedelta(seconds=10),
        )

    def approval(self, approval_id: str) -> BoundHumanApproval:
        assert approval_id == "approval-1"
        return BoundHumanApproval(
            approval_id="approval-1",
            approver_id="human-1",
            proposer_id="human-2",
            authenticated=True,
            human=True,
            roles=frozenset({"MANUFACTURING_OPERATIONS"}),
            proposal_id="proposal-1",
            schedule_id="schedule-1",
            schedule_revision="schedule-rev-4",
            world_id="DEMO-WORLD",
            policy_revision="policy-3",
            approved_at=NOW - timedelta(seconds=30),
            expires_at=datetime.fromisoformat(BODY["expires_at"]),
        )

    def policy(self, proposal_id: str) -> ScheduleActivationPolicyFact:
        assert proposal_id == "proposal-1"
        return ScheduleActivationPolicyFact(
            action="ActivateSchedule",
            decision="HUMAN_REQUIRED",
            revision="policy-3",
            human_approval_required=True,
        )


def _app(monkeypatch, principal, *, facts_factory=_Facts):
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    monkeypatch.setattr(
        core_api, "_connect", lambda _settings: nullcontext(_Connection())
    )
    calls: list[tuple[UUID, str, ActiveScheduleFact, str, datetime]] = []

    class _Writer:
        def __init__(self, _connection):
            pass

        def activate(
            self,
            activation_id: UUID,
            idempotency_key: str,
            fact: ActiveScheduleFact,
            *,
            correlation_id: str,
            created_at: datetime,
        ) -> bool:
            calls.append(
                (activation_id, idempotency_key, fact, correlation_id, created_at)
            )
            return True

    monkeypatch.setattr(core_api, "ScheduleActivationRepository", _Writer)
    return (
        TestClient(
            core_api.create_app(
                schedule_activation_facts_factory=lambda _connection: facts_factory()
            )
        ),
        calls,
    )


def test_exact_service_and_bound_trusted_facts_activate_once(monkeypatch):
    principal = _Principal(
        "cap-automation-schedule-activation", frozenset({"core:schedule:activate"})
    )
    client, calls = _app(monkeypatch, principal)

    response = client.post(
        "/v1/schedules/activate",
        json=BODY,
        headers={"Authorization": "Bearer exact-service"},
    )

    assert response.status_code == 201
    assert response.json()["schedule_revision"] == "schedule-rev-4"
    assert response.json()["created"] is True
    assert len(calls) == 1
    assert calls[0][2].approver_id == "human-1"


@pytest.mark.parametrize(
    ("principal", "status"),
    [
        (_Principal("cap-ai-intelligence", frozenset({"core:schedule:activate"})), 403),
        (
            _Principal("cap-automation-schedule-activation", frozenset()),
            403,
        ),
        (
            _Principal(
                "cap-automation-schedule-activation",
                frozenset({"core:schedule:activate", "core:lot:dispatch"}),
            ),
            403,
        ),
    ],
)
def test_wrong_client_or_scope_never_reaches_writer(monkeypatch, principal, status):
    client, calls = _app(monkeypatch, principal)

    response = client.post(
        "/v1/schedules/activate",
        json=BODY,
        headers={"Authorization": "Bearer token"},
    )

    assert response.status_code == status
    assert calls == []


def test_missing_authentication_never_reaches_writer(monkeypatch):
    principal = _Principal(
        "cap-automation-schedule-activation", frozenset({"core:schedule:activate"})
    )
    client, calls = _app(monkeypatch, principal)

    response = client.post("/v1/schedules/activate", json=BODY)

    assert response.status_code == 401
    assert calls == []


def test_missing_production_fact_composition_fails_closed(monkeypatch):
    principal = _Principal(
        "cap-automation-schedule-activation", frozenset({"core:schedule:activate"})
    )
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: _Verifier(principal))
    client = TestClient(core_api.create_app())

    response = client.post(
        "/v1/schedules/activate",
        json=BODY,
        headers={"Authorization": "Bearer exact-service"},
    )

    assert response.status_code == 503


def test_non_primary_request_and_caller_claims_are_rejected_without_effect(monkeypatch):
    principal = _Principal(
        "cap-automation-schedule-activation", frozenset({"core:schedule:activate"})
    )
    client, calls = _app(monkeypatch, principal)

    wrong_world = client.post(
        "/v1/schedules/activate",
        json={**BODY, "world_id": "OTHER"},
        headers={"Authorization": "Bearer exact-service"},
    )
    caller_claim = client.post(
        "/v1/schedules/activate",
        json={**BODY, "roles": ["MANUFACTURING_OPERATIONS"]},
        headers={"Authorization": "Bearer exact-service"},
    )

    assert wrong_world.status_code == 409
    assert caller_claim.status_code == 422
    assert calls == []
