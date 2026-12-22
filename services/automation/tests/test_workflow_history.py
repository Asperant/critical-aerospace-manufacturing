"""WP-AUTO-006 domain workflow history, approval/outcome linkage, and HTTP read tests."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from automation.model import ActionBinding, StateRevision
from automation.outcome import AutomationOutcome, OutcomeState
from automation.workflow_history import (
    AUTOMATION_AUDIENCE,
    WORKFLOW_HISTORY_CONTRACT,
    WORKFLOW_HISTORY_READ_SCOPE,
    ApprovalAuditLink,
    InMemoryWorkflowHistoryStore,
    WorkflowHistoryBindingError,
    WorkflowHistoryError,
    WorkflowTimelineEntry,
    build_workflow_history_projection,
    create_workflow_history_app,
    workflow_history_verifier,
)
from automation.workflow_state import Observation, WorkflowStateRecord
from cap_service_auth import ServiceAuthError, ServicePrincipal
from fastapi.testclient import TestClient


def _fixtures():
    t0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    d_plan = "sha256:" + "a" * 64
    d_cmd = "sha256:" + "b" * 64
    d_bind = "sha256:" + "c" * 64
    binding = ActionBinding(
        action_id="act-101",
        world_id="DEMO-WORLD",
        environment_id="DEMO",
        proposal_id="prop-101",
        proposal_revision="prop-r1",
        plan_id="plan-101",
        plan_digest=d_plan,
        plan_producer_id="scheduler-service",
        command_type="PlaceHold",
        command_version=1,
        target_type="Lot",
        target_id="LOT-7",
        command_digest=d_cmd,
        state_basis=(
            StateRevision(entity_type="Lot", entity_id="LOT-7", revision="lot-r9"),
        ),
    )
    outcome = AutomationOutcome(
        state=OutcomeState.VERIFIED_SUCCESS,
        reasons=(),
        action_id="act-101",
        world_id="DEMO-WORLD",
        command_id="cmd-101",
        idempotency_key="idem-101",
        command_digest=d_cmd,
        core_outcome="ACCEPTED",
        core_event_id="evt-101",
        twin_status="VERIFIED",
        attempts=1,
    )
    state_rec = WorkflowStateRecord(
        observation=Observation.TERMINAL,
        engine_status="COMPLETED",
        observed_at=t0 + timedelta(seconds=10),
        workflow_id="wf-act-101",
        run_id="run-101",
        definition_id="SINGLE_PROTECTED_ACTION",
        definition_version=1,
        environment_id="DEMO",
        world_id="DEMO-WORLD",
        action_id="act-101",
        correlation_id="corr-inc-101",
        simulation_run_id="simrun-101",
        lifecycle=(
            "CREATED:",
            "RUNNING:",
            "WAITING:WAITING_FOR_APPROVAL",
            "RUNNING:",
            "COMPLETED:",
        ),
        end_reason=None,
        outcome=outcome,
    )
    approval = ApprovalAuditLink(
        approval_request_id="apr-101",
        approval_revision=1,
        decision="APPROVED",
        decided_by="operator-a",
        decided_at=t0 + timedelta(seconds=3),
        binding_digest=d_bind,
        approval_record_ref="urn:cap:hitl:approval:apr-101:r1",
        world_id="DEMO-WORLD",
        action_id="act-101",
    )
    timeline = (
        WorkflowTimelineEntry(1, t0, "CREATED", None, "SYSTEM", "Created workflow"),
        WorkflowTimelineEntry(
            2,
            t0 + timedelta(seconds=1),
            "WAITING",
            "WAITING_FOR_APPROVAL",
            "HITL",
            "Awaiting approval",
        ),
        WorkflowTimelineEntry(
            3,
            t0 + timedelta(seconds=3),
            "RUNNING",
            None,
            "HITL",
            "Approved",
            "urn:cap:hitl:approval:apr-101:r1",
        ),
        WorkflowTimelineEntry(
            4,
            t0 + timedelta(seconds=10),
            "COMPLETED",
            None,
            "CORE",
            "Verified effect",
            "evt-101",
        ),
    )
    return t0, binding, state_rec, approval, timeline


class _StubVerifier:
    def __init__(self, tokens: dict[str, ServicePrincipal | Exception]) -> None:
        self._tokens = tokens

    def verify(self, token: str | None) -> ServicePrincipal:
        if token is None:
            raise ServiceAuthError("MISSING_TOKEN")
        val = self._tokens.get(token)
        if val is None:
            raise ServiceAuthError("INVALID_TOKEN")
        if isinstance(val, Exception):
            raise val
        return val


def test_projection_links_approval_outcome_and_blocks_cross_action_spoofing() -> None:
    t0, binding, state_rec, approval, timeline = _fixtures()
    proj = build_workflow_history_projection(
        binding=binding,
        state_record=state_rec,
        recorded_at=t0 + timedelta(seconds=10),
        timeline=timeline,
        approval_link=approval,
    )
    rec = proj.to_record()
    assert rec["contract_version"] == WORKFLOW_HISTORY_CONTRACT
    assert rec["projection_authority"] == "READ_ONLY_AUDIT_PROJECTION"
    assert rec["approval_link"]["approval_request_id"] == "apr-101"
    assert rec["outcome"]["state"] == "VERIFIED_SUCCESS"
    assert len(rec["timeline"]) == 4

    bad_approval = replace(approval, action_id="act-OTHER")
    with pytest.raises(WorkflowHistoryBindingError, match="approval_link"):
        build_workflow_history_projection(
            binding=binding,
            state_record=state_rec,
            recorded_at=t0 + timedelta(seconds=10),
            timeline=timeline,
            approval_link=bad_approval,
        )

    assert state_rec.outcome is not None
    bad_state = replace(
        state_rec,
        world_id="WORLD-OTHER",
        outcome=replace(state_rec.outcome, world_id="WORLD-OTHER"),
    )
    with pytest.raises(WorkflowHistoryBindingError, match="world_id"):
        build_workflow_history_projection(
            binding=binding,
            state_record=bad_state,
            recorded_at=t0 + timedelta(seconds=10),
            timeline=timeline,
            approval_link=approval,
        )

    store = InMemoryWorkflowHistoryStore()
    tampered = replace(proj, content_digest="sha256:" + "0" * 64)
    with pytest.raises(WorkflowHistoryError, match="content_digest mismatch"):
        store.record_history(tampered)


def test_workflow_history_http_auth_positive_and_negative_cases() -> None:
    t0, binding, state_rec, approval, timeline = _fixtures()
    proj = build_workflow_history_projection(
        binding=binding,
        state_record=state_rec,
        recorded_at=t0 + timedelta(seconds=10),
        timeline=timeline,
        approval_link=approval,
    )
    store = InMemoryWorkflowHistoryStore()
    store.record_history(proj)

    verifier = _StubVerifier(
        {
            "tok-bff": ServicePrincipal(
                client_id="cap-operations-bff",
                audience=AUTOMATION_AUDIENCE,
                scopes=frozenset({WORKFLOW_HISTORY_READ_SCOPE}),
                subject="bff",
                expires_at=t0 + timedelta(hours=1),
            ),
            "tok-wrong-client": ServicePrincipal(
                client_id="cap-twin",
                audience=AUTOMATION_AUDIENCE,
                scopes=frozenset({WORKFLOW_HISTORY_READ_SCOPE}),
                subject="twin",
                expires_at=t0 + timedelta(hours=1),
            ),
            "tok-wrong-scope": ServicePrincipal(
                client_id="cap-operations-bff",
                audience=AUTOMATION_AUDIENCE,
                scopes=frozenset({"core:lot:dispatch"}),
                subject="bff",
                expires_at=t0 + timedelta(hours=1),
            ),
            "tok-jwks-down": ServiceAuthError("SIGNING_KEYS_UNAVAILABLE"),
        }
    )
    app = create_workflow_history_app(store, verifier)
    client = TestClient(app)

    assert client.get("/healthz").status_code == 200

    ok = client.get(
        "/internal/v1/workflows/history?world_id=DEMO-WORLD&correlation_id=corr-inc-101",
        headers={"Authorization": "Bearer tok-bff"},
    )
    assert ok.status_code == 200
    assert len(ok.json()["items"]) == 1
    assert ok.json()["items"][0]["content_digest"] == proj.content_digest

    single = client.get(
        "/internal/v1/workflows/wf-act-101/runs/run-101/history?world_id=DEMO-WORLD",
        headers={"Authorization": "Bearer tok-bff"},
    )
    assert single.status_code == 200
    assert single.json()["approval_link"]["approval_request_id"] == "apr-101"

    assert (
        client.get("/internal/v1/workflows/history?world_id=DEMO-WORLD").status_code
        == 401
    )
    assert (
        client.get(
            "/internal/v1/workflows/history?world_id=DEMO-WORLD",
            headers={"Authorization": "Bearer tok-wrong-client"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/internal/v1/workflows/history?world_id=DEMO-WORLD",
            headers={"Authorization": "Bearer tok-wrong-scope"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/internal/v1/workflows/history?world_id=DEMO-WORLD",
            headers={"Authorization": "Bearer tok-jwks-down"},
        ).status_code
        == 503
    )
    assert (
        client.get(
            "/internal/v1/workflows/wf-act-101/runs/run-101/history?world_id=OTHER-WORLD",
            headers={"Authorization": "Bearer tok-bff"},
        ).status_code
        == 409
    )
    assert (
        client.get(
            "/internal/v1/workflows/wf-missing/runs/run-1/history?world_id=DEMO-WORLD",
            headers={"Authorization": "Bearer tok-bff"},
        ).status_code
        == 404
    )

    with pytest.raises(RuntimeError):
        workflow_history_verifier({})


def test_checked_in_fixture_matches_registry_sha() -> None:
    root = Path(__file__).resolve().parents[3]
    fix = root / "services/automation/contracts/v1/automation-workflow-history.v1.json"
    reg = root / "packages/contracts/registry/automation.workflow-history.v1.json"
    reg_doc = json.loads(reg.read_text(encoding="utf-8"))
    assert (
        hashlib.sha256(fix.read_bytes()).hexdigest() == reg_doc["fixtures"][0]["sha256"]
    )
