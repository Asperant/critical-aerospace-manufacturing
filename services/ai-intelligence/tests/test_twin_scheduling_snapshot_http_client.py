from __future__ import annotations

import asyncio
import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from ai_intelligence.clients import TwinSnapshotReadRequest
from ai_intelligence.http_clients import (
    TWIN_SCHEDULING_SNAPSHOT_SCOPE,
    TwinSchedulingSnapshotHttpClient,
    TwinSchedulingSnapshotTransportError,
)
from ai_intelligence.tool_registry import ActorContext, ToolContext, WorldKind

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT = json.loads(
    (
        ROOT
        / "services/manufacturing-core/contracts/v1/scheduling-snapshot.normal.json"
    ).read_text(encoding="utf-8")
)
TRACE_HEADERS = {
    "traceparent": "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01"
}


class _Tokens:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    async def access_token(self, *, audience: str, scope: str) -> str:
        self.requests.append((audience, scope))
        return "keycloak-ai-service-token"


def _snapshot() -> dict[str, object]:
    value = copy.deepcopy(SNAPSHOT)
    now = datetime.now(UTC)
    value["generated_at"] = now.isoformat().replace("+00:00", "Z")
    value["freshness"]["valid_until"] = (
        (now + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
    )
    return value


def _context(*, service_identity: str = "cap-ai-intelligence") -> ToolContext:
    return ToolContext(
        world_id="PRIMARY",
        world_kind=WorldKind.PRIMARY,
        task_type="RCA",
        allowed_tool_ids=frozenset({"twin.scheduling_snapshot.read"}),
        actor_context=ActorContext(
            initiated_by="user-123",
            service_identity=service_identity,
            delegated_actor=None,
            correlation_id="corr-123",
            agent_run_id="19e92f64-81ee-4e2e-b68f-91689ed21045",
        ),
    )


def _client(
    tokens: _Tokens, handler: httpx.MockTransport, *, trace_headers=TRACE_HEADERS
) -> TwinSchedulingSnapshotHttpClient:
    return TwinSchedulingSnapshotHttpClient(
        base_url="http://twin:8082",
        audience="configured-twin-runtime-audience",
        credentials=tokens,
        http_client=httpx.AsyncClient(transport=handler),
        trace_headers=lambda: trace_headers,
    )


def test_twin_client_binds_service_scope_trace_world_revision_and_freshness() -> None:
    async def scenario() -> None:
        tokens = _Tokens()
        seen: list[httpx.Request] = []
        snapshot = _snapshot()

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=snapshot)

        client = _client(tokens, httpx.MockTransport(handle))
        result = await client.read_snapshot(
            TwinSnapshotReadRequest("twin-rev-184202"), _context()
        )

        assert result == snapshot
        assert tokens.requests == [
            ("configured-twin-runtime-audience", TWIN_SCHEDULING_SNAPSHOT_SCOPE)
        ]
        assert str(seen[0].url) == (
            "http://twin:8082/internal/v1/scheduling-snapshots/PRIMARY"
        )
        assert seen[0].headers["authorization"] == "Bearer keycloak-ai-service-token"
        assert seen[0].headers["x-correlation-id"] == "corr-123"
        assert seen[0].headers["traceparent"] == TRACE_HEADERS["traceparent"]
        await client._client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "TWIN_SNAPSHOT_DENIED"),
        (403, "TWIN_SNAPSHOT_DENIED"),
        (404, "TWIN_SNAPSHOT_UNAVAILABLE"),
        (503, "TWIN_SNAPSHOT_UNAVAILABLE"),
    ],
)
def test_twin_client_maps_denial_and_unavailability(status: int, expected: str) -> None:
    async def scenario() -> None:
        tokens = _Tokens()
        client = _client(
            tokens,
            httpx.MockTransport(lambda _request: httpx.Response(status)),
        )
        with pytest.raises(TwinSchedulingSnapshotTransportError, match=expected):
            await client.read_snapshot(
                TwinSnapshotReadRequest("twin-rev-184202"), _context()
            )
        await client._client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        (lambda body: body.update(world_id="OTHER"), "WORLD_MISMATCH"),
        (
            lambda body: body.update(snapshot_revision="newer-revision"),
            "REVISION_MISMATCH",
        ),
        (lambda body: body["freshness"].update(status="STALE"), "SNAPSHOT_STALE"),
        (
            lambda body: body["freshness"].update(valid_until="2020-01-01T00:00:00Z"),
            "SNAPSHOT_STALE",
        ),
        (lambda body: body.update(oracle_state={}), "RESPONSE_INVALID"),
    ],
)
def test_twin_client_rejects_contradictory_or_stale_snapshot(
    mutation, expected: str
) -> None:
    async def scenario() -> None:
        body = _snapshot()
        mutation(body)
        client = _client(
            _Tokens(),
            httpx.MockTransport(lambda _request: httpx.Response(200, json=body)),
        )
        with pytest.raises(TwinSchedulingSnapshotTransportError, match=expected):
            await client.read_snapshot(
                TwinSnapshotReadRequest("twin-rev-184202"), _context()
            )
        await client._client.aclose()

    asyncio.run(scenario())


def test_twin_client_fails_before_token_request_without_trusted_identity_or_trace() -> (
    None
):
    async def scenario() -> None:
        tokens = _Tokens()
        client = _client(
            tokens,
            httpx.MockTransport(lambda _request: httpx.Response(200, json=_snapshot())),
        )
        with pytest.raises(
            TwinSchedulingSnapshotTransportError, match="IDENTITY_MISMATCH"
        ):
            await client.read_snapshot(
                TwinSnapshotReadRequest("twin-rev-184202"),
                _context(service_identity="another-service"),
            )
        with pytest.raises(
            TwinSchedulingSnapshotTransportError, match="TRACE_CONTEXT_REQUIRED"
        ):
            await _client(
                tokens,
                httpx.MockTransport(
                    lambda _request: httpx.Response(200, json=_snapshot())
                ),
                trace_headers={},
            ).read_snapshot(TwinSnapshotReadRequest("twin-rev-184202"), _context())
        assert tokens.requests == []
        await client._client.aclose()

    asyncio.run(scenario())
