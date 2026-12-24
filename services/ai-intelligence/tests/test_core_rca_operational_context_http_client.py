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
from ai_intelligence.rca_invocation import BoundRcaInvocationHandler
from ai_intelligence.tool_authorization import RequestScopedRunGrantBroker
from ai_intelligence.tool_registry import WorldKind
from cap_service_auth.actor_context import VerifiedActorContext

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
