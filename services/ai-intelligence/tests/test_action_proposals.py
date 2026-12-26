from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from ai_intelligence.clients import ToolClientPorts
from ai_intelligence.orchestrator import (
    AgentRunRequest,
    AgentRunResult,
    BudgetUsage,
    TerminalOutcome,
)
from ai_intelligence.proposals import (
    AuthorityAssessment,
    FreshnessStatus,
    ProposalContext,
    RecommendationDraft,
    RiskContext,
    assess_freshness,
    bind_recommendation,
    validate_recommendation,
)
from ai_intelligence.rca_invocation import BoundRcaInvocationHandler
from ai_intelligence.tool_authorization import RequestScopedRunGrantBroker
from ai_intelligence.tool_registry import (
    ActorContext,
    ToolContext,
    ToolDispatchError,
    ToolRegistry,
    ToolResultStatus,
    WorldKind,
)
from cap_service_auth.actor_context import VerifiedActorContext

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def proposal_context() -> ProposalContext:
    return ProposalContext(
        world_id="primary",
        base_revision="twin-r42",
        evidence_refs=("inspection:obs-12", "telemetry:tel-44"),
        action_kind="HOLD",
        risk_context=RiskContext(
            action_id="PlaceLotOnHold",
            action_version=1,
            variant="BROAD_OR_UNCLASSIFIED",
        ),
        authority_assessment=AuthorityAssessment(
            policy_id="HITL-AUTHORITY",
            policy_version="1.0.0",
            authority_level="L3",
            decision="HUMAN_REQUIRED",
            reason_code="POLICY_CLASSIFIED",
            hard_human_required=True,
            dual_approval_required=False,
        ),
    )


def draft() -> RecommendationDraft:
    return RecommendationDraft.from_mapping(
        {
            "incident_id": "incident:quality-17",
            "recommendation_type": "HOLD",
            "target": {"entity_type": "ProductionLot", "entity_id": "LOT-17"},
            "intent": "Request a hold while the inspection anomaly is investigated.",
            "expected_benefit": "Prevent further processing before review.",
            "known_risks": ["May delay the planned route."],
            "counter_evidence_refs": ["metrology:measure-81"],
            "unknowns": ["Downstream process impact is not yet measured."],
            "confidence_context": "Evidence is incomplete; human review is required.",
            "requires_simulation": False,
            "requires_optimization": False,
            "suggested_workflow": "quality-review",
        }
    )


def make_recommendation(context: ProposalContext | None = None) -> dict[str, Any]:
    return bind_recommendation(
        draft(),
        context or proposal_context(),
        initiated_by="operator:asrin",
        model_version="deterministic-test-double/v1",
        generated_at=NOW,
        valid_until=NOW + timedelta(minutes=15),
        repo_root=ROOT,
    )


def test_recommendation_captures_trusted_binding_and_authority_metadata() -> None:
    context = proposal_context()
    record = make_recommendation(context)

    assert validate_recommendation(record, repo_root=ROOT) is record
    assert record["world_id"] == context.world_id
    assert record["base_revision"] == context.base_revision
    assert record["evidence_refs"] == list(context.evidence_refs)
    proposal = record["action_proposal"]
    assert proposal["action_class"] == context.risk_context.action_id
    assert proposal["risk_context"] == context.risk_context.as_dict()
    assert proposal["authority_assessment"] == context.authority_assessment.as_dict()
    assert proposal["execution_authority"] == "PROPOSAL_ONLY"
    assert proposal["proposal_revision"].startswith("sha256:")


def test_invocation_ignores_request_supplied_proposal_authority_context() -> None:
    now = datetime.now(UTC)
    actor = VerifiedActorContext(
        subject="operator-1",
        roles=frozenset({"QUALITY_ENGINEER"}),
        audience="ai-intelligence-service",
        world_id="primary",
        run_id="run-1",
        branch_id="branch-1",
        correlation_id="corr-1",
        assertion_id="assertion-1",
        authenticated_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    observed: list[AgentRunRequest] = []

    class _Caller:
        async def execute(
            self, request: AgentRunRequest, *, retrieval_query: str
        ) -> AgentRunResult:
            assert retrieval_query == "tool wear anomaly"
            observed.append(request)
            return AgentRunResult(
                agent_run_id=request.agent_run_id,
                outcome=TerminalOutcome.COMPLETED,
                state_history=(),
                tool_trace=(),
                usage=BudgetUsage(),
                output={"status": "INSUFFICIENT_EVIDENCE"},
                failure_code=None,
            )

    handler = BoundRcaInvocationHandler(
        caller=_Caller(),
        grant_broker=RequestScopedRunGrantBroker(),
        resolve_operational_context=lambda _body, trusted_actor: {
            "world_id": trusted_actor.world_id,
            "order_ids": ("order-1",),
            "base_revision": "core-r42",
        },
        resolve_world_kind=lambda _actor: WorldKind.PRIMARY,
        allowed_tool_ids=frozenset({"ai.recovery.propose"}),
    )
    body: dict[str, Any] = {
        "agent_run_id": "11111111-1111-4111-8111-111111111111",
        "input_context": {
            "incident_id": "incident-1",
            "base_revision": "core-r42",
            "retrieval_query": "tool wear anomaly",
            "action_kind": "HOLD",
            "risk_context": {"action_id": "PlaceLotOnHold", "action_version": 1},
            "authority_assessment": {"decision": "AUTO_ALLOWED"},
        },
    }

    result = asyncio.run(
        handler.execute(
            body,
            actor=actor,
            traceparent="",
            causation_id=None,
        )
    )

    assert result.outcome is TerminalOutcome.COMPLETED
    assert len(observed) == 1
    request = observed[0]
    assert request.tool_context.proposal_context is None
    assert request.input_context == {
        "world_id": "primary",
        "order_ids": ("order-1",),
        "incident_id": "incident-1",
        "base_revision": "core-r42",
    }

    tampered_body = {
        **body,
        "input_context": {**body["input_context"], "base_revision": "core-r99"},
    }
    with pytest.raises(ValueError, match="RCA_REVISION_BINDING_MISMATCH"):
        asyncio.run(
            handler.execute(
                tampered_body,
                actor=actor,
                traceparent="",
                causation_id=None,
            )
        )
    assert len(observed) == 1


def test_registered_human_required_example_satisfies_ic_ai_004() -> None:
    fixture_path = (
        ROOT / "services/ai-intelligence/contracts/v1/"
        "recommendation.hold-human-required.example.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))

    assert validate_recommendation(fixture, repo_root=ROOT) == fixture
    proposal = fixture["action_proposal"]
    assert proposal["action_class"] == "PlaceLotOnHold"
    assert proposal["risk_context"]["action_id"] == "PlaceLotOnHold"
    assert proposal["authority_assessment"]["decision"] == "HUMAN_REQUIRED"
    assert proposal["execution_authority"] == "PROPOSAL_ONLY"


@pytest.mark.parametrize(
    "field",
    [
        "world_id",
        "base_revision",
        "evidence_refs",
        "risk_context",
        "authority_assessment",
    ],
)
def test_provider_cannot_supply_binding_or_authority_fields(field: str) -> None:
    raw = {
        "incident_id": "incident:quality-17",
        "recommendation_type": "HOLD",
        "target": {"entity_type": "ProductionLot", "entity_id": "LOT-17"},
        "intent": "Request a hold.",
        "expected_benefit": "Pause processing.",
        "known_risks": [],
        "counter_evidence_refs": [],
        "unknowns": [],
        "confidence_context": "Not calibrated.",
        "requires_simulation": False,
        "requires_optimization": False,
        "suggested_workflow": None,
    }
    raw[field] = "provider-controlled"

    with pytest.raises(ValueError, match="unsupported fields"):
        RecommendationDraft.from_mapping(raw)


@pytest.mark.parametrize(
    ("changed_context", "reason"),
    [
        (replace(proposal_context(), world_id="what-if-7"), "WORLD_CHANGED"),
        (
            replace(proposal_context(), base_revision="twin-r43"),
            "BASE_REVISION_CHANGED",
        ),
        (
            replace(proposal_context(), evidence_refs=("inspection:obs-12",)),
            "EVIDENCE_SET_CHANGED",
        ),
        (replace(proposal_context(), action_kind="CONTINUE"), "RISK_CONTEXT_CHANGED"),
        (
            replace(
                proposal_context(),
                risk_context=RiskContext(
                    action_id="PlaceLotOnHold",
                    action_version=1,
                    variant="QUALITY_OR_ENGINEERING",
                ),
            ),
            "RISK_CONTEXT_CHANGED",
        ),
        (
            replace(
                proposal_context(),
                authority_assessment=replace(
                    proposal_context().authority_assessment, policy_version="1.0.1"
                ),
            ),
            "AUTHORITY_CONTEXT_CHANGED",
        ),
    ],
)
def test_material_context_changes_invalidate_proposal(
    changed_context: ProposalContext, reason: str
) -> None:
    record = make_recommendation()
    result = assess_freshness(
        record,
        changed_context,
        now=NOW,
        repo_root=ROOT,
        current_proposal_revision=record["action_proposal"]["proposal_revision"],
    )

    assert result.status is FreshnessStatus.STALE
    assert result.reason_code == reason


def test_expiry_is_distinct_from_staleness_and_revision_change_invalidates() -> None:
    record = make_recommendation()
    revision = record["action_proposal"]["proposal_revision"]
    expired = assess_freshness(
        record,
        proposal_context(),
        now=NOW + timedelta(minutes=15),
        repo_root=ROOT,
        current_proposal_revision=revision,
    )
    changed_revision = assess_freshness(
        record,
        proposal_context(),
        now=NOW,
        repo_root=ROOT,
        current_proposal_revision="sha256:" + "0" * 64,
    )

    assert (expired.status, expired.reason_code) == (
        FreshnessStatus.EXPIRED,
        "PROPOSAL_EXPIRED",
    )
    assert (changed_revision.status, changed_revision.reason_code) == (
        FreshnessStatus.STALE,
        "PROPOSAL_REVISION_CHANGED",
    )


def test_unavailable_current_proposal_revision_fails_closed() -> None:
    record = make_recommendation()
    result = assess_freshness(
        record,
        proposal_context(),
        now=NOW,
        repo_root=ROOT,
        current_proposal_revision="",
    )

    assert (result.status, result.reason_code) == (
        FreshnessStatus.STALE,
        "PROPOSAL_REVISION_UNAVAILABLE",
    )


def test_tampering_with_proposal_content_breaks_revision_binding() -> None:
    record = make_recommendation()
    record["action_proposal"]["intent"] = "Execute a hold now."

    with pytest.raises(ValueError, match="PROPOSAL_REVISION_MISMATCH"):
        validate_recommendation(record, repo_root=ROOT)


def test_action_proposal_schema_rejects_execution_command_fields() -> None:
    record = make_recommendation()
    record["action_proposal"]["execute_now"] = True

    with pytest.raises(ValueError, match="does not satisfy IC-AI-004"):
        validate_recommendation(record, repo_root=ROOT)


class _ProposalClient:
    def __init__(
        self,
        *,
        world_id: str = "primary",
        evidence_refs: list[str] | None = None,
    ) -> None:
        self.calls: list[tuple[Any, ToolContext]] = []
        self.world_id = world_id
        self.evidence_refs = evidence_refs

    async def create_proposal(
        self, request: Any, context: ToolContext
    ) -> dict[str, Any]:
        self.calls.append((request, context))
        binding = request.proposal_context
        return {
            "proposal_id": "proposal-17",
            "proposal_revision": "revision-1",
            "world_id": self.world_id,
            "base_revision": binding.base_revision,
            "evidence_refs": self.evidence_refs or list(binding.evidence_refs),
        }


def tool_context(
    proposal: ProposalContext | None,
) -> ToolContext:
    return ToolContext(
        world_id="primary",
        world_kind=WorldKind.PRIMARY,
        task_type="recovery",
        allowed_tool_ids=frozenset({"ai.recovery.propose"}),
        actor_context=ActorContext(
            initiated_by="operator:asrin",
            service_identity="ai-intelligence",
            delegated_actor=None,
            correlation_id="correlation-17",
            agent_run_id="11111111-1111-4111-8111-111111111111",
        ),
        proposal_context=proposal,
    )


def tool_invocation(
    *,
    action_kind: str = "HOLD",
    base_revision: str = "twin-r42",
    evidence_refs: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "tool_id": "ai.recovery.propose",
        "tool_version": 1,
        "invocation_id": "22222222-2222-4222-8222-222222222222",
        "world_id": "primary",
        "authority": "PROPOSE",
        "input": {
            "action_kind": action_kind,
            "base_revision": base_revision,
            "evidence_refs": evidence_refs or ["inspection:obs-12", "telemetry:tel-44"],
        },
    }


def test_tool_proposal_requires_trusted_context_before_backend_call() -> None:
    client = _ProposalClient()
    registry = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(proposals=client).handlers(),
        authorizer=lambda _definition, _context: True,
    )

    async def dispatch() -> None:
        await registry.dispatch(tool_invocation(), tool_context(None))

    with pytest.raises(ToolDispatchError) as caught:
        asyncio.run(dispatch())

    assert caught.value.code == "PROPOSAL_CONTEXT_REQUIRED"
    assert client.calls == []


def test_tool_rejects_model_binding_claim_that_differs_from_trusted_context() -> None:
    client = _ProposalClient()
    registry = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(proposals=client).handlers(),
        authorizer=lambda _definition, _context: True,
    )

    async def dispatch() -> None:
        await registry.dispatch(
            tool_invocation(base_revision="older-revision"),
            tool_context(proposal_context()),
        )

    with pytest.raises(ToolDispatchError) as caught:
        asyncio.run(dispatch())

    assert caught.value.code == "PROPOSAL_CONTEXT_MISMATCH"
    assert client.calls == []


def test_tool_rejects_duplicate_model_evidence_references() -> None:
    client = _ProposalClient()
    registry = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(proposals=client).handlers(),
        authorizer=lambda _definition, _context: True,
    )

    async def dispatch() -> None:
        await registry.dispatch(
            tool_invocation(evidence_refs=["inspection:obs-12", "inspection:obs-12"]),
            tool_context(proposal_context()),
        )

    with pytest.raises(ToolDispatchError) as caught:
        asyncio.run(dispatch())

    assert caught.value.code == "PROPOSAL_CONTEXT_MISMATCH"
    assert client.calls == []


def test_tool_passes_only_trusted_proposal_binding_to_client() -> None:
    client = _ProposalClient()
    registry = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(proposals=client).handlers(),
        authorizer=lambda _definition, _context: True,
    )

    result = asyncio.run(
        registry.dispatch(tool_invocation(), tool_context(proposal_context()))
    )

    assert result.status is ToolResultStatus.SUCCESS
    request, context = client.calls[0]
    assert request.action_kind == "HOLD"
    assert request.proposal_context == proposal_context()
    assert request.initiated_by == "operator:asrin"
    assert context.world_id == "primary"


def test_tool_rejects_backend_proposal_from_another_world() -> None:
    client = _ProposalClient(world_id="what-if-7")
    registry = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(proposals=client).handlers(),
        authorizer=lambda _definition, _context: True,
    )

    result = asyncio.run(
        registry.dispatch(tool_invocation(), tool_context(proposal_context()))
    )

    assert result.status is ToolResultStatus.FAILED
    assert result.error_code == "INVALID_TOOL_OUTPUT"


def test_tool_rejects_backend_proposal_with_changed_evidence_set() -> None:
    client = _ProposalClient(evidence_refs=["inspection:obs-12"])
    registry = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(proposals=client).handlers(),
        authorizer=lambda _definition, _context: True,
    )

    result = asyncio.run(
        registry.dispatch(tool_invocation(), tool_context(proposal_context()))
    )

    assert result.status is ToolResultStatus.FAILED
    assert result.error_code == "INVALID_TOOL_OUTPUT"
