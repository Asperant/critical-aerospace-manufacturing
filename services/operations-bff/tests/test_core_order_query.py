from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import pytest
from cap_contracts.envelope import SimulationTime
from cap_service_auth import ClientCredentialsProvider
from operations_bff.actor import ActorContext
from operations_bff.backend_context import (
    CORE_ORDER_QUERY_HTTP_CONTEXT,
    BoundCoreOrderQueryV1,
    CoreRequestContextV1,
    RequestTimeContext,
    TrustedBackendContextV1,
)
from operations_bff.core_credentials import (
    CoreCredentialsConfigurationError,
    core_order_query_credentials,
)
from operations_bff.core_order_query import (
    CoreOrderQueryHTTPClient,
    CoreOrderQueryTransportError,
)

ISSUER = "http://keycloak:8080/realms/cap-platform"
TRACE_ID = "0123456789abcdef0123456789abcdef"
TRACEPARENT = f"00-{TRACE_ID}-0123456789abcdef-01"


@dataclass(frozen=True)
class _Query:
    contract_version: str
    order_id: str


class _Tokens:
    def token(self) -> str:
        return "opaque-bff-service-token"


def bound(*, time_context: RequestTimeContext | None = None) -> BoundCoreOrderQueryV1:
    request = _Query(contract_version="core.order-query.v1", order_id="ORDER-1")
    context = TrustedBackendContextV1(
        actor=ActorContext("USER-1", ("auditor",), "ENV-1", "WORLD-1"),
        metadata=CoreRequestContextV1(
            world_id="WORLD-1",
            correlation_id="corr-1",
            causation_id="command-1",
            trace_id=TRACE_ID,
            time_context=time_context or datetime(2026, 12, 21, 10, tzinfo=UTC),
            traceparent=TRACEPARENT,
        ),
    )
    return BoundCoreOrderQueryV1("core.order-query", 1, request, context)


def test_credentials_are_exact_and_use_dedicated_bff_client() -> None:
    environ = {
        "OPERATIONS_BFF_CORE_TOKEN_URL": f"{ISSUER}/protocol/openid-connect/token",
        "OPERATIONS_BFF_CORE_CLIENT_ID": "cap-operations-bff",
        "OPERATIONS_BFF_CORE_SCOPE": "core:order-query:read",
        "OPERATIONS_BFF_CORE_CLIENT_SECRET": "test-secret",
    }
    provider = core_order_query_credentials(environ)
    assert isinstance(provider, ClientCredentialsProvider)


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        (
            "OPERATIONS_BFF_CORE_TOKEN_URL",
            "https://evil.invalid/token",
            "CORE_TOKEN_ENDPOINT_NOT_CANONICAL",
        ),
        (
            "OPERATIONS_BFF_CORE_CLIENT_ID",
            "cap-ai-intelligence",
            "CORE_CLIENT_ID_NOT_AUTHORIZED",
        ),
        (
            "OPERATIONS_BFF_CORE_SCOPE",
            "core:order-query:read core:lot:dispatch",
            "CORE_SCOPE_NOT_EXACT",
        ),
    ],
)
def test_credentials_reject_wrong_endpoint_identity_or_extra_scope(
    field: str, value: str, code: str
) -> None:
    environ = {
        "OPERATIONS_BFF_CORE_TOKEN_URL": f"{ISSUER}/protocol/openid-connect/token",
        "OPERATIONS_BFF_CORE_CLIENT_ID": "cap-operations-bff",
        "OPERATIONS_BFF_CORE_SCOPE": "core:order-query:read",
        "OPERATIONS_BFF_CORE_CLIENT_SECRET": "test-secret",
    }
    environ[field] = value
    with pytest.raises(CoreCredentialsConfigurationError) as raised:
        core_order_query_credentials(environ)
    assert str(raised.value) == code


def test_transport_sends_exact_service_and_versioned_context_without_actor_headers() -> (
    None
):
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            headers={"X-Core-Processed-At": "2026-12-21T10:00:01Z"},
            json={
                "contract_version": "core.order-query.v1",
                "order": {"id": "ORDER-1"},
                "request_context": {
                    "context_version": CORE_ORDER_QUERY_HTTP_CONTEXT,
                    "world_id": "WORLD-1",
                    "correlation_id": "corr-1",
                    "causation_id": "command-1",
                    "trace_id": TRACE_ID,
                    "traceparent": TRACEPARENT,
                    "source_timestamp": "2026-12-21T10:00:00.000000Z",
                    "core_processed_at": "2026-12-21T10:00:01Z",
                },
            },
        )

    client = CoreOrderQueryHTTPClient(
        base_url="http://demo-core:8081",
        token_provider=_Tokens(),
        client=httpx.Client(transport=httpx.MockTransport(handle)),
    )
    result = client.query(bound())

    assert len(seen) == 1
    request = seen[0]
    assert request.url.path == "/internal/v1/worlds/WORLD-1/orders/ORDER-1"
    assert request.headers["authorization"] == "Bearer opaque-bff-service-token"
    assert request.headers["x-cap-context-version"] == CORE_ORDER_QUERY_HTTP_CONTEXT
    assert request.headers["x-correlation-id"] == "corr-1"
    assert request.headers["x-causation-id"] == "command-1"
    assert request.headers["traceparent"] == TRACEPARENT
    assert request.headers["x-source-timestamp"] == "2026-12-21T10:00:00.000000Z"
    assert "x-actor" not in request.headers and "x-user-id" not in request.headers
    assert result.source_timestamp < result.core_processed_at
    assert result.payload["order"]["id"] == "ORDER-1"


@pytest.mark.parametrize(
    ("changed", "value"),
    [
        ("context_version", "unversioned"),
        ("correlation_id", "forged-correlation"),
        ("causation_id", "forged-command"),
        ("trace_id", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
        ("traceparent", "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-0123456789abcdef-01"),
        ("world_id", "OTHER-WORLD"),
        ("source_timestamp", "2026-12-21T10:00:02Z"),
        ("core_processed_at", "2026-12-21T10:00:02Z"),
    ],
)
def test_transport_rejects_core_response_with_mismatched_context(
    changed: str, value: str
) -> None:
    context = {
        "context_version": CORE_ORDER_QUERY_HTTP_CONTEXT,
        "world_id": "WORLD-1",
        "correlation_id": "corr-1",
        "causation_id": "command-1",
        "trace_id": TRACE_ID,
        "traceparent": TRACEPARENT,
        "source_timestamp": "2026-12-21T10:00:00.000000Z",
        "core_processed_at": "2026-12-21T10:00:01Z",
    }
    context[changed] = value
    client = CoreOrderQueryHTTPClient(
        base_url="http://demo-core:8081",
        token_provider=_Tokens(),
        client=httpx.Client(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(
                    200,
                    headers={"X-Core-Processed-At": "2026-12-21T10:00:01Z"},
                    json={"request_context": context},
                )
            )
        ),
    )
    with pytest.raises(
        CoreOrderQueryTransportError, match="CORE_RESPONSE_CONTEXT_INVALID"
    ):
        client.query(bound())


def test_transport_rejects_simulation_time_and_backend_auth_failure() -> None:
    client = CoreOrderQueryHTTPClient(
        base_url="http://demo-core:8081",
        token_provider=_Tokens(),
        client=httpx.Client(
            transport=httpx.MockTransport(lambda _request: httpx.Response(403))
        ),
    )
    with pytest.raises(
        CoreOrderQueryTransportError, match="UTC_SOURCE_TIMESTAMP_REQUIRED"
    ):
        client.query(
            bound(time_context=SimulationTime(seconds=1.0, simulation_run_id="RUN-1"))
        )
    with pytest.raises(
        CoreOrderQueryTransportError, match="CORE_AUTHORIZATION_REJECTED"
    ):
        client.query(bound())
