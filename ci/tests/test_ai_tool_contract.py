"""Bounded typed AI tool contract slice for WP-AI-002 / DEP-064."""

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import pytest
from ai_intelligence.clients import (
    CoreOrderReadRequest,
    CounterfactualRecoveryRequest,
    RecoveryProposalRequest,
    ToolClientPorts,
    TwinSnapshotReadRequest,
)
from ai_intelligence.proposals import AuthorityAssessment, ProposalContext, RiskContext
from ai_intelligence.tool_registry import (
    ActorContext,
    ToolContext,
    ToolDispatchError,
    ToolFailure,
    ToolHandlerResult,
    ToolRegistry,
    ToolResultStatus,
    WorldKind,
)
from cap_contracts.boundary import BoundaryValidator, ContractViolation
from cap_contracts.registry import Registry

ROOT = Path(__file__).parents[2]
REGISTRY = Registry.load(ROOT / "packages/contracts/registry")
DECLARATION = REGISTRY.get("ai.tool-interface.v1")
FIXTURE_DIR = ROOT / "services/ai-intelligence/contracts/v1"


def fixture(name: str) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8")),
    )


@pytest.mark.parametrize(
    "name",
    [
        "ai-tool.core-order-read.json",
        "ai-tool.twin-snapshot-read.json",
        "ai-tool.simulate-recovery.json",
        "ai-tool.propose-recovery.json",
    ],
)
def test_allowlisted_tools_validate_as_producer_and_consumer(name: str) -> None:
    validator = BoundaryValidator(DECLARATION, ROOT)
    payload = fixture(name)
    validator.validate(payload, role="producer")
    validator.validate(payload, role="consumer")


def test_tool_contract_rejects_unknown_surface_and_authority_escalation() -> None:
    validator = BoundaryValidator(DECLARATION, ROOT)
    payload = fixture("ai-tool.propose-recovery.json")
    payload["authority"] = "EXECUTE"
    with pytest.raises(ContractViolation):
        validator.validate(payload, role="consumer")

    payload = fixture("ai-tool.core-order-read.json")
    payload["tool_id"] = "shell.exec"
    with pytest.raises(ContractViolation):
        validator.validate(payload, role="producer")


def test_allowlist_has_no_mutation_or_arbitrary_query_surface() -> None:
    allowlist = DECLARATION.semantics["allowlist"]
    assert {item.rsplit(":", 1)[1] for item in allowlist.split(", ")} == {
        "READ",
        "SIMULATE",
        "PROPOSE",
    }
    assert all(
        "shell" not in item and "sql" not in item for item in allowlist.split(", ")
    )


def test_schema_declares_all_four_authority_surfaces() -> None:
    schema = json.loads(
        (
            ROOT
            / "services/ai-intelligence/contracts/v1/ai-tool-interface.v1.schema.json"
        ).read_text()
    )
    assert set(schema["$defs"]) == {
        "CoreOrderRead",
        "TwinSnapshotRead",
        "SimulateRecovery",
        "ProposeRecovery",
    }


def tool_context(invocation: dict[str, Any], world_kind: WorldKind) -> ToolContext:
    proposal: ProposalContext | None = None
    actor: ActorContext | None = None
    if invocation["tool_id"] == "ai.recovery.propose":
        request = invocation["input"]
        proposal = ProposalContext(
            world_id=str(invocation["world_id"]),
            base_revision=str(request["base_revision"]),
            evidence_refs=tuple(str(item) for item in request["evidence_refs"]),
            action_kind=str(request["action_kind"]),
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
        actor = ActorContext(
            initiated_by="operator:asrin",
            service_identity="ai-intelligence-service",
            delegated_actor=None,
            correlation_id="correlation:tool-test",
            agent_run_id="44444444-4444-4444-8444-444444444444",
        )
    return ToolContext(
        world_id=str(invocation["world_id"]),
        world_kind=world_kind,
        task_type="ROOT_CAUSE_ANALYSIS",
        allowed_tool_ids=frozenset({str(invocation["tool_id"])}),
        actor_context=actor,
        proposal_context=proposal,
    )


def registry(
    handlers: dict[str, Any] | None = None, *, authorized: bool = True
) -> ToolRegistry:
    return ToolRegistry.load(
        ROOT,
        handlers=handlers or {},
        authorizer=lambda _definition, _context: authorized,
    )


def test_runtime_catalog_is_exactly_bound_to_versioned_contract_and_outputs() -> None:
    runtime = registry()
    assert set(runtime.definitions) == {
        "core.order.read",
        "twin.scheduling_snapshot.read",
        "sim.recovery.counterfactual",
        "ai.recovery.propose",
    }
    assert {
        tool_id: definition.authority.value
        for tool_id, definition in runtime.definitions.items()
    } == {
        "core.order.read": "READ",
        "twin.scheduling_snapshot.read": "READ",
        "sim.recovery.counterfactual": "SIMULATE",
        "ai.recovery.propose": "PROPOSE",
    }
    assert all(
        definition.max_retries == 0 for definition in runtime.definitions.values()
    )
    assert runtime.definitions["core.order.read"].allowed_world_kinds == {
        WorldKind.PRIMARY
    }
    assert runtime.definitions["sim.recovery.counterfactual"].allowed_world_kinds == {
        WorldKind.WHAT_IF,
        WorldKind.COUNTERFACTUAL,
    }


def test_dispatch_validates_and_binds_core_result_to_requested_order() -> None:
    invocation = fixture("ai-tool.core-order-read.json")
    payload = cast(
        dict[str, Any],
        json.loads(
            (
                ROOT
                / "services/manufacturing-core/contracts/v1/order-query.normal.json"
            ).read_text()
        ),
    )
    invocation["input"]["order_id"] = payload["order"]["id"]
    seen: list[tuple[str, str]] = []

    async def read_order(call: Any, context: ToolContext) -> ToolHandlerResult:
        seen.append((call.tool_id, context.world_id))
        return ToolHandlerResult(ToolResultStatus.SUCCESS, payload)

    result = asyncio.run(
        registry({"core.order.read": read_order}).dispatch(
            invocation, tool_context(invocation, WorldKind.PRIMARY)
        )
    )
    assert result.status is ToolResultStatus.SUCCESS
    assert result.tool_id == invocation["tool_id"]
    assert result.tool_version == invocation["tool_version"]
    assert result.invocation_id == invocation["invocation_id"]
    assert seen == [("core.order.read", invocation["world_id"])]


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        ({"tool_id": "shell.exec"}, "UNKNOWN_TOOL"),
        ({"tool_version": 2}, "INVALID_TOOL_INVOCATION"),
        ({"authority": "PROPOSE"}, "INVALID_TOOL_INVOCATION"),
        ({"input": {"order_id": "O-1", "sql": "select 1"}}, "INVALID_TOOL_INVOCATION"),
        ({"invocation_id": "not-a-uuid"}, "INVALID_TOOL_INVOCATION"),
    ],
)
def test_dispatch_rejects_unregistered_or_malformed_invocations(
    mutation: dict[str, Any], expected_code: str
) -> None:
    invocation = fixture("ai-tool.core-order-read.json")
    invocation.update(mutation)
    with pytest.raises(ToolDispatchError) as error:
        asyncio.run(
            registry().dispatch(invocation, tool_context(invocation, WorldKind.PRIMARY))
        )
    assert error.value.code == expected_code


def test_dispatch_rejects_wrong_world_task_allowlist_and_policy() -> None:
    invocation = fixture("ai-tool.twin-snapshot-read.json")
    context = tool_context(invocation, WorldKind.PRIMARY)
    wrong_world = ToolContext(
        world_id="another-world",
        world_kind=WorldKind.PRIMARY,
        task_type=context.task_type,
        allowed_tool_ids=context.allowed_tool_ids,
    )
    with pytest.raises(ToolDispatchError, match="WORLD_SCOPE_MISMATCH"):
        asyncio.run(registry().dispatch(invocation, wrong_world))

    no_tool = ToolContext(
        world_id=context.world_id,
        world_kind=context.world_kind,
        task_type=context.task_type,
        allowed_tool_ids=frozenset(),
    )
    with pytest.raises(ToolDispatchError, match="TOOL_NOT_ALLOWED_FOR_TASK"):
        asyncio.run(registry().dispatch(invocation, no_tool))

    with pytest.raises(ToolDispatchError, match="POLICY_DENIED"):
        asyncio.run(registry(authorized=False).dispatch(invocation, context))


def test_authorizer_exception_fails_closed_without_leaking_details() -> None:
    invocation = fixture("ai-tool.core-order-read.json")

    def unavailable(_definition: Any, _context: ToolContext) -> bool:
        raise RuntimeError("secret-bearing authorization backend response")

    runtime = ToolRegistry.load(ROOT, authorizer=unavailable)
    with pytest.raises(ToolDispatchError) as error:
        asyncio.run(
            runtime.dispatch(invocation, tool_context(invocation, WorldKind.PRIMARY))
        )
    assert error.value.code == "POLICY_UNAVAILABLE"
    assert "secret" not in str(error.value)


def test_simulation_requires_counterfactual_world_and_returns_bound_reference() -> None:
    invocation = fixture("ai-tool.simulate-recovery.json")
    output = {
        "simulation_run_id": "SIM-RUN-001",
        "world_id": invocation["world_id"],
        "branch_id": "BRANCH-001",
    }

    async def simulate(_call: Any, _context: ToolContext) -> ToolHandlerResult:
        return ToolHandlerResult(ToolResultStatus.SUCCESS, output)

    runtime = registry({"sim.recovery.counterfactual": simulate})
    primary_context = tool_context(invocation, WorldKind.PRIMARY)
    with pytest.raises(ToolDispatchError, match="WORLD_KIND_NOT_ALLOWED"):
        asyncio.run(runtime.dispatch(invocation, primary_context))

    result = asyncio.run(
        runtime.dispatch(invocation, tool_context(invocation, WorldKind.COUNTERFACTUAL))
    )
    assert result.status is ToolResultStatus.SUCCESS
    assert result.payload == output


def test_dispatch_keeps_proposal_as_bound_reference_and_never_execution() -> None:
    invocation = fixture("ai-tool.propose-recovery.json")
    payload: dict[str, Any] = {
        "proposal_id": "PROP-001",
        "proposal_revision": "proposal-r1",
        "world_id": invocation["world_id"],
        "base_revision": invocation["input"]["base_revision"],
        "evidence_refs": invocation["input"]["evidence_refs"],
    }

    async def propose(_call: Any, _context: ToolContext) -> ToolHandlerResult:
        return ToolHandlerResult(ToolResultStatus.SUCCESS, payload)

    result = asyncio.run(
        registry({"ai.recovery.propose": propose}).dispatch(
            invocation, tool_context(invocation, WorldKind.PRIMARY)
        )
    )
    assert result.status is ToolResultStatus.SUCCESS
    assert result.payload == payload
    assert "command" not in result.as_dict()

    mismatched = deepcopy(payload)
    mismatched["base_revision"] = "stale-revision"

    async def bad_proposal(_call: Any, _context: ToolContext) -> ToolHandlerResult:
        return ToolHandlerResult(ToolResultStatus.SUCCESS, mismatched)

    rejected = asyncio.run(
        registry({"ai.recovery.propose": bad_proposal}).dispatch(
            invocation, tool_context(invocation, WorldKind.PRIMARY)
        )
    )
    assert rejected.status is ToolResultStatus.FAILED
    assert rejected.error_code == "INVALID_TOOL_OUTPUT"


def test_failure_semantics_are_explicit_bounded_and_payload_free() -> None:
    invocation = fixture("ai-tool.core-order-read.json")

    async def unavailable(_call: Any, _context: ToolContext) -> ToolHandlerResult:
        raise ToolFailure(ToolResultStatus.DEPENDENCY_UNAVAILABLE, "CORE_UNAVAILABLE")

    unavailable_result = asyncio.run(
        registry({"core.order.read": unavailable}).dispatch(
            invocation, tool_context(invocation, WorldKind.PRIMARY)
        )
    )
    assert unavailable_result.status is ToolResultStatus.DEPENDENCY_UNAVAILABLE
    assert unavailable_result.error_code == "CORE_UNAVAILABLE"
    assert unavailable_result.payload is None

    async def timed_out(_call: Any, _context: ToolContext) -> ToolHandlerResult:
        raise TimeoutError

    timeout_result = asyncio.run(
        registry({"core.order.read": timed_out}).dispatch(
            invocation, tool_context(invocation, WorldKind.PRIMARY)
        )
    )
    assert timeout_result.status is ToolResultStatus.TIMEOUT
    assert timeout_result.error_code == "TOOL_TIMEOUT"
    assert timeout_result.payload is None

    async def unsafe_failure(_call: Any, _context: ToolContext) -> ToolHandlerResult:
        return ToolHandlerResult(
            ToolResultStatus.DEPENDENCY_UNAVAILABLE,
            payload={"sensitive": "upstream response"},
            error_code="upstream: sensitive response",
        )

    unsafe_result = asyncio.run(
        registry({"core.order.read": unsafe_failure}).dispatch(
            invocation, tool_context(invocation, WorldKind.PRIMARY)
        )
    )
    assert unsafe_result.status is ToolResultStatus.DEPENDENCY_UNAVAILABLE
    assert unsafe_result.error_code == "TOOL_FAILURE_UNCLASSIFIED"
    assert unsafe_result.payload is None


def test_typed_client_ports_bind_core_request_and_world_context() -> None:
    invocation = fixture("ai-tool.core-order-read.json")
    payload = cast(
        dict[str, Any],
        json.loads(
            (
                ROOT
                / "services/manufacturing-core/contracts/v1/order-query.normal.json"
            ).read_text()
        ),
    )
    invocation["input"]["order_id"] = payload["order"]["id"]
    seen: list[tuple[CoreOrderReadRequest, str]] = []

    class CoreClient:
        async def read_order(
            self, request: CoreOrderReadRequest, context: ToolContext
        ) -> dict[str, Any]:
            seen.append((request, context.world_id))
            return payload

    runtime = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(core=CoreClient()).handlers(),
        authorizer=lambda _definition, _context: True,
    )
    result = asyncio.run(
        runtime.dispatch(invocation, tool_context(invocation, WorldKind.PRIMARY))
    )
    assert result.status is ToolResultStatus.SUCCESS
    assert seen == [(CoreOrderReadRequest(order_id=payload["order"]["id"]), "primary")]


def test_typed_client_ports_bind_twin_simulator_and_proposal_inputs() -> None:
    twin_invocation = fixture("ai-tool.twin-snapshot-read.json")
    twin_invocation["world_id"] = "PRIMARY"
    twin_invocation["input"]["snapshot_revision"] = "twin-rev-184202"
    twin_payload = cast(
        dict[str, Any],
        json.loads(
            (
                ROOT
                / "services/manufacturing-core/contracts/v1/scheduling-snapshot.normal.json"
            ).read_text()
        ),
    )
    seen_twin: list[TwinSnapshotReadRequest] = []

    class TwinClient:
        async def read_snapshot(
            self, request: TwinSnapshotReadRequest, context: ToolContext
        ) -> dict[str, Any]:
            del context
            seen_twin.append(request)
            return twin_payload

    twin_runtime = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(twin=TwinClient()).handlers(),
        authorizer=lambda _definition, _context: True,
    )
    twin_result = asyncio.run(
        twin_runtime.dispatch(
            twin_invocation,
            tool_context(twin_invocation, WorldKind.PRIMARY),
        )
    )
    assert twin_result.status is ToolResultStatus.SUCCESS
    assert seen_twin == [TwinSnapshotReadRequest(snapshot_revision="twin-rev-184202")]

    sim_invocation = fixture("ai-tool.simulate-recovery.json")
    sim_payload = {
        "simulation_run_id": "SIM-RUN-001",
        "world_id": sim_invocation["world_id"],
        "branch_id": "BRANCH-001",
    }
    seen_sim: list[CounterfactualRecoveryRequest] = []

    class SimulatorClient:
        async def simulate_recovery(
            self, request: CounterfactualRecoveryRequest, context: ToolContext
        ) -> dict[str, Any]:
            del context
            seen_sim.append(request)
            return sim_payload

    sim_runtime = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(simulator=SimulatorClient()).handlers(),
        authorizer=lambda _definition, _context: True,
    )
    sim_result = asyncio.run(
        sim_runtime.dispatch(
            sim_invocation,
            tool_context(sim_invocation, WorldKind.COUNTERFACTUAL),
        )
    )
    assert sim_result.status is ToolResultStatus.SUCCESS
    assert seen_sim == [
        CounterfactualRecoveryRequest(
            scenario_id="GS-01-CF-001",
            change_set=("alternate-resource:CNC-002", "hold:LOT-001"),
        )
    ]

    proposal_invocation = fixture("ai-tool.propose-recovery.json")
    proposal_payload: dict[str, Any] = {
        "proposal_id": "PROP-001",
        "proposal_revision": "proposal-r1",
        "world_id": proposal_invocation["world_id"],
        "base_revision": proposal_invocation["input"]["base_revision"],
        "evidence_refs": proposal_invocation["input"]["evidence_refs"],
    }
    seen_proposal: list[RecoveryProposalRequest] = []

    class ProposalClient:
        async def create_proposal(
            self, request: RecoveryProposalRequest, context: ToolContext
        ) -> dict[str, Any]:
            del context
            seen_proposal.append(request)
            return proposal_payload

    proposal_runtime = ToolRegistry.load(
        ROOT,
        handlers=ToolClientPorts(proposals=ProposalClient()).handlers(),
        authorizer=lambda _definition, _context: True,
    )
    proposal_result = asyncio.run(
        proposal_runtime.dispatch(
            proposal_invocation,
            tool_context(proposal_invocation, WorldKind.PRIMARY),
        )
    )
    assert proposal_result.status is ToolResultStatus.SUCCESS
    trusted_context = tool_context(
        proposal_invocation, WorldKind.PRIMARY
    ).proposal_context
    assert trusted_context is not None
    assert seen_proposal == [
        RecoveryProposalRequest(
            action_kind="HOLD",
            proposal_context=trusted_context,
            initiated_by="operator:asrin",
        )
    ]
