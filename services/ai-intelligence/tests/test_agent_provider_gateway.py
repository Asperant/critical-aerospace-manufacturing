from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from ai_intelligence.agent_provider_gateway import (
    AgentProviderResponseError,
    GatewayAgentProvider,
)
from ai_intelligence.behavior import AIBehaviorBundle, ProviderIdentity, ProviderMode
from ai_intelligence.egress import (
    EgressAuditor,
    EgressDenied,
    FieldEgressAttestation,
    OutboundPayload,
)
from ai_intelligence.http_provider import HttpQuotaExceededError
from ai_intelligence.orchestrator import AgentState, ProviderRequest, TerminalOutcome
from ai_intelligence.provider import (
    AuthorizedProviderRequest,
    ProviderGateway,
    ProviderResponse,
    ProviderUsage,
)

NOW = datetime(2026, 12, 23, tzinfo=UTC)


def _identity() -> ProviderIdentity:
    return ProviderIdentity(
        provider_id="fixture-provider",
        model_id="fixture-model",
        mode=ProviderMode.LOCAL,
        provider_version="fixture-adapter-v1",
        model_revision="fixture-revision",
    )


def _bundle() -> AIBehaviorBundle:
    return AIBehaviorBundle(
        provider=_identity(),
        prompt_version="rca-prompt-v1",
        toolset_version="ai.tool-interface.v1",
        retrieval_config_version="rag-profile-fixture-v1",
        agent_config_version="rca-agent-v1",
        runtime_config_version="rca-runtime-v1",
        policy_guardrail_version="rca-guardrails-v1",
    )


def _request() -> ProviderRequest:
    return ProviderRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        phase=AgentState.HYPOTHESIS_GENERATION,
        input_context={"incident_id": "INCIDENT-1"},
        prior_phase_artifacts=(),
        phase_tool_results=(),
    )


def _turn_json() -> str:
    return (
        '{"schema_version":"ai.agent-provider-turn.v1",'
        '"phase_complete":true,"tool_calls":[],"phase_output":{"status":"ABSTAIN"},'
        '"final_output":{"status":"ABSTAIN","evidence_ids":[]},'
        '"requested_outcome":"ROOT_CAUSE_NOT_ESTABLISHED"}'
    )


class LocalProvider:
    identity = _identity()

    def __init__(self, response: ProviderResponse) -> None:
        self.response = response
        self.requests: list[AuthorizedProviderRequest] = []

    async def complete(self, request: AuthorizedProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        return self.response


def _payload_builder(
    _request: ProviderRequest,
    _max_output_tokens: int,
    _remaining_cost: Decimal,
    _cost_unit: str,
) -> OutboundPayload:
    body = {"prompt": "Structured RCA phase request"}
    return OutboundPayload.from_mapping(
        body,
        [
            FieldEgressAttestation(
                path="/prompt",
                source_ref="server-owned:rca-prompt-v1",
                project_secret=False,
                oracle_truth=False,
                external_processing_permitted=True,
            )
        ],
    )


def test_gateway_agent_provider_maps_audited_turn_and_adapter_usage() -> None:
    provider = LocalProvider(
        ProviderResponse(
            provider_id=_identity().provider_id,
            model_id=_identity().model_id,
            model_revision=_identity().model_revision,
            raw_output=_turn_json(),
            usage=ProviderUsage(12, 8, Decimal("0")),
        )
    )
    audits = []
    invocations = []
    composed = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), audits.append),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=_payload_builder,
        estimate_tokens=lambda _request: 12,
        invocation_sink=invocations.append,
    )
    request = _request()

    result = asyncio.run(
        composed.generate(
            request,
            max_output_tokens=16,
            remaining_cost=Decimal("0"),
            cost_unit="USD",
            timeout_seconds=2,
        )
    )

    assert result.phase_complete is True
    assert result.requested_outcome is TerminalOutcome.ROOT_CAUSE_NOT_ESTABLISHED
    assert result.final_output == {"status": "ABSTAIN", "evidence_ids": []}
    assert (result.usage.input_tokens, result.usage.output_tokens) == (12, 8)
    assert result.usage.cost == Decimal("0")
    assert audits[0].decision.value == "ALLOW"
    assert invocations[0].behavior_bundle_version == _bundle().version
    assert provider.requests[0].agent_run_id == request.agent_run_id
    assert provider.requests[0].payload_sha256 == audits[0].payload_sha256


def test_gateway_agent_provider_retries_one_short_429_on_same_provider() -> None:
    class One429Provider(LocalProvider):
        calls = 0

        async def complete(
            self, request: AuthorizedProviderRequest
        ) -> ProviderResponse:
            self.calls += 1
            if self.calls == 1:
                raise HttpQuotaExceededError(retry_after_seconds=0.01)
            return await super().complete(request)

    provider = One429Provider(
        ProviderResponse(
            provider_id=_identity().provider_id,
            model_id=_identity().model_id,
            model_revision=_identity().model_revision,
            raw_output=_turn_json(),
            usage=ProviderUsage(12, 8, Decimal("0")),
        )
    )
    composed = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _record: None),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=_payload_builder,
        estimate_tokens=lambda _request: 12,
        invocation_sink=lambda _invocation: None,
        provider_retry_limit=1,
        max_provider_retry_after_seconds=1.0,
    )

    result = asyncio.run(
        composed.generate(
            _request(),
            max_output_tokens=16,
            remaining_cost=Decimal("0"),
            cost_unit="USD",
            timeout_seconds=2,
        )
    )

    assert provider.calls == 2
    assert result.usage.cost == Decimal("0")


def test_gateway_agent_provider_denies_unattested_payload_before_adapter() -> None:
    provider = LocalProvider(
        ProviderResponse(
            provider_id=_identity().provider_id,
            model_id=_identity().model_id,
            model_revision=_identity().model_revision,
            raw_output=_turn_json(),
            usage=ProviderUsage(12, 8, Decimal("0")),
        )
    )
    invocations = []

    def unattested(
        _request: ProviderRequest,
        _max_output_tokens: int,
        _remaining_cost: Decimal,
        _cost_unit: str,
    ) -> OutboundPayload:
        return OutboundPayload.from_mapping({"prompt": "unattested"}, [])

    composed = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _record: None),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=unattested,
        estimate_tokens=lambda _request: 12,
        invocation_sink=invocations.append,
    )

    with pytest.raises(EgressDenied):
        asyncio.run(
            composed.generate(
                _request(),
                max_output_tokens=16,
                remaining_cost=Decimal("1"),
                cost_unit="USD",
                timeout_seconds=2,
            )
        )
    assert provider.requests == []
    assert invocations == []


def test_gateway_agent_provider_rejects_missing_usage_metadata() -> None:
    provider = LocalProvider(
        ProviderResponse(
            provider_id=_identity().provider_id,
            model_id=_identity().model_id,
            model_revision=_identity().model_revision,
            raw_output=_turn_json(),
        )
    )
    composed = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _record: None),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=_payload_builder,
        estimate_tokens=lambda _request: 12,
        invocation_sink=lambda _invocation: None,
    )

    with pytest.raises(AgentProviderResponseError, match="usage metadata"):
        asyncio.run(
            composed.generate(
                _request(),
                max_output_tokens=16,
                remaining_cost=Decimal("1"),
                cost_unit="USD",
                timeout_seconds=2,
            )
        )


def test_gateway_agent_provider_rejects_unversioned_or_extra_provider_fields() -> None:
    provider = LocalProvider(
        ProviderResponse(
            provider_id=_identity().provider_id,
            model_id=_identity().model_id,
            model_revision=_identity().model_revision,
            raw_output='{"schema_version":"ai.agent-provider-turn.v1",'
            '"phase_complete":true,"tool_calls":[],"phase_output":null,'
            '"final_output":null,"requested_outcome":null,"policy_override":true}',
            usage=ProviderUsage(12, 8, Decimal("0")),
        )
    )
    composed = GatewayAgentProvider(
        gateway=ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _record: None),
        llm_provider=provider,
        behavior_bundle=_bundle(),
        build_payload=_payload_builder,
        estimate_tokens=lambda _request: 12,
        invocation_sink=lambda _invocation: None,
    )

    with pytest.raises(AgentProviderResponseError, match="contract is invalid"):
        asyncio.run(
            composed.generate(
                _request(),
                max_output_tokens=16,
                remaining_cost=Decimal("1"),
                cost_unit="USD",
                timeout_seconds=2,
            )
        )


def test_gateway_agent_provider_retries_once_on_transient_503_preserving_audit() -> (
    None
):
    import httpx
    from ai_intelligence.behavior import AIBehaviorBundle
    from ai_intelligence.http_provider import OpenAICompatibleHttpProvider
    from ai_intelligence.provider import (
        ProviderIdentity,
        ProviderMode,
        ProviderTransientError,
    )

    attempts = 0
    invocations: list[object] = []
    remote_id = ProviderIdentity(
        provider_id="fixture-provider",
        model_id="fixture-model",
        mode=ProviderMode.REMOTE,
        provider_version="1.0",
        model_revision=None,
    )
    remote_bundle = AIBehaviorBundle(
        provider=remote_id,
        prompt_version="rca-prompt-v1",
        toolset_version="rca-tools-v1",
        retrieval_config_version="rag-v1",
        agent_config_version="rca-agent-v1",
        runtime_config_version="rca-runtime-v1",
        policy_guardrail_version="rca-guardrails-v1",
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, text="upstream overloaded")
        return httpx.Response(
            200,
            json={
                "model": _identity().model_id,
                "system_fingerprint": "fp-pinned",
                "choices": [{"message": {"content": _turn_json()}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            },
        )

    async def scenario() -> None:
        nonlocal attempts
        provider = OpenAICompatibleHttpProvider(
            identity=remote_id,
            endpoint="https://provider.example/v1/chat/completions",
            usage_cost=lambda _in, _out: Decimal("0"),
            secret_source=lambda: "secret-token",
            _client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        composed = GatewayAgentProvider(
            gateway=ProviderGateway(
                EgressAuditor(known_secrets=("secret-token",), clock=lambda: NOW),
                lambda _record: None,
            ),
            llm_provider=provider,
            behavior_bundle=remote_bundle,
            build_payload=_payload_builder,
            estimate_tokens=lambda _request: 12,
            invocation_sink=invocations.append,
            provider_retry_limit=1,
            max_provider_retry_after_seconds=0.05,
        )
        try:
            turn = await composed.generate(
                _request(),
                max_output_tokens=16,
                remaining_cost=Decimal("0"),
                cost_unit="USD",
                timeout_seconds=2,
            )
            assert turn.phase_complete is True
            assert attempts == 2
            assert len(invocations) == 1

            # Tight deadline prevents retry and surfaces ProviderTransientError
            attempts = 0
            with pytest.raises(ProviderTransientError):
                await composed.generate(
                    _request(),
                    max_output_tokens=16,
                    remaining_cost=Decimal("0"),
                    cost_unit="USD",
                    timeout_seconds=0.01,
                )
            assert attempts == 1
        finally:
            await provider.aclose()

    asyncio.run(scenario())


def test_gateway_agent_provider_does_not_retry_401_authorization_failure() -> None:
    import httpx
    from ai_intelligence.behavior import AIBehaviorBundle
    from ai_intelligence.http_provider import OpenAICompatibleHttpProvider
    from ai_intelligence.provider import (
        ProviderExecutionError,
        ProviderIdentity,
        ProviderMode,
        ProviderTransientError,
    )

    attempts = 0
    remote_id = ProviderIdentity(
        provider_id="fixture-provider",
        model_id="fixture-model",
        mode=ProviderMode.REMOTE,
        provider_version="1.0",
        model_revision=None,
    )
    remote_bundle = AIBehaviorBundle(
        provider=remote_id,
        prompt_version="rca-prompt-v1",
        toolset_version="rca-tools-v1",
        retrieval_config_version="rag-v1",
        agent_config_version="rca-agent-v1",
        runtime_config_version="rca-runtime-v1",
        policy_guardrail_version="rca-guardrails-v1",
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(401, text="bad key")

    async def scenario() -> None:
        nonlocal attempts
        provider = OpenAICompatibleHttpProvider(
            identity=remote_id,
            endpoint="https://provider.example/v1/chat/completions",
            usage_cost=lambda _in, _out: Decimal("0"),
            secret_source=lambda: "secret-token",
            _client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        composed = GatewayAgentProvider(
            gateway=ProviderGateway(
                EgressAuditor(known_secrets=("secret-token",), clock=lambda: NOW),
                lambda _record: None,
            ),
            llm_provider=provider,
            behavior_bundle=remote_bundle,
            build_payload=_payload_builder,
            estimate_tokens=lambda _request: 12,
            invocation_sink=lambda _inv: None,
            provider_retry_limit=1,
            max_provider_retry_after_seconds=0.05,
        )
        try:
            with pytest.raises(ProviderExecutionError) as exc_info:
                await composed.generate(
                    _request(),
                    max_output_tokens=16,
                    remaining_cost=Decimal("0"),
                    cost_unit="USD",
                    timeout_seconds=2,
                )
            assert not isinstance(exc_info.value, ProviderTransientError)
            assert attempts == 1
        finally:
            await provider.aclose()

    asyncio.run(scenario())
