"""WP-AUTO-006 domain workflow history, approval/outcome linkage, and HTTP read tests."""

from __future__ import annotations

import hashlib
import io
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from automation.history_telemetry import configure_history_telemetry
from automation.model import ActionBinding, StateRevision
from automation.outcome import AutomationOutcome, OutcomeState
from automation.workflow_history import (
    AUTOMATION_AUDIENCE,
    WORKFLOW_HISTORY_CONTRACT,
    WORKFLOW_HISTORY_READ_SCOPE,
    WORKFLOW_HISTORY_V2_CONTRACT,
    ApprovalAuditLink,
    InMemoryWorkflowHistoryStore,
    WorkflowHistoryBindingError,
    WorkflowHistoryError,
    WorkflowTimelineEntry,
    build_workflow_history_projection,
    create_workflow_history_app,
    create_workflow_history_app_from_env,
    resolve_authoritative_branch_id,
    workflow_history_verifier,
)
from automation.workflow_state import Observation, WorkflowStateRecord
from cap_observability.standard import check_log_record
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


class _FailingStore(InMemoryWorkflowHistoryStore):
    def query(self, **_: object):
        raise RuntimeError("postgresql://reader:hunter2@postgres:5432/cap refused")


def test_history_requests_emit_bounded_correlated_log_events() -> None:
    t0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    verifier = _StubVerifier(
        {
            "tok-bff": ServicePrincipal(
                client_id="cap-operations-bff",
                audience=AUTOMATION_AUDIENCE,
                scopes=frozenset({WORKFLOW_HISTORY_READ_SCOPE}),
                subject="bff",
                expires_at=t0 + timedelta(hours=1),
            )
        }
    )
    stream = io.StringIO()
    root = logging.getLogger()
    level = root.level
    telemetry = configure_history_telemetry(
        environ={"CAP_ENVIRONMENT_CLASS": "LOCAL", "USER": "tester"}, stream=stream
    )
    try:
        client = TestClient(
            create_workflow_history_app(InMemoryWorkflowHistoryStore(), verifier)
        )
        failing = TestClient(
            create_workflow_history_app(_FailingStore(), verifier),
            raise_server_exceptions=False,
        )
        url = "/internal/v1/workflows/history?world_id=DEMO-WORLD"
        auth = {"Authorization": "Bearer tok-bff"}
        client.get("/healthz")
        client.get(url, headers={**auth, "X-Correlation-Id": "corr-bff-1"})
        client.get(url, headers={"X-Correlation-Id": "not a valid id"})
        client.get("/caller-chosen-path")
        assert failing.get(url, headers=auth).status_code == 500
    finally:
        telemetry.shutdown()
        root.setLevel(level)

    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    events = [r for r in records if r["event_name"].startswith("automation.")]
    assert [check_log_record(r) for r in events] == [[], [], [], []]
    ok, denied, unmatched, crashed = events
    assert ok["correlation_id"] == "corr-bff-1"
    assert ok["world_id"] == "DEMO-WORLD"
    assert ok["attributes"]["route"] == "/internal/v1/workflows/history"
    assert denied["error_code"] == "HISTORY_HTTP_401"
    assert denied["correlation_id"] != "not a valid id"
    assert "world_id" not in denied
    assert unmatched["attributes"]["route"] == "unmatched"
    assert crashed["severity"] == "ERROR"
    assert crashed["error_type"] == "RuntimeError"
    text = json.dumps(events)
    assert "tok-bff" not in text and "hunter2" not in text


def test_checked_in_fixture_matches_registry_sha() -> None:
    root = Path(__file__).resolve().parents[3]
    fix = root / "services/automation/contracts/v1/automation-workflow-history.v1.json"
    reg = root / "packages/contracts/registry/automation.workflow-history.v1.json"
    reg_doc = json.loads(reg.read_text(encoding="utf-8"))
    assert (
        hashlib.sha256(fix.read_bytes()).hexdigest() == reg_doc["fixtures"][0]["sha256"]
    )


def test_v2_branch_isolated_history_routes_and_fail_closed_guards() -> None:
    t0, binding, state_rec, approval, timeline = _fixtures()
    state_branched = replace(state_rec, branch_id="branch-primary-1")
    proj_branched = build_workflow_history_projection(
        binding=binding,
        state_record=state_branched,
        recorded_at=t0 + timedelta(seconds=10),
        timeline=timeline,
        approval_link=approval,
        branch_id="branch-primary-1",
        branch_binding_source="WORKFLOW_CONTEXT",
    )
    legacy_binding = (
        replace(binding, action_id="act-legacy", workflow_id="wf-legacy")
        if hasattr(binding, "workflow_id")
        else replace(binding, action_id="act-legacy")
    )
    assert state_rec.outcome is not None
    legacy_state = replace(
        state_rec,
        workflow_id="wf-legacy",
        run_id="run-legacy",
        action_id="act-legacy",
        outcome=replace(state_rec.outcome, action_id="act-legacy"),
    )
    legacy_approval = replace(approval, action_id="act-legacy")
    proj_legacy = build_workflow_history_projection(
        binding=legacy_binding,
        state_record=legacy_state,
        recorded_at=t0 + timedelta(seconds=9),
        timeline=timeline,
        approval_link=legacy_approval,
    )
    assert proj_legacy.branch_id is None
    assert proj_branched.branch_id == "branch-primary-1"

    store = InMemoryWorkflowHistoryStore()
    store.record_history(proj_branched)
    store.record_history(proj_legacy)

    verifier = _StubVerifier(
        {
            "tok-bff": ServicePrincipal(
                client_id="cap-operations-bff",
                audience=AUTOMATION_AUDIENCE,
                scopes=frozenset({WORKFLOW_HISTORY_READ_SCOPE}),
                subject="bff",
                expires_at=t0 + timedelta(hours=1),
            ),
        }
    )
    health_broken = False

    def _health() -> None:
        if health_broken:
            raise RuntimeError("db down")

    client = TestClient(
        create_workflow_history_app(store, verifier, health_check=_health)
    )
    assert client.get("/healthz").status_code == 200
    health_broken = True
    assert client.get("/healthz").status_code == 503
    health_broken = False

    # v1 remains intact for existing consumers (includes both legacy & branched)
    v1_list = client.get(
        "/internal/v1/workflows/history?world_id=DEMO-WORLD",
        headers={"Authorization": "Bearer tok-bff"},
    )
    assert v1_list.status_code == 200
    assert len(v1_list.json()["items"]) == 2
    assert "branch_id" not in v1_list.json()["items"][0]

    # v2 list isolates strictly by branch_id and omits ambiguous un-branched records
    v2_list = client.get(
        "/internal/v2/workflows/history?world_id=DEMO-WORLD&branch_id=branch-primary-1",
        headers={"Authorization": "Bearer tok-bff"},
    )
    assert v2_list.status_code == 200
    assert v2_list.json()["contract_version"] == WORKFLOW_HISTORY_V2_CONTRACT
    assert [item["workflow_id"] for item in v2_list.json()["items"]] == ["wf-act-101"]
    assert v2_list.json()["items"][0]["branch_id"] == "branch-primary-1"

    assert (
        client.get(
            "/internal/v2/workflows/wf-act-101/runs/run-101/history"
            "?world_id=DEMO-WORLD&branch_id=branch-primary-1",
            headers={"Authorization": "Bearer tok-bff"},
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/internal/v2/workflows/wf-act-101/runs/run-101/history"
            "?world_id=DEMO-WORLD&branch_id=other-branch",
            headers={"Authorization": "Bearer tok-bff"},
        ).status_code
        == 409
    )
    assert (
        client.get(
            "/internal/v2/workflows/wf-legacy/runs/run-legacy/history"
            "?world_id=DEMO-WORLD&branch_id=branch-primary-1",
            headers={"Authorization": "Bearer tok-bff"},
        ).status_code
        == 409
    )
    assert (
        client.get(
            "/internal/v2/workflows/history?world_id=DEMO-WORLD&branch_id= ",
            headers={"Authorization": "Bearer tok-bff"},
        ).status_code
        == 422
    )
    with pytest.raises(WorkflowHistoryError, match="CAP_AUTOMATION_HISTORY_DSN"):
        create_workflow_history_app_from_env({})


def test_checked_in_v2_fixture_matches_registry_sha_and_branch_resolution() -> None:
    root = Path(__file__).resolve().parents[3]
    fix = (
        root
        / "services/automation/contracts/v1/automation-branch-workflow-history.v1.json"
    )
    reg = (
        root / "packages/contracts/registry/automation.branch-workflow-history.v1.json"
    )
    reg_doc = json.loads(reg.read_text(encoding="utf-8"))
    assert (
        hashlib.sha256(fix.read_bytes()).hexdigest() == reg_doc["fixtures"][0]["sha256"]
    )
    t0, binding, _, _, _ = _fixtures()
    assert resolve_authoritative_branch_id(binding=binding) == (None, None)
    with pytest.raises(
        WorkflowHistoryBindingError, match="AUTHORITATIVE_BRANCH_MISMATCH"
    ):
        from automation.workflow_context import WorkflowContext

        resolve_authoritative_branch_id(
            binding=binding,
            context=WorkflowContext(
                world_id="DEMO-WORLD",
                correlation_id="corr-1",
                causation_id=None,
                trace_id="trace-1",
                utc_time=t0,
                branch_id="branch-a",
            ),
            approval_request_branch_id="branch-b",
        )
