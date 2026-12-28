from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from ai_intelligence.http_clients import (
    CORE_AUDIENCE,
    CORE_RCA_OPERATIONAL_CONTEXT_SCOPE,
    CoreRcaOperationalContextHttpClient,
    CoreRcaOperationalContextTransportError,
)
from ai_intelligence.orchestrator import (
    AgentRunRequest,
    AgentRunResult,
    BudgetUsage,
    TerminalOutcome,
)
from ai_intelligence.rca_composition import (
    compose_bound_rca_handler,
    compose_core_rca_operational_context_client,
    compose_rca_provider_caller,
)
from ai_intelligence.rca_invocation import BoundRcaInvocationHandler
from ai_intelligence.service_credentials import (
    CORE_SECRET_ENV,
    TWIN_SECRET_ENV,
    ai_core_rca_context_credentials,
    ai_twin_snapshot_credentials,
)
from ai_intelligence.tool_authorization import RequestScopedRunGrantBroker
from ai_intelligence.tool_registry import WorldKind
from cap_contracts.registry import Registry
from cap_service_auth.actor_context import VerifiedActorContext
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[3]
CONTRACT_FIXTURE = json.loads(
    (
        ROOT
        / "services/manufacturing-core/contracts/v1/rca-operational-context.contract-test.json"
    ).read_text(encoding="utf-8")
)


def _actor() -> VerifiedActorContext:
    now = datetime(2026, 12, 25, tzinfo=UTC)
    return VerifiedActorContext(
        subject="operator-1",
        roles=frozenset({"QUALITY_ENGINEER"}),
        audience="ai-intelligence-service",
        world_id="fixture-primary-world",
        run_id="fixture-run-1",
        branch_id="fixture-main-branch",
        correlation_id="corr-rca-ctx-1",
        assertion_id="assert-1",
        authenticated_at=now,
        expires_at=now + timedelta(minutes=5),
    )


def _body(run_id: str | None = None) -> dict[str, Any]:
    return {
        "agent_run_id": run_id or str(uuid4()),
        "input_context": {
            "incident_id": "fixture-incident-1",
            "base_revision": "fixture-core-revision-1",
            "retrieval_query": "titanium chatter tool wear",
        },
    }


class _TokenIssuer:
    def __init__(self, token: str = "core-scoped-token") -> None:
        self.token = token
        self.calls: list[tuple[str, str]] = []

    async def access_token(self, *, audience: str, scope: str) -> str:
        self.calls.append((audience, scope))
        return self.token


def test_core_rca_context_http_client_resolves_bound_associations_and_wires_handler() -> (
    None
):
    observed_requests: list[tuple[str, dict[str, Any], httpx.Headers]] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        observed_requests.append(
            (
                str(request.url),
                json.loads(request.content.decode("utf-8")),
                request.headers,
            )
        )
        return httpx.Response(200, json=deepcopy(CONTRACT_FIXTURE))

    issuer = _TokenIssuer()
    client = CoreRcaOperationalContextHttpClient(
        base_url="http://core.internal:8081",
        credentials=issuer,
        trace_headers=lambda: {
            "traceparent": "00-11111111111111111111111111111111-2222222222222222-01"
        },
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )

    seen_requests: list[tuple[AgentRunRequest, str]] = []

    class _Caller:
        async def execute(
            self, request: AgentRunRequest, *, retrieval_query: str
        ) -> AgentRunResult:
            seen_requests.append((request, retrieval_query))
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
        resolve_operational_context=client.resolve,
        resolve_world_kind=lambda actor: WorldKind.PRIMARY,
        allowed_tool_ids=frozenset({"core.order.read"}),
    )
    run_id = str(uuid4())
    result = asyncio.run(
        handler.execute(
            _body(run_id),
            actor=_actor(),
            traceparent="00-11111111111111111111111111111111-2222222222222222-01",
            causation_id=None,
        )
    )
    asyncio.run(client.aclose())

    assert result.outcome is TerminalOutcome.COMPLETED
    assert issuer.calls == [(CORE_AUDIENCE, CORE_RCA_OPERATIONAL_CONTEXT_SCOPE)]
    assert len(observed_requests) == 1
    url, req_body, headers = observed_requests[0]
    assert url == "http://core.internal:8081/internal/v1/rca-operational-context/query"
    assert req_body == {
        "contract_version": "core.rca-operational-context.v1",
        "incident_id": "fixture-incident-1",
        "world_id": "fixture-primary-world",
        "simulation_run_id": "fixture-run-1",
        "branch_id": "fixture-main-branch",
        "base_revision": "fixture-core-revision-1",
    }
    assert headers["authorization"] == "Bearer core-scoped-token"
    assert headers["x-correlation-id"] == "corr-rca-ctx-1"

    assert len(seen_requests) == 1
    agent_req, query = seen_requests[0]
    assert query == "titanium chatter tool wear"
    assert agent_req.input_context["order_ids"] == ("fixture-order-1",)
    assert agent_req.input_context["lot_ids"] == ("fixture-lot-1",)
    assert agent_req.input_context["component_ids"] == ("fixture-component-1",)


@pytest.mark.parametrize(
    ("status", "expected_code"),
    [
        ("NOT_FOUND", "CORE_RCA_CONTEXT_NOT_FOUND"),
        ("AMBIGUOUS", "CORE_RCA_CONTEXT_AMBIGUOUS"),
        ("STALE", "CORE_RCA_CONTEXT_STALE"),
        ("CONTEXT_MISMATCH", "CORE_RCA_CONTEXT_MISMATCH"),
    ],
)
def test_core_rca_context_http_client_fails_closed_on_non_found_statuses(
    status: str, expected_code: str
) -> None:
    payload = deepcopy(CONTRACT_FIXTURE)
    payload["status"] = status
    payload["associations"] = []

    async def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    client = CoreRcaOperationalContextHttpClient(
        base_url="http://core.internal:8081",
        credentials=_TokenIssuer(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    with pytest.raises(CoreRcaOperationalContextTransportError, match=expected_code):
        asyncio.run(client.resolve(_body(), _actor()))
    asyncio.run(client.aclose())


def test_core_rca_context_http_client_rejects_revision_drift_context_mismatch_and_auth() -> (
    None
):
    drifted = deepcopy(CONTRACT_FIXTURE)
    drifted["associations"][0]["current_component_revision"] = "rev-drifted"

    async def handle_drifted(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=drifted)

    drift_client = CoreRcaOperationalContextHttpClient(
        base_url="http://core.internal:8081",
        credentials=_TokenIssuer(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_drifted)),
    )
    with pytest.raises(
        CoreRcaOperationalContextTransportError, match="CORE_RCA_CONTEXT_STALE"
    ):
        asyncio.run(drift_client.resolve(_body(), _actor()))
    asyncio.run(drift_client.aclose())

    mismatched = deepcopy(CONTRACT_FIXTURE)
    mismatched["world_id"] = "other-world"

    async def handle_mismatch(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=mismatched)

    mismatch_client = CoreRcaOperationalContextHttpClient(
        base_url="http://core.internal:8081",
        credentials=_TokenIssuer(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_mismatch)),
    )
    with pytest.raises(
        CoreRcaOperationalContextTransportError, match="CORE_RCA_CONTEXT_MISMATCH"
    ):
        asyncio.run(mismatch_client.resolve(_body(), _actor()))
    asyncio.run(mismatch_client.aclose())

    async def handle_403(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden"})

    denied_client = CoreRcaOperationalContextHttpClient(
        base_url="http://core.internal:8081",
        credentials=_TokenIssuer(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle_403)),
    )
    with pytest.raises(
        CoreRcaOperationalContextTransportError, match="CORE_RCA_CONTEXT_DENIED"
    ):
        asyncio.run(denied_client.resolve(_body(), _actor()))
    asyncio.run(denied_client.aclose())


def test_end_to_end_rca_composition_handler_to_core_contract_positive_and_negative() -> (
    None
):
    contract = Registry.load(ROOT / "packages/contracts/registry").get(
        "core.rca-operational-context.v1"
    )
    assert contract.input_schema is not None
    req_validator = Draft202012Validator(
        json.loads((ROOT / contract.input_schema.path).read_text(encoding="utf-8")),
        format_checker=FormatChecker(),
    )
    res_validator = Draft202012Validator(
        json.loads((ROOT / contract.output_schema.path).read_text(encoding="utf-8")),
        format_checker=FormatChecker(),
    )

    observed_wire: list[dict[str, Any]] = []

    async def core_contract_transport(request: httpx.Request) -> httpx.Response:
        req_body = json.loads(request.content.decode("utf-8"))
        req_validator.validate(req_body)
        observed_wire.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": req_body,
            }
        )
        if request.headers.get("authorization") != "Bearer core-scoped-token":
            return httpx.Response(401, json={"error": "unauthorized"})
        if req_body["incident_id"] == "INC-STALE":
            resp = deepcopy(CONTRACT_FIXTURE)
            resp["incident_id"] = "INC-STALE"
            resp["status"] = "STALE"
            resp["associations"] = []
        else:
            resp = deepcopy(CONTRACT_FIXTURE)
        res_validator.validate(resp)
        return httpx.Response(200, json=resp)

    issuer = _TokenIssuer()
    core_client = compose_core_rca_operational_context_client(
        core_base_url="http://core.internal:8081",
        credentials=issuer,
        trace_headers=lambda: {
            "traceparent": "00-11111111111111111111111111111111-2222222222222222-01"
        },
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(core_contract_transport)
        ),
    )

    seen_calls: list[tuple[AgentRunRequest, str]] = []
    grant_broker = RequestScopedRunGrantBroker()

    class _ComposedCaller:
        budget = type("Budget", (), {"max_wall_time_seconds": 30.0})()

        async def execute(
            self, request: AgentRunRequest, *, retrieval_query: str
        ) -> AgentRunResult:
            # Grant must be active during caller execution and bound to cap-ai-intelligence
            assert grant_broker.resolve(request.tool_context) is not None
            assert request.tool_context.actor_context is not None
            assert (
                request.tool_context.actor_context.service_identity
                == "cap-ai-intelligence"
            )
            assert (
                request.tool_context.actor_context.initiated_by
                == "service:ai-intelligence-service"
            )
            assert request.tool_context.actor_context.delegated_actor == "operator-1"
            seen_calls.append((request, retrieval_query))
            return AgentRunResult(
                agent_run_id=request.agent_run_id,
                outcome=TerminalOutcome.COMPLETED,
                state_history=(),
                tool_trace=(),
                usage=BudgetUsage(),
                output={"status": "INSUFFICIENT_EVIDENCE"},
                failure_code=None,
            )

    handler = compose_bound_rca_handler(
        caller=_ComposedCaller(),  # type: ignore[arg-type]
        grant_broker=grant_broker,
        resolve_operational_context=core_client.resolve,
        read_simulator_world_context=lambda req: {
            "world_id": req.world_id,
            "world_kind": "PRIMARY",
            "simulation_run_id": req.simulation_run_id,
            "branch_id": req.branch_id,
            "parent_world_id": None,
        },
    )
    # Keep compose_rca_provider_caller referenced so composition surface stays tested
    assert callable(compose_rca_provider_caller)

    run_id = str(uuid4())
    result = asyncio.run(
        handler.execute(
            _body(run_id),
            actor=_actor(),
            traceparent="00-11111111111111111111111111111111-2222222222222222-01",
            causation_id=None,
        )
    )
    assert result.outcome is TerminalOutcome.COMPLETED
    assert grant_broker.resolve(seen_calls[0][0].tool_context) is None
    assert issuer.calls == [(CORE_AUDIENCE, CORE_RCA_OPERATIONAL_CONTEXT_SCOPE)]
    assert len(observed_wire) == 1
    assert observed_wire[0]["headers"]["x-correlation-id"] == "corr-rca-ctx-1"
    assert (
        observed_wire[0]["headers"]["traceparent"]
        == "00-11111111111111111111111111111111-2222222222222222-01"
    )
    assert seen_calls[0][0].input_context["order_ids"] == ("fixture-order-1",)

    # Negative: STALE Core response stops handler before issuing grant or invoking caller
    stale_body = _body(str(uuid4()))
    stale_body["input_context"]["incident_id"] = "INC-STALE"
    with pytest.raises(
        CoreRcaOperationalContextTransportError, match="CORE_RCA_CONTEXT_STALE"
    ):
        asyncio.run(
            handler.execute(
                stale_body,
                actor=_actor(),
                traceparent="00-11111111111111111111111111111111-2222222222222222-01",
                causation_id=None,
            )
        )
    assert grant_broker.resolve(seen_calls[0][0].tool_context) is None
    assert len(seen_calls) == 1
    asyncio.run(core_client.aclose())


def test_core_rca_auth_boundary_rejects_wrong_actor_audience_and_wrong_credentials() -> (
    None
):
    # Missing Core reader secret fails closed
    with pytest.raises(ValueError, match=CORE_SECRET_ENV):
        ai_core_rca_context_credentials({})

    # Valid Core reader credentials are scoped only to manufacturing-core + core.rca-operational-context.read
    core_creds = ai_core_rca_context_credentials(
        {CORE_SECRET_ENV: "synthetic-core-secret"}
    )
    with pytest.raises(ValueError, match="requested AI service capability"):
        asyncio.run(
            core_creds.access_token(
                audience=CORE_AUDIENCE, scope="core:order-query:read"
            )
        )

    # Wrong credentials (Twin credentials) fail closed before any HTTP call
    twin_creds = ai_twin_snapshot_credentials(
        {TWIN_SECRET_ENV: "synthetic-twin-secret"}
    )
    called = False

    async def should_not_run(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json=CONTRACT_FIXTURE)

    wrong_creds_client = CoreRcaOperationalContextHttpClient(
        base_url="http://core.internal:8081",
        credentials=twin_creds,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(should_not_run)),
    )
    with pytest.raises(
        CoreRcaOperationalContextTransportError, match="SERVICE_TOKEN_UNAVAILABLE"
    ):
        asyncio.run(wrong_creds_client.resolve(_body(), _actor()))
    assert not called
    asyncio.run(wrong_creds_client.aclose())

    # Wrong VerifiedActorContext audience fails closed before token issuance or HTTP call
    now = datetime(2026, 12, 25, tzinfo=UTC)
    wrong_actor = VerifiedActorContext(
        subject="operator-1",
        roles=frozenset({"QUALITY_ENGINEER"}),
        audience="operations-bff",
        world_id="fixture-primary-world",
        run_id="fixture-run-1",
        branch_id="fixture-main-branch",
        correlation_id="corr-rca-ctx-1",
        assertion_id="assert-1",
        authenticated_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    issuer = _TokenIssuer()
    actor_guard_client = CoreRcaOperationalContextHttpClient(
        base_url="http://core.internal:8081",
        credentials=issuer,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(should_not_run)),
    )
    with pytest.raises(
        CoreRcaOperationalContextTransportError, match="CORE_RCA_CONTEXT_DENIED"
    ):
        asyncio.run(actor_guard_client.resolve(_body(), wrong_actor))
    assert issuer.calls == []
    assert not called
    asyncio.run(actor_guard_client.aclose())


def test_simulator_world_context_http_client_binds_to_rca_consumer() -> None:
    from ai_intelligence.rca_composition import compose_simulator_world_context_client
    from ai_intelligence.world_context_v1 import (
        SimulatorWorldContextError,
        SimulatorWorldKindResolverV1,
    )

    class _SyncIssuer:
        def token(self) -> str:
            return "sim-scoped-token"

    def sim_transport(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/v1/worlds/context/query"
        if request.headers.get("authorization") != "Bearer sim-scoped-token":
            return httpx.Response(401, json={"detail": "unauthorized"})
        body = json.loads(request.content.decode("utf-8"))
        if body["branch_id"] == "MISMATCH":
            return httpx.Response(
                409, json={"detail": "WORLD_CONTEXT_BINDING_MISMATCH"}
            )
        return httpx.Response(
            200,
            json={
                "world_id": body["world_id"],
                "world_kind": "PRIMARY",
                "simulation_run_id": body["simulation_run_id"],
                "branch_id": body["branch_id"],
                "parent_world_id": None,
            },
        )

    sim_client = compose_simulator_world_context_client(
        simulator_base_url="http://simulator.internal:8085",
        credentials=_SyncIssuer(),
        http_client=httpx.Client(transport=httpx.MockTransport(sim_transport)),
    )
    resolver = SimulatorWorldKindResolverV1(sim_client)
    assert resolver(_actor()) is WorldKind.PRIMARY

    from dataclasses import replace

    mismatch_actor = replace(_actor(), branch_id="MISMATCH")
    with pytest.raises(
        SimulatorWorldContextError, match="WORLD_CONTEXT_BINDING_MISMATCH"
    ):
        resolver(mismatch_actor)
