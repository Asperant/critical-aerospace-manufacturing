from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from ai_intelligence.clients import CoreOrderReadRequest
from ai_intelligence.http_clients import (
    CORE_AUDIENCE,
    CORE_ORDER_QUERY_SCOPE,
    CoreOrderQueryHttpClient,
    CoreOrderQueryTransportError,
)
from ai_intelligence.tool_registry import ActorContext, ToolContext, WorldKind

ROOT = Path(__file__).resolve().parents[3]
ORDER = json.loads(
    (
        ROOT / "services/manufacturing-core/contracts/v1/order-query.normal.json"
    ).read_text(encoding="utf-8")
)


class _Tokens:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    async def access_token(self, *, audience: str, scope: str) -> str:
        self.requests.append((audience, scope))
        return "keycloak-service-token"


def _context(*, service_identity: str = "cap-ai-intelligence") -> ToolContext:
    return ToolContext(
        world_id="DEMO-WORLD",
        world_kind=WorldKind.PRIMARY,
        task_type="RCA",
        allowed_tool_ids=frozenset({"core.order.read"}),
        actor_context=ActorContext(
            initiated_by="user-123",
            service_identity=service_identity,
            delegated_actor=None,
            correlation_id="corr-123",
            agent_run_id="19e92f64-81ee-4e2e-b68f-91689ed21045",
        ),
    )


def test_core_client_binds_auth_world_correlation_and_validated_closure() -> None:
    async def scenario() -> None:
        tokens = _Tokens()
        seen: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=ORDER)

        transport = httpx.MockTransport(handle)
        client = CoreOrderQueryHttpClient(
            base_url="http://core:8081",
            credentials=tokens,
            trace_headers=lambda: {
                "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
            },
            http_client=httpx.AsyncClient(transport=transport),
        )
        result = await client.read_order(CoreOrderReadRequest("O-NORMAL"), _context())

        assert result == ORDER
        assert tokens.requests == [(CORE_AUDIENCE, CORE_ORDER_QUERY_SCOPE)]
        assert (
            str(seen[0].url)
            == "http://core:8081/internal/v1/worlds/DEMO-WORLD/orders/O-NORMAL"
        )
        assert seen[0].headers["authorization"] == "Bearer keycloak-service-token"
        assert seen[0].headers["x-correlation-id"] == "corr-123"
        assert (
            seen[0].headers["x-cap-context-version"]
            == "bff.core-order-query-context.v1"
        )
        assert seen[0].headers["x-source-timestamp"].endswith("Z")
        assert (
            seen[0].headers["traceparent"]
            == "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
        )
        await client._client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "CORE_ORDER_QUERY_DENIED"),
        (403, "CORE_ORDER_QUERY_DENIED"),
        (409, "CORE_ORDER_QUERY_UNAVAILABLE"),
        (503, "CORE_ORDER_QUERY_UNAVAILABLE"),
    ],
)
def test_core_client_maps_auth_scope_and_unavailable_responses(
    status: int, expected: str
) -> None:
    async def scenario() -> None:
        client = CoreOrderQueryHttpClient(
            base_url="http://core:8081",
            credentials=_Tokens(),
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _request: httpx.Response(status))
            ),
        )
        with pytest.raises(CoreOrderQueryTransportError, match=expected):
            await client.read_order(CoreOrderReadRequest("O-NORMAL"), _context())
        await client._client.aclose()

    asyncio.run(scenario())


def test_core_client_rejects_untrusted_actor_and_contradictory_response() -> None:
    async def scenario() -> None:
        tokens = _Tokens()
        client = CoreOrderQueryHttpClient(
            base_url="http://core:8081",
            credentials=tokens,
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _request: httpx.Response(
                        200, json={**ORDER, "order": {**ORDER["order"], "id": "OTHER"}}
                    )
                )
            ),
        )
        with pytest.raises(CoreOrderQueryTransportError, match="AI_SERVICE_IDENTITY"):
            await client.read_order(
                CoreOrderReadRequest("O-NORMAL"),
                _context(service_identity="another-service"),
            )
        assert tokens.requests == []
        with pytest.raises(CoreOrderQueryTransportError, match="IDENTITY_MISMATCH"):
            await client.read_order(CoreOrderReadRequest("O-NORMAL"), _context())
        await client._client.aclose()

    asyncio.run(scenario())
