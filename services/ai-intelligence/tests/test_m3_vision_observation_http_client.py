from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import httpx
import pytest
from ai_intelligence.http_clients import (
    VISION_AUDIENCE,
    VISION_OBSERVATION_QUERY_SCOPE,
    M3VisionRouteVisitBinding,
    VisionObservationQueryHttpClient,
    VisionObservationQueryTransportError,
)
from ai_intelligence.tool_registry import ActorContext, ToolContext, WorldKind

ROOT = Path(__file__).resolve().parents[3]
RESPONSE = json.loads(
    (
        ROOT
        / "services/vision-service/contracts/v1/inspection-observation-query.v1.json"
    ).read_text(encoding="utf-8")
)


class _Tokens:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    async def access_token(self, *, audience: str, scope: str) -> str:
        self.requests.append((audience, scope))
        return "vision-read-token"


def _binding() -> M3VisionRouteVisitBinding:
    return M3VisionRouteVisitBinding(
        world_id="world-dev-001",
        simulation_run_id="run-0007",
        branch_id="branch-primary-7",
        observation_id=RESPONSE["observation_id"],
        lot_id="L-REENTRANT-2",
        lot_revision="lot-r6",
        serialized_component_id="C-REENTRANT-1",
        serialized_component_revision="component-r7",
        route_visit_id="V-10",
        operation_id="OP-HEAT-01",
        operation_revision="operation-r5",
        simulation_tick=1250,
    )


def _context(*, service_identity: str = "cap-ai-intelligence") -> ToolContext:
    return ToolContext(
        world_id="world-dev-001",
        world_kind=WorldKind.PRIMARY,
        task_type="M3_DATA_INGESTION",
        allowed_tool_ids=frozenset(),
        actor_context=ActorContext(
            initiated_by="research-runner",
            service_identity=service_identity,
            delegated_actor=None,
            correlation_id="corr-m3-001",
            agent_run_id="19e92f64-81ee-4e2e-b68f-91689ed21045",
        ),
    )


def test_m3_vision_read_binds_authenticated_response_and_route_provenance() -> None:
    async def scenario() -> None:
        tokens = _Tokens()
        requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json=RESPONSE)

        client = VisionObservationQueryHttpClient(
            base_url="http://vision:8084",
            credentials=tokens,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        )
        result = await client.read_observation(_binding(), _context())

        assert tokens.requests == [(VISION_AUDIENCE, VISION_OBSERVATION_QUERY_SCOPE)]
        assert str(requests[0].url).startswith(
            "http://vision:8084/internal/v1/worlds/world-dev-001/runs/run-0007/"
            "branches/branch-primary-7/observations/"
        )
        assert requests[0].url.params["serialized_component_revision"] == "component-r7"
        assert requests[0].url.params["route_visit_id"] == "V-10"
        assert requests[0].headers["authorization"] == "Bearer vision-read-token"
        assert requests[0].headers["x-correlation-id"] == "corr-m3-001"
        assert result["observation"] == RESPONSE["observation"]
        assert result["canonical_route_visit"] == {
            "operation_id": "OP-HEAT-01",
            "operation_revision": "operation-r5",
            "simulation_tick": 1250,
        }
        assert "label" not in result
        await client._client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "VISION_OBSERVATION_QUERY_DENIED"),
        (403, "VISION_OBSERVATION_QUERY_DENIED"),
        (503, "VISION_OBSERVATION_QUERY_UNAVAILABLE"),
    ],
)
def test_m3_vision_read_fails_closed_on_denied_or_unavailable(
    status: int, expected: str
) -> None:
    async def scenario() -> None:
        client = VisionObservationQueryHttpClient(
            base_url="http://vision:8084",
            credentials=_Tokens(),
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _request: httpx.Response(status))
            ),
        )
        with pytest.raises(VisionObservationQueryTransportError, match=expected):
            await client.read_observation(_binding(), _context())
        await client._client.aclose()

    asyncio.run(scenario())


def test_m3_vision_read_rejects_untrusted_actor_or_provenance_mismatch() -> None:
    async def scenario() -> None:
        tokens = _Tokens()
        wrong = copy.deepcopy(RESPONSE)
        wrong["observation"]["subject"]["lot_revision"] = "lot-r-other"
        client = VisionObservationQueryHttpClient(
            base_url="http://vision:8084",
            credentials=tokens,
            http_client=httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _request: httpx.Response(200, json=wrong)
                )
            ),
        )
        with pytest.raises(VisionObservationQueryTransportError, match="IDENTITY"):
            await client.read_observation(
                _binding(), _context(service_identity="another-service")
            )
        assert tokens.requests == []
        with pytest.raises(VisionObservationQueryTransportError, match="BINDING"):
            await client.read_observation(_binding(), _context())
        await client._client.aclose()

    asyncio.run(scenario())
