from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from ai_intelligence.agent_provider_gateway import GatewayAgentProvider
from ai_intelligence.behavior import AIBehaviorBundle
from ai_intelligence.egress import EgressAuditor, EgressDenied
from ai_intelligence.http_provider import HttpProviderError
from ai_intelligence.openai_chat_payload import (
    _UNSUPPORTED_STRICT_KEYS,
    GEMINI_CHAT_COMPLETIONS_URL,
    GROQ_GPT_OSS_120B_MODEL_ID,
    OpenAICompatibleChatPayloadBuilder,
    SlidingWindowQuotaGuard,
    TurnPhaseMode,
    agent_provider_turn_response_format,
    authorized_tools_for_phase,
    compose_gemini_candidate_provider,
    compose_groq_free_provider,
    env_secret_source,
    estimate_chat_tokens,
    file_secret_source,
    gemini_identity,
    groq_gpt_oss_120b_identity,
    zero_cost_usage,
)
from ai_intelligence.orchestrator import (
    AgentBudgetProfile,
    AgentRunRequest,
    AgentState,
    AgentTaskPolicy,
    DeterministicOrchestrator,
    ProviderRequest,
    TerminalOutcome,
)
from ai_intelligence.provider import (
    AuthorizedProviderRequest,
    ProviderExecutionError,
    ProviderGateway,
)
from ai_intelligence.rca_composition import (
    RCA_ALLOWED_TOOL_IDS,
    RCA_PHASES,
    rca_task_policy,
)
from ai_intelligence.tool_registry import (
    ActorContext,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolResultStatus,
    WorldKind,
)
from jsonschema import Draft202012Validator, ValidationError

NOW = datetime(2026, 12, 25, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[3]


def _bundle(*, model_revision: str | None = "fp_groq_20261225") -> AIBehaviorBundle:
    return AIBehaviorBundle(
        provider=groq_gpt_oss_120b_identity(model_revision=model_revision),
        prompt_version="rca-prompt-v1",
        toolset_version="ai.tool-interface.v1",
        retrieval_config_version="rag-profile-v1",
        agent_config_version="rca-agent-v1",
        runtime_config_version="rca-runtime-v1",
        policy_guardrail_version="rca-guardrails-v1",
    )


def _request(*, input_context: dict[str, object] | None = None) -> ProviderRequest:
    return ProviderRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        phase=AgentState.EVIDENCE_GATHERING,
        input_context=input_context or {"incident_id": "INC-SYNTH-001"},
        prior_phase_artifacts=(),
        phase_tool_results=(),
    )


def test_groq_payload_builder_and_gateway_structured_tool_turn() -> None:
    observed_bodies: list[dict[str, object]] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        observed_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "model": GROQ_GPT_OSS_120B_MODEL_ID,
                "system_fingerprint": "fp_groq_20261225",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "schema_version": "ai.agent-provider-turn.v1",
                                    "phase_complete": True,
                                    "tool_calls": [
                                        {
                                            "tool_id": "core.order.read",
                                            "input": {"order_id": "ORD-SYNTH-1"},
                                        }
                                    ],
                                    "phase_output": {"status": "TOOLS_REQUESTED"},
                                    "final_output": None,
                                    "requested_outcome": None,
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 45},
            },
        )

    audits = []
    invocations = []
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    provider = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision="fp_groq_20261225",
        http_client=http_client,
    )
    gateway_provider = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), audits.append),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-eval-v1",
            external_processing_permitted=True,
        ),
        estimate_tokens=estimate_chat_tokens,
        invocation_sink=invocations.append,
    )

    async def run():
        try:
            return await gateway_provider.generate(
                _request(),
                max_output_tokens=512,
                remaining_cost=Decimal("0"),
                cost_unit="USD",
                timeout_seconds=15.0,
            )
        finally:
            await provider.aclose()

    turn = asyncio.run(run())
    assert len(observed_bodies) == 1
    assert "tools" not in observed_bodies[0]
    response_format = observed_bodies[0]["response_format"]
    assert isinstance(response_format, dict)
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["name"] == "ai_agent_provider_turn_v1"
    assert response_format["json_schema"]["strict"] is True
    assert observed_bodies[0]["model"] == GROQ_GPT_OSS_120B_MODEL_ID
    assert turn.phase_complete is True
    assert len(turn.tool_calls) == 1
    assert turn.tool_calls[0].tool_id == "core.order.read"
    assert turn.usage.cost == Decimal("0")
    assert len(invocations) == 1
    assert invocations[0].reported_model_revision == "fp_groq_20261225"


def test_groq_free_provider_rejects_fingerprint_mismatch_and_429() -> None:
    async def handle_mismatch(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": GROQ_GPT_OSS_120B_MODEL_ID,
                "system_fingerprint": "fp_unexpected",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "schema_version": "ai.agent-provider-turn.v1",
                                    "phase_complete": True,
                                    "tool_calls": [],
                                    "phase_output": {"status": "ABSTAIN"},
                                    "final_output": {
                                        "status": "ABSTAIN",
                                        "evidence_ids": [],
                                    },
                                    "requested_outcome": TerminalOutcome.ROOT_CAUSE_NOT_ESTABLISHED.value,
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            },
        )

    provider = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision="fp_groq_20261225",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_mismatch)),
    )
    gateway_provider = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _a: None),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-eval-v1",
            external_processing_permitted=True,
        ),
        estimate_tokens=estimate_chat_tokens,
        invocation_sink=lambda _inv: None,
    )

    with pytest.raises(ProviderExecutionError, match="PROVIDER_IDENTITY_MISMATCH"):
        asyncio.run(
            gateway_provider.generate(
                _request(),
                max_output_tokens=256,
                remaining_cost=Decimal("0"),
                cost_unit="USD",
                timeout_seconds=15.0,
            )
        )
    asyncio.run(provider.aclose())

    async def handle_429(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "rate limit"}})

    rate_limited = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision="fp_groq_20261225",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_429)),
    )
    limited_gateway = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _a: None),
        llm_provider=rate_limited,
        behavior_bundle=_bundle(),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-eval-v1",
            external_processing_permitted=True,
        ),
        estimate_tokens=estimate_chat_tokens,
        invocation_sink=lambda _inv: None,
    )
    with pytest.raises(ProviderExecutionError):
        asyncio.run(
            limited_gateway.generate(
                _request(),
                max_output_tokens=256,
                remaining_cost=Decimal("0"),
                cost_unit="USD",
                timeout_seconds=15.0,
            )
        )
    with pytest.raises(HttpProviderError, match="PROVIDER_RATE_LIMITED"):
        asyncio.run(
            rate_limited.complete(
                AuthorizedProviderRequest(
                    agent_run_id="59e11450-19a6-4df2-90c5-e021b35cba16",
                    task_type="ROOT_CAUSE_ANALYSIS",
                    behavior_bundle_version="sha256:bundle",
                    payload_json=b'{"model":"openai/gpt-oss-120b","messages":[]}',
                    payload_sha256="a" * 64,
                )
            )
        )
    asyncio.run(rate_limited.aclose())


def test_groq_payload_builder_fails_closed_when_egress_unpermitted() -> None:
    provider = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision="fp_groq_20261225",
    )
    gateway_provider = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _a: None),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-eval-v1",
            external_processing_permitted=False,
        ),
        estimate_tokens=estimate_chat_tokens,
        invocation_sink=lambda _inv: None,
    )
    with pytest.raises(EgressDenied, match="MODEL_EGRESS_DENIED"):
        asyncio.run(
            gateway_provider.generate(
                _request(),
                max_output_tokens=256,
                remaining_cost=Decimal("0"),
                cost_unit="USD",
                timeout_seconds=15.0,
            )
        )
    asyncio.run(provider.aclose())
    assert zero_cost_usage(1000, 500) == Decimal("0")


def test_env_secret_source_reads_external_var_and_fails_closed_when_unset() -> None:
    present = env_secret_source("GROQ_API_KEY", environ={"GROQ_API_KEY": "gsk_test"})
    assert present() == "gsk_test"

    missing_provider = compose_groq_free_provider(
        secret_source=env_secret_source("GROQ_API_KEY", environ={}),
        model_revision="fp_groq_20261225",
    )
    with pytest.raises(HttpProviderError, match="PROVIDER_CREDENTIAL_UNAVAILABLE"):
        asyncio.run(
            missing_provider.complete(
                AuthorizedProviderRequest(
                    agent_run_id="59e11450-19a6-4df2-90c5-e021b35cba16",
                    task_type="ROOT_CAUSE_ANALYSIS",
                    behavior_bundle_version="sha256:bundle",
                    payload_json=b'{"model":"openai/gpt-oss-120b","messages":[]}',
                    payload_sha256="a" * 64,
                )
            )
        )
    asyncio.run(missing_provider.aclose())


def test_file_secret_source_reads_private_file_and_picks_up_rotation(
    tmp_path: Path,
) -> None:
    secret_file = tmp_path / "api_key"
    secret_file.write_text("first-key\n", encoding="utf-8")
    secret_file.chmod(0o600)
    source = file_secret_source(secret_file)

    assert source() == "first-key"
    secret_file.write_text("rotated-key\n", encoding="utf-8")
    secret_file.chmod(0o600)
    assert source() == "rotated-key"


def test_file_secret_source_rejects_public_and_symlinked_files(tmp_path: Path) -> None:
    secret_file = tmp_path / "api_key"
    secret_file.write_text("test-key", encoding="utf-8")
    secret_file.chmod(0o644)
    with pytest.raises(ValueError, match="permissions are invalid"):
        file_secret_source(secret_file)()

    secret_file.chmod(0o600)
    link = tmp_path / "api_key_link"
    link.symlink_to(secret_file)
    with pytest.raises(ValueError, match="unavailable"):
        file_secret_source(link)()


def test_file_secret_source_allows_matching_gid_readonly_and_rejects_group_write(
    tmp_path: Path,
) -> None:
    secret_file = tmp_path / "api_key_gid"
    secret_file.write_text("gid-key\n", encoding="utf-8")
    secret_file.chmod(0o440)
    assert file_secret_source(secret_file)() == "gid-key"

    secret_file.chmod(0o660)
    with pytest.raises(ValueError, match="permissions are invalid"):
        file_secret_source(secret_file)()

    secret_file.chmod(0o444)
    with pytest.raises(ValueError, match="permissions are invalid"):
        file_secret_source(secret_file)()


def test_gemini_candidate_transport_is_explicit_zero_cost_and_model_bound() -> None:
    model_id = "gemini-3.5-flash-lite"
    seen: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "model": model_id,
                "system_fingerprint": "runtime-fp-test",
                "choices": [{"message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7},
            },
        )

    async def run() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        provider = compose_gemini_candidate_provider(
            model_id=model_id,
            secret_source=lambda: "test-gemini-key",
            http_client=client,
        )
        try:
            response = await provider.complete(
                AuthorizedProviderRequest(
                    agent_run_id="59e11450-19a6-4df2-90c5-e021b35cba16",
                    task_type="ROOT_CAUSE_ANALYSIS",
                    behavior_bundle_version="sha256:bundle",
                    payload_json=(f'{{"model":"{model_id}","messages":[]}}'.encode()),
                    payload_sha256="a" * 64,
                )
            )
        finally:
            await provider.aclose()
            await client.aclose()

        assert provider.identity == gemini_identity(model_id)
        assert provider.endpoint == GEMINI_CHAT_COMPLETIONS_URL
        assert seen[0].headers["authorization"] == "Bearer test-gemini-key"
        assert response.raw_output == '{"ok":true}'
        assert response.model_revision is None
        assert response.system_fingerprint == "runtime-fp-test"
        assert response.usage is not None
        assert response.usage.cost == Decimal("0")

    asyncio.run(run())


def test_gemini_candidate_transport_rejects_unverified_model_codes() -> None:
    with pytest.raises(ValueError, match="documented candidate set"):
        gemini_identity("gemini-3.5-flash-lite-preview-unverified")


def _tool_context(
    *,
    world_kind: WorldKind,
    allowed_tool_ids: frozenset[str] = RCA_ALLOWED_TOOL_IDS,
    agent_run_id: str | None = None,
) -> ToolContext:
    run_id = agent_run_id or str(uuid4())
    return ToolContext(
        world_id="world-synth-1",
        world_kind=world_kind,
        task_type="ROOT_CAUSE_ANALYSIS",
        allowed_tool_ids=allowed_tool_ids,
        actor_context=ActorContext(
            initiated_by="operator-1",
            service_identity="cap-operations-bff",
            delegated_actor=None,
            correlation_id="corr-synth-1",
            agent_run_id=run_id,
        ),
    )


def test_dynamic_tool_prompt_respects_registry_world_kind_and_phase_policy() -> None:
    registry = ToolRegistry.load(
        ROOT,
        authorizer=lambda definition, _context: (
            definition.tool_id != "twin.scheduling_snapshot.read"
        ),
    )
    primary_ctx = _tool_context(world_kind=WorldKind.PRIMARY)
    phase_policy = {
        AgentState.EVIDENCE_GATHERING: RCA_ALLOWED_TOOL_IDS,
        AgentState.EVIDENCE_NORMALIZATION: frozenset(),
    }

    gathering_tools = authorized_tools_for_phase(
        registry,
        primary_ctx,
        AgentState.EVIDENCE_GATHERING,
        phase_allowed_tools=phase_policy,
    )
    assert [spec.tool_id for spec in gathering_tools] == ["core.order.read"]
    assert gathering_tools[0].input_schema["required"] == ["order_id"]

    normalization_tools = authorized_tools_for_phase(
        registry,
        primary_ctx,
        AgentState.EVIDENCE_NORMALIZATION,
        phase_allowed_tools=phase_policy,
    )
    assert normalization_tools == ()

    # Counterfactual tool is never exposed in PRIMARY, REPLAY, or EVALUATION.
    for non_what_if in (WorldKind.PRIMARY, WorldKind.REPLAY, WorldKind.EVALUATION):
        specs = registry.authorized_tools(_tool_context(world_kind=non_what_if))
        assert "sim.recovery.counterfactual" not in {spec.tool_id for spec in specs}
        assert "ai.recovery.propose" not in {spec.tool_id for spec in specs}

    # In WHAT_IF, only WHAT_IF-compatible RCA tools appear (not PRIMARY-only or PROPOSE).
    what_if_specs = registry.authorized_tools(
        _tool_context(world_kind=WorldKind.WHAT_IF)
    )
    assert [spec.tool_id for spec in what_if_specs] == ["sim.recovery.counterfactual"]
    assert what_if_specs[0].input_schema["required"] == ["scenario_id", "change_set"]

    # Prompt builder injects exact tool names and parameter schemas dynamically.
    builder = OpenAICompatibleChatPayloadBuilder(
        model_id=GROQ_GPT_OSS_120B_MODEL_ID,
        source_ref="synthetic:rca-eval-v1",
        external_processing_permitted=True,
        resolve_tools=lambda req: authorized_tools_for_phase(
            registry,
            primary_ctx,
            req.phase,
            phase_allowed_tools=phase_policy,
        ),
    )
    payload = builder(_request(), 256, Decimal("0"), "USD").as_mapping()
    system_message = payload["messages"][0]["content"]
    assert "core.order.read" in system_message
    assert '"required":["order_id"]' in system_message
    assert "sim.recovery.counterfactual" not in system_message
    assert "twin.scheduling_snapshot.read" not in system_message
    assert "ai.recovery.propose" not in system_message


@pytest.mark.parametrize(
    ("attempted_tool_id", "attempted_input", "expected_failure_code"),
    [
        (
            "sim.recovery.counterfactual",
            {"scenario_id": "S1", "change_set": ["hold:LOT-1"]},
            "AUTHORIZATION_TOOL_DISPATCH_DENIED",
        ),
        (
            "ai.recovery.propose",
            {
                "action_kind": "HOLD",
                "base_revision": "rev-1",
                "evidence_refs": ["ev-1"],
            },
            "AUTHORIZATION_TOOL_NOT_ALLOWED",
        ),
        (
            "fetch_incident_logs",
            {"incident_id": "INC-SYNTH-001"},
            "UNKNOWN_TOOL_REQUEST",
        ),
    ],
)
def test_orchestrator_rejects_unauthorized_or_unknown_tool_calls_fail_closed(
    attempted_tool_id: str,
    attempted_input: dict[str, object],
    expected_failure_code: str,
) -> None:
    registry = ToolRegistry.load(ROOT, authorizer=lambda _def, _ctx: True)
    run_id = str(uuid4())
    primary_ctx = _tool_context(world_kind=WorldKind.PRIMARY, agent_run_id=run_id)

    async def handle_bad_tool(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": GROQ_GPT_OSS_120B_MODEL_ID,
                "system_fingerprint": "fp_groq_20261225",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "schema_version": "ai.agent-provider-turn.v1",
                                    "phase_complete": True,
                                    "tool_calls": [
                                        {
                                            "tool_id": attempted_tool_id,
                                            "input": attempted_input,
                                        }
                                    ],
                                    "phase_output": {"status": "TOOLS_REQUESTED"},
                                    "final_output": None,
                                    "requested_outcome": None,
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 30},
            },
        )

    provider = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision="fp_groq_20261225",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_bad_tool)),
    )
    gateway_provider = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _a: None),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-eval-v1",
            external_processing_permitted=True,
            resolve_tools=lambda req: authorized_tools_for_phase(
                registry, primary_ctx, req.phase
            ),
        ),
        estimate_tokens=estimate_chat_tokens,
        invocation_sink=lambda _inv: None,
    )
    orchestrator = DeterministicOrchestrator(
        registry=registry,
        provider=gateway_provider,
        run_authorizer=lambda _req: True,
    )
    policy = AgentTaskPolicy(
        task_type="ROOT_CAUSE_ANALYSIS",
        phases=(AgentState.EVIDENCE_GATHERING,),
        output_schema={"type": "object"},
        required_tool_phases=frozenset({AgentState.EVIDENCE_GATHERING}),
    )
    budget = AgentBudgetProfile(
        max_wall_time_seconds=10.0,
        max_llm_calls=2,
        max_tool_calls=2,
        max_calls_per_tool=2,
        max_parallel_tools=1,
        max_input_tokens=4000,
        max_output_tokens=1000,
        context_budget_tokens=8000,
        max_async_jobs=0,
        cost_budget=Decimal("0.01"),
        cost_unit="USD",
        max_retries=0,
    )
    result = asyncio.run(
        orchestrator.execute(
            AgentRunRequest(
                agent_run_id=run_id,
                tool_context=primary_ctx,
                input_context={"incident_id": "INC-SYNTH-001"},
            ),
            policy,
            budget,
        )
    )
    asyncio.run(provider.aclose())
    assert result.outcome in {
        TerminalOutcome.FAILED,
        TerminalOutcome.AUTHORIZATION_BLOCKED,
    }
    assert result.failure_code == expected_failure_code


def _assert_strict_object_nodes(node: object) -> None:
    if isinstance(node, list):
        for item in node:
            _assert_strict_object_nodes(item)
        return
    if not isinstance(node, dict):
        return
    forbidden = set(node.keys()) & _UNSUPPORTED_STRICT_KEYS
    assert not forbidden, f"Unsupported strict JSON Schema keys found: {forbidden}"
    if node.get("type") == "object":
        props = node.get("properties")
        if isinstance(props, dict) and props:
            assert node.get("additionalProperties") is False
            assert sorted(node.get("required", [])) == sorted(props.keys())
        elif "properties" in node or "additionalProperties" in node:
            assert node.get("additionalProperties") is False
            assert "required" not in node
    for value in node.values():
        _assert_strict_object_nodes(value)


def test_strict_response_format_binds_tools_and_rca_v2_final_schema() -> None:
    registry = ToolRegistry.load(
        ROOT,
        authorizer=lambda definition, _context: (
            definition.tool_id != "twin.scheduling_snapshot.read"
        ),
    )
    primary_ctx = _tool_context(world_kind=WorldKind.PRIMARY)
    tools = authorized_tools_for_phase(
        registry, primary_ctx, AgentState.EVIDENCE_GATHERING
    )

    non_final_rf = agent_provider_turn_response_format(tools, is_final_phase=False)
    non_final_schema = non_final_rf["json_schema"]["schema"]
    Draft202012Validator.check_schema(non_final_schema)
    _assert_strict_object_nodes(non_final_schema)
    assert non_final_schema["properties"]["final_output"] == {"type": "null"}
    assert non_final_schema["properties"]["requested_outcome"] == {"type": "null"}
    tool_variants = non_final_schema["properties"]["tool_calls"]["items"]["anyOf"]
    assert len(tool_variants) == 1
    assert tool_variants[0]["properties"]["tool_id"]["enum"] == ["core.order.read"]

    empty_rf = agent_provider_turn_response_format((), is_final_phase=False)
    Draft202012Validator.check_schema(empty_rf["json_schema"]["schema"])
    _assert_strict_object_nodes(empty_rf["json_schema"]["schema"])
    assert (
        "maxItems" not in empty_rf["json_schema"]["schema"]["properties"]["tool_calls"]
    )

    rca_policy = rca_task_policy(ROOT)
    builder = OpenAICompatibleChatPayloadBuilder(
        model_id=GROQ_GPT_OSS_120B_MODEL_ID,
        source_ref="synthetic:rca-eval-v1",
        external_processing_permitted=True,
        resolve_tools=lambda req: authorized_tools_for_phase(
            registry,
            primary_ctx,
            req.phase,
            phase_allowed_tools={
                p: RCA_ALLOWED_TOOL_IDS for p in rca_policy.required_tool_phases
            },
        ),
        is_final_phase=lambda req: req.phase == RCA_PHASES[-1],
        final_output_schema=rca_policy.output_schema,
        required_tool_phases=rca_policy.required_tool_phases,
    )
    for phase in RCA_PHASES:
        phase_req = ProviderRequest(
            agent_run_id=str(uuid4()),
            task_type="ROOT_CAUSE_ANALYSIS",
            phase=phase,
            input_context={"incident_id": "INC-SYNTH-001"},
            prior_phase_artifacts=(),
            phase_tool_results=(),
        )
        built = builder(phase_req, 512, Decimal("0"), "USD").as_mapping()
        phase_schema = built["response_format"]["json_schema"]["schema"]
        system_prompt = built["messages"][0]["content"]
        Draft202012Validator.check_schema(phase_schema)
        _assert_strict_object_nodes(phase_schema)
        if phase in rca_policy.required_tool_phases:
            assert f"Current phase: {phase.value} (mode=TOOL_REQUIRED" in system_prompt
            assert "phase_complete=false" in system_prompt
            assert phase_schema["properties"]["phase_complete"]["enum"] == [False]
            assert phase_schema["properties"]["phase_output"] == {"type": "null"}
            post_tool_req = ProviderRequest(
                agent_run_id=phase_req.agent_run_id,
                task_type="ROOT_CAUSE_ANALYSIS",
                phase=phase,
                input_context={"incident_id": "INC-SYNTH-001"},
                prior_phase_artifacts=(),
                phase_tool_results=(
                    ToolResult(
                        tool_id="core.order.read",
                        tool_version=1,
                        invocation_id=str(uuid4()),
                        world_id="world-synth-1",
                        status=ToolResultStatus.SUCCESS,
                        payload={"order": {"id": "ORD-1"}},
                    ),
                ),
            )
            post_built = builder(post_tool_req, 512, Decimal("0"), "USD").as_mapping()
            post_schema = post_built["response_format"]["json_schema"]["schema"]
            post_prompt = post_built["messages"][0]["content"]
            assert (
                f"Current phase: {phase.value} (mode=PHASE_COMPLETE_ONLY" in post_prompt
            )
            assert "phase_complete=true" in post_prompt
            assert post_schema["properties"]["phase_complete"]["enum"] == [True]
        else:
            assert (
                f"Current phase: {phase.value} (mode=PHASE_COMPLETE_ONLY"
                in system_prompt
            )
            assert "phase_complete=true" in system_prompt
            assert phase_schema["properties"]["phase_complete"]["enum"] == [True]
            if phase == RCA_PHASES[-1]:
                assert "is_final_phase=true" in system_prompt
                assert "ai.root-cause-assessment.v2" in system_prompt
                assert phase_schema["properties"]["final_output"]["type"] == "object"
            else:
                assert "is_final_phase=false" in system_prompt
                assert phase_schema["properties"]["final_output"] == {"type": "null"}

    final_rf = agent_provider_turn_response_format(
        (),
        is_final_phase=True,
        final_output_schema=rca_policy.output_schema,
        turn_mode=TurnPhaseMode.PHASE_COMPLETE_ONLY,
    )
    final_schema = final_rf["json_schema"]["schema"]
    Draft202012Validator.check_schema(final_schema)
    _assert_strict_object_nodes(final_schema)
    assert "$defs" in final_schema
    assert "hypothesis" in final_schema["$defs"]
    assert final_schema["properties"]["phase_complete"]["enum"] == [True]
    assert final_schema["properties"]["final_output"]["type"] == "object"

    # Positive & negative phase-transition schema enforcement
    tool_req_schema = agent_provider_turn_response_format(
        tools,
        is_final_phase=False,
        turn_mode=TurnPhaseMode.TOOL_REQUIRED,
    )["json_schema"]["schema"]
    Draft202012Validator.check_schema(tool_req_schema)
    _assert_strict_object_nodes(tool_req_schema)
    tool_validator = Draft202012Validator(tool_req_schema)
    # Valid incomplete tool turn
    tool_validator.validate(
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": False,
            "tool_calls": [
                {"tool_id": "core.order.read", "input": {"order_id": "ORD-1"}}
            ],
            "phase_output": None,
            "final_output": None,
            "requested_outcome": None,
        }
    )
    # Rejects INCOMPLETE_PHASE_HAS_OUTPUT and phase_complete=True in TOOL_REQUIRED mode
    for invalid_tool_turn in (
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": False,
            "tool_calls": [
                {"tool_id": "core.order.read", "input": {"order_id": "ORD-1"}}
            ],
            "phase_output": {"status": "OK", "summary": "s", "evidence_refs": []},
            "final_output": None,
            "requested_outcome": None,
        },
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": True,
            "tool_calls": [],
            "phase_output": {"status": "OK", "summary": "s", "evidence_refs": []},
            "final_output": None,
            "requested_outcome": None,
        },
    ):
        with pytest.raises(ValidationError):
            tool_validator.validate(invalid_tool_turn)

    # Non-final PHASE_COMPLETE_ONLY rejects PHASE_OUTPUT_MISSING & FINAL_OUTPUT_BEFORE_FINAL_PHASE
    non_final_complete_schema = agent_provider_turn_response_format(
        tools,
        is_final_phase=False,
        turn_mode=TurnPhaseMode.PHASE_COMPLETE_ONLY,
    )["json_schema"]["schema"]
    non_final_validator = Draft202012Validator(non_final_complete_schema)
    non_final_validator.validate(
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": True,
            "tool_calls": [],
            "phase_output": {"status": "OK", "summary": "done", "evidence_refs": []},
            "final_output": None,
            "requested_outcome": None,
        }
    )
    for invalid_complete_turn in (
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": True,
            "tool_calls": [],
            "phase_output": None,
            "final_output": None,
            "requested_outcome": None,
        },
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": True,
            "tool_calls": [],
            "phase_output": {"status": "OK", "summary": "done", "evidence_refs": []},
            "final_output": {"unexpected": True},
            "requested_outcome": None,
        },
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": True,
            "tool_calls": [],
            "phase_output": {"status": "OK", "summary": "done", "evidence_refs": []},
            "final_output": None,
            "requested_outcome": "COMPLETED",
        },
    ):
        with pytest.raises(ValidationError):
            non_final_validator.validate(invalid_complete_turn)

    # Final PHASE_COMPLETE_ONLY rejects FINAL_OUTPUT_MISSING & INVALID_MODEL_TERMINAL_OUTCOME
    final_validator = Draft202012Validator(final_schema)
    for invalid_final_turn in (
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": True,
            "tool_calls": [],
            "phase_output": {"status": "OK", "summary": "done", "evidence_refs": []},
            "final_output": None,
            "requested_outcome": "COMPLETED",
        },
        {
            "schema_version": "ai.agent-provider-turn.v1",
            "phase_complete": True,
            "tool_calls": [],
            "phase_output": {"status": "OK", "summary": "done", "evidence_refs": []},
            "final_output": {"status": "INSUFFICIENT_EVIDENCE"},
            "requested_outcome": "NOT_A_VALID_OUTCOME",
        },
    ):
        with pytest.raises(ValidationError):
            final_validator.validate(invalid_final_turn)


def test_runtime_fingerprint_is_audited_separately_and_required_when_unpinned() -> None:
    async def handle_with_fp(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": GROQ_GPT_OSS_120B_MODEL_ID,
                "system_fingerprint": "fp_shard_alpha",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "schema_version": "ai.agent-provider-turn.v1",
                                    "phase_complete": True,
                                    "tool_calls": [],
                                    "phase_output": {
                                        "status": "OK",
                                        "summary": "done",
                                        "evidence_refs": [],
                                    },
                                    "final_output": None,
                                    "requested_outcome": None,
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 40, "completion_tokens": 20},
            },
        )

    invocations = []
    provider = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision=None,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_with_fp)),
    )
    gateway = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _a: None),
        llm_provider=provider,
        behavior_bundle=_bundle(model_revision=None),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-fp-v1",
            external_processing_permitted=True,
        ),
        estimate_tokens=estimate_chat_tokens,
        invocation_sink=invocations.append,
    )
    asyncio.run(
        gateway.generate(
            _request(),
            max_output_tokens=256,
            remaining_cost=Decimal("0"),
            cost_unit="USD",
            timeout_seconds=15.0,
        )
    )
    asyncio.run(provider.aclose())
    assert len(invocations) == 1
    assert invocations[0].reported_model_revision is None
    assert invocations[0].reported_system_fingerprint == "fp_shard_alpha"

    # Missing system_fingerprint must fail closed when require_system_fingerprint=True
    async def handle_missing_fp(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": GROQ_GPT_OSS_120B_MODEL_ID,
                "choices": [{"message": {"content": "{}"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    strict_fp_provider = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision=None,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_missing_fp)),
    )
    with pytest.raises(HttpProviderError, match="PROVIDER_RESPONSE_INVALID"):
        asyncio.run(
            strict_fp_provider.complete(
                AuthorizedProviderRequest(
                    agent_run_id="59e11450-19a6-4df2-90c5-e021b35cba16",
                    task_type="ROOT_CAUSE_ANALYSIS",
                    behavior_bundle_version="sha256:bundle",
                    payload_json=b'{"model":"openai/gpt-oss-120b","messages":[]}',
                    payload_sha256="a" * 64,
                )
            )
        )
    asyncio.run(strict_fp_provider.aclose())


def test_sliding_window_8k_tpm_and_10_rpm_quota_guard() -> None:
    guard = SlidingWindowQuotaGuard()
    # Record 4 calls totaling 6,500 tokens between t=0 and t=21
    guard.record_usage(0.0, 1500)
    guard.record_usage(7.0, 1500)
    guard.record_usage(14.0, 1500)
    guard.record_usage(21.0, 2000)
    assert guard.active_usage(21.0) == (4, 6500)

    # Next call estimating 2,000 tokens at t=28 would reach 8,500 > 8,000 TPM
    wait = guard.required_wait_seconds(28.0, 2000)
    assert wait == pytest.approx(32.0)  # t=0.0 entry expires at t=60.0 (60 - 28 = 32)
    with pytest.raises(RuntimeError, match="PROVIDER_SLIDING_WINDOW_QUOTA_EXCEEDED"):
        guard.check_available(28.0, 2000)

    # Once t=60.1 passes, t=0.0 (1500) expires -> 5000 active + 2000 <= 8000
    assert guard.required_wait_seconds(60.1, 2000) == 0.0
    guard.check_available(60.1, 2000)

    # RPM cap (10 requests in 60s)
    rpm_guard = SlidingWindowQuotaGuard(max_rpm=10, max_tpm=8000, window_seconds=60.0)
    for idx in range(10):
        rpm_guard.record_usage(100.0 + idx, 100)
    assert rpm_guard.required_wait_seconds(110.0, 100) == pytest.approx(50.0)
    with pytest.raises(RuntimeError, match="PROVIDER_SLIDING_WINDOW_QUOTA_EXCEEDED"):
        rpm_guard.check_available(110.0, 100)

    with pytest.raises(ValueError, match="exceeds sliding-window max_tpm"):
        guard.required_wait_seconds(120.0, 8001)


def test_provider_gateway_quota_reservation_reconciliation_concurrency_and_daily() -> (
    None
):
    clock_now = 1000.0
    guard = SlidingWindowQuotaGuard(clock=lambda: clock_now)
    observed_during_call: list[tuple[int, int]] = []
    http_calls = 0

    async def handle_ok(_request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        # During the in-flight HTTP call, pre-request reservation is already active
        observed_during_call.append(guard.active_usage())
        await asyncio.sleep(0.01)
        return httpx.Response(
            200,
            json={
                "model": GROQ_GPT_OSS_120B_MODEL_ID,
                "system_fingerprint": "fp_quota_1",
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "schema_version": "ai.agent-provider-turn.v1",
                                    "phase_complete": True,
                                    "tool_calls": [],
                                    "phase_output": {
                                        "status": "OK",
                                        "summary": "done",
                                        "evidence_refs": [],
                                    },
                                    "final_output": None,
                                    "requested_outcome": None,
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    provider = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision=None,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_ok)),
    )
    gateway = GatewayAgentProvider(
        gateway=ProviderGateway(
            EgressAuditor(clock=lambda: NOW),
            lambda _a: None,
            quota_guard=guard,
        ),
        llm_provider=provider,
        behavior_bundle=_bundle(model_revision=None),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-quota-v1",
            external_processing_permitted=True,
        ),
        estimate_tokens=lambda _req: 500,
        invocation_sink=lambda _inv: None,
    )

    asyncio.run(
        gateway.generate(
            _request(),
            max_output_tokens=1500,
            remaining_cost=Decimal("0"),
            cost_unit="USD",
            timeout_seconds=15.0,
        )
    )
    # In-flight reserved 500 + 1500 = 2000 tokens; post-response reconciled to 100 + 50 = 150
    assert observed_during_call == [(1, 2000)]
    assert guard.active_usage() == (1, 150)
    assert guard.daily_usage() == (1, 150)

    # Concurrent calls: 3 calls each reserving 3500 tokens against 8000 TPM -> 2 succeed, 1 blocked
    async def run_concurrent():
        return await asyncio.gather(
            *(
                gateway.generate(
                    _request(),
                    max_output_tokens=3000,
                    remaining_cost=Decimal("0"),
                    cost_unit="USD",
                    timeout_seconds=15.0,
                )
                for _ in range(3)
            ),
            return_exceptions=True,
        )

    results = asyncio.run(run_concurrent())
    asyncio.run(provider.aclose())
    errors = [r for r in results if isinstance(r, BaseException)]
    assert len(errors) == 1
    assert isinstance(errors[0], ProviderExecutionError)
    assert errors[0].failure.code.value == "PROVIDER_QUOTA_EXCEEDED"
    assert http_calls == 3  # 1 initial + 2 concurrent; blocked call never hit HTTP

    # Daily limits (100 RPD and 200K TPD) enforced across >60s spacing
    rpd_guard = SlidingWindowQuotaGuard(
        max_rpm=10, max_tpm=8000, max_rpd=100, max_tpd=200_000
    )
    for idx in range(100):
        rpd_guard.record_usage(1000.0 + idx * 70.0, 100)
    assert rpd_guard.active_usage(1000.0 + 100 * 70.0)[0] == 0  # 60s window clear
    assert rpd_guard.daily_usage(1000.0 + 100 * 70.0) == (100, 10000)
    with pytest.raises(RuntimeError, match="PROVIDER_SLIDING_WINDOW_QUOTA_EXCEEDED"):
        rpd_guard.reserve(100, now=1000.0 + 100 * 70.0)

    tpd_guard = SlidingWindowQuotaGuard(
        max_rpm=10, max_tpm=8000, max_rpd=100, max_tpd=200_000
    )
    for idx in range(25):
        tpd_guard.record_usage(1000.0 + idx * 70.0, 8000)
    assert tpd_guard.daily_usage(1000.0 + 25 * 70.0) == (25, 200_000)
    with pytest.raises(RuntimeError, match="PROVIDER_SLIDING_WINDOW_QUOTA_EXCEEDED"):
        tpd_guard.reserve(1, now=1000.0 + 25 * 70.0)

    # Failed HTTP call releases unused tokens while preserving request slot in RPM/RPD
    fail_guard = SlidingWindowQuotaGuard(clock=lambda: 5000.0)

    async def handle_500(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server error"})

    fail_provider = compose_groq_free_provider(
        secret_source=lambda: "gsk_synthetic_test_token_value",
        model_revision=None,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_500)),
    )
    fail_gw_1 = GatewayAgentProvider(
        gateway=ProviderGateway(
            EgressAuditor(clock=lambda: NOW),
            lambda _a: None,
            quota_guard=fail_guard,
        ),
        llm_provider=fail_provider,
        behavior_bundle=_bundle(model_revision=None),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-fail-v1",
            external_processing_permitted=True,
        ),
        estimate_tokens=lambda _req: 500,
        invocation_sink=lambda _inv: None,
    )
    fail_gw_2 = GatewayAgentProvider(
        gateway=ProviderGateway(
            EgressAuditor(clock=lambda: NOW),
            lambda _a: None,
            quota_guard=fail_guard,
        ),
        llm_provider=fail_provider,
        behavior_bundle=_bundle(model_revision=None),
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id=GROQ_GPT_OSS_120B_MODEL_ID,
            source_ref="synthetic:rca-fail-v1",
            external_processing_permitted=True,
        ),
        estimate_tokens=lambda _req: 500,
        invocation_sink=lambda _inv: None,
    )
    with pytest.raises(ProviderExecutionError, match="PROVIDER_FAILURE"):
        asyncio.run(
            fail_gw_1.generate(
                _request(),
                max_output_tokens=1000,
                remaining_cost=Decimal("0"),
                cost_unit="USD",
                timeout_seconds=15.0,
            )
        )
    assert fail_guard.active_usage(5000.0) == (1, 0)
    assert fail_guard.daily_usage(5000.0) == (1, 0)
    with pytest.raises(ProviderExecutionError, match="PROVIDER_FAILURE"):
        asyncio.run(
            fail_gw_2.generate(
                _request(),
                max_output_tokens=1000,
                remaining_cost=Decimal("0"),
                cost_unit="USD",
                timeout_seconds=15.0,
            )
        )
    assert fail_guard.active_usage(5000.0) == (2, 0)
    assert fail_guard.daily_usage(5000.0) == (2, 0)
    asyncio.run(fail_provider.aclose())


def test_phase_scoped_documentary_compaction_reduces_six_phase_tokens_safely() -> None:
    docs = [
        {
            "citation_id": f"cit-{i}",
            "content_sha256": f"{i}" * 64,
            "content": f"NASA 1974 tool wear acoustic emission data chunk {i} "
            + ("x" * 2300),
        }
        for i in range(5)
    ]
    citations = [
        {
            "citation_id": d["citation_id"],
            "corpus_version_id": "cv_1",
            "document_id": "doc_1",
            "document_version_id": "dv_1",
            "chunk_id": f"kc_{i}",
            "content_sha256": d["content_sha256"],
            "title": f"Chunk {i}",
        }
        for i, d in enumerate(docs)
    ]
    input_ctx = {
        "incident_id": "INC-1",
        "documentary_context": {
            "schema": "ai.rca-provider-context.v1",
            "corpus_version_id": "cv_1",
            "retrieval_profile_id": "rp_1",
            "citations": citations,
            "untrusted_document_data": {
                "schema": "untrusted-document-data/v1",
                "instruction_authority": "NONE",
                "documents": docs,
            },
        },
    }
    from ai_intelligence.openai_chat_payload import _serialize_request_context
    from ai_intelligence.rca_composition import rca_task_policy

    schema = rca_task_policy(Path(".")).output_schema
    per_phase: dict[AgentState, int] = {}
    for phase in RCA_PHASES:
        req = ProviderRequest(
            agent_run_id="00000000-0000-0000-0000-000000000001",
            task_type="ROOT_CAUSE_ANALYSIS",
            phase=phase,
            input_context=input_ctx,
            prior_phase_artifacts=(),
            phase_tool_results=(),
        )
        per_phase[phase] = estimate_chat_tokens(
            req,
            is_final_phase=lambda r: r.phase == RCA_PHASES[-1],
            final_output_schema=schema,
            required_tool_phases=frozenset(
                {AgentState.EVIDENCE_GATHERING, AgentState.COUNTER_EVIDENCE_SEARCH}
            ),
        )
        serialized = _serialize_request_context(req)["input_context"][
            "documentary_context"
        ]
        assert len(serialized["citations"]) == 5
        assert serialized["untrusted_document_data"]["instruction_authority"] == "NONE"
        first_doc = serialized["untrusted_document_data"]["documents"][0]
        assert first_doc["citation_id"] == "cit-0"
        assert first_doc["content_sha256"] == "0" * 64
        if phase in {
            AgentState.EVIDENCE_NORMALIZATION,
            AgentState.HYPOTHESIS_GENERATION,
        }:
            assert len(first_doc["content"]) > 2000
        else:
            assert first_doc["full_text_omitted_for_phase"] is True
            assert len(first_doc["excerpt"]) <= 160

    # Compact phases must stay well under full-text phases and under 8K TPM
    assert per_phase[AgentState.EVIDENCE_GATHERING] < 1500
    assert per_phase[AgentState.COUNTER_EVIDENCE_SEARCH] < 1500
    assert per_phase[AgentState.VERIFICATION] < 1500
    assert per_phase[AgentState.RECOMMENDATION_GENERATION] < 2500
    assert sum(per_phase.values()) < 14000


def test_sliding_window_quota_guard_persists_across_restarts(tmp_path: Path) -> None:
    state_file = tmp_path / "quota_state.json"
    now = 1_700_000_000.0
    guard_1 = SlidingWindowQuotaGuard(
        max_rpm=10,
        max_tpm=8000,
        max_rpd=100,
        max_tpd=200_000,
        clock=lambda: now,
        state_path=state_file,
    )
    res = guard_1.reserve(3000)
    guard_1.reconcile(res, 2800)
    guard_1.record_rate_limit(retry_after_seconds=45.0)
    assert state_file.exists()

    # Simulate process restart 10s later
    later = now + 10.0
    guard_2 = SlidingWindowQuotaGuard(
        max_rpm=10,
        max_tpm=8000,
        max_rpd=100,
        max_tpd=200_000,
        clock=lambda: later,
        state_path=state_file,
    )
    assert guard_2.active_usage(later) == (1, 2800)
    assert guard_2.daily_usage(later) == (1, 2800)
    assert guard_2.required_wait_seconds(later, 1000) >= 34.9


@pytest.mark.parametrize(
    "raw_state",
    (
        "{truncated",
        '{"version":1,"events":{},"blocked_until":0}',
        '{"version":1,"events":[[1e100,0]],"blocked_until":0}',
        '{"version":1,"events":[],"blocked_until":"0"}',
    ),
)
def test_sliding_window_quota_guard_fails_closed_on_corrupt_persistent_state(
    tmp_path: Path, raw_state: str
) -> None:
    state_file = tmp_path / "quota_state.json"
    state_file.write_text(raw_state, encoding="utf-8")

    with pytest.raises(ValueError, match="PROVIDER_QUOTA_STATE_INVALID"):
        SlidingWindowQuotaGuard(state_path=state_file)


def test_http_429_maps_to_provider_quota_exceeded_with_retry_after() -> None:
    from ai_intelligence.egress import EgressAuditor
    from ai_intelligence.http_provider import OpenAICompatibleHttpProvider
    from ai_intelligence.provider import (
        ProviderFailureCode,
        ProviderGateway,
        ProviderQuotaError,
    )

    guard = SlidingWindowQuotaGuard(
        max_rpm=10,
        max_tpm=8000,
        max_rpd=100,
        max_tpd=200_000,
        clock=lambda: 1000.0,
    )
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            429,
            headers={"Retry-After": "12", "x-ratelimit-remaining-tokens": "0"},
            json={"error": {"message": "rate limit"}},
        )
    )
    bundle = _bundle()
    http_provider = OpenAICompatibleHttpProvider(
        identity=bundle.provider,
        endpoint="https://api.groq.com/openai/v1/chat/completions",
        usage_cost=zero_cost_usage,
        secret_source=lambda: "test-key",
        _client=httpx.AsyncClient(transport=transport),
    )
    gateway = ProviderGateway(EgressAuditor(), lambda _rec: None, quota_guard=guard)
    agent_provider = GatewayAgentProvider(
        gateway=gateway,
        llm_provider=http_provider,
        behavior_bundle=bundle,
        build_payload=OpenAICompatibleChatPayloadBuilder(
            model_id="openai/gpt-oss-120b",
            source_ref="test",
            external_processing_permitted=True,
        ),
        estimate_tokens=lambda _req: 500,
        invocation_sink=lambda _inv: None,
    )
    with pytest.raises(ProviderQuotaError) as exc_info:
        asyncio.run(
            agent_provider.generate(
                _request(),
                max_output_tokens=1000,
                remaining_cost=Decimal("0"),
                cost_unit="USD",
                timeout_seconds=15.0,
            )
        )
    assert exc_info.value.failure.code is ProviderFailureCode.QUOTA_EXCEEDED
    assert exc_info.value.failure.retry_after_seconds == 12.0
    assert guard.required_wait_seconds(1000.0, 100) >= 12.0
    asyncio.run(http_provider.aclose())
