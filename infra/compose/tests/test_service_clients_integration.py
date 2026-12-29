"""REAL Keycloak: Twin -> Core service principal (WP-SEC-002, TEST-SEC-002-006).

Run after ``infra/compose/stack.sh up`` (which reconciles service_clients.json)
with its ``env`` output exported. Tokens are requested as a container on the
platform network does (``Host: keycloak:8080``), so the issuer is the one Core
verifies; every token is checked by the production verifier against the
realm's real JWKS.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(
    0, str(Path(__file__).resolve().parents[3] / "packages/service-auth/src")
)
sys.path.insert(
    0, str(Path(__file__).resolve().parents[3] / "services/operations-bff/src")
)
from cap_service_auth import (  # noqa: E402
    ClientCredentialsProvider,
    CredentialError,
    JwksKeySource,
    ServiceAuthError,
    ServiceTokenVerifier,
)

pytestmark = pytest.mark.integration
SCOPE = "core:facility-state:read"
BFF_ORDER_QUERY_SCOPE = "core:order-query:read"
DISPATCH_SCOPE = "core:lot:dispatch"
SCHEDULE_ACTIVATION_SCOPE = "core:schedule:activate"
SIMULATOR_IDENTITY_SCOPE = "core:simulator-identity:read"
SIMULATOR_HISTORY_FACTS_SCOPE = "core:simulator-history-lifecycle:read"
VISION_OBSERVATION_SCOPE = "vision:inspection-observation:read"
AI_CORE_QUERY_SCOPE = "core:order-query:read"
AI_TWIN_SNAPSHOT_SCOPE = "twin:scheduling-snapshot:read"
CORE_SCHEDULE_FACTS_SCOPE_AUDIENCES = {
    "scheduler:dispatch-facts:read": "manufacturing-scheduler",
    "validator:schedule-evidence:read": "schedule-validator",
    "hitl:approval:read": "hitl-approval-service",
}
POLICY_READER_SCOPE_AUDIENCES = {
    "core:dispatch-policy-facts:read": "manufacturing-core",
    "scheduler:dispatch-facts:read": "manufacturing-scheduler",
    "validator:schedule-evidence:read": "schedule-validator",
    "simulator:physical-state:read": "manufacturing-simulator",
}
NETWORK_ISSUER = "http://keycloak:8080/realms/cap-platform"


@dataclass(frozen=True)
class _BffOrderQuery:
    contract_version: str
    order_id: str


@dataclass(frozen=True)
class _RealServiceToken:
    value: str

    def token(self) -> str:
        return self.value


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.fail(
            f"{name} is not set: run infra/compose/stack.sh up and export its env"
        )
    return value


def realm_url() -> str:
    return f"{required('CAP_KEYCLOAK_URL')}/realms/{required('CAP_KEYCLOAK_REALM')}"


def token(
    client_id: str, secret: str, scope: str | None, host: str | None = "keycloak:8080"
) -> tuple[int, dict[str, Any]]:
    form = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": secret,
    }
    if scope:
        form["scope"] = scope
    request = urllib.request.Request(
        f"{realm_url()}/protocol/openid-connect/token",
        data=urllib.parse.urlencode(form).encode(),
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            **({"Host": host} if host else {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read())
        except json.JSONDecodeError:
            body = {}
        return error.code, body if isinstance(body, dict) else {}


def verifier(
    issuer: str = NETWORK_ISSUER,
    *,
    audience: str = "manufacturing-core",
    allowed_clients: frozenset[str] = frozenset(
        {
            "cap-twin",
            "cap-automation-dispatch",
            "cap-automation-schedule-activation",
            "cap-simulator-history",
            "cap-operations-bff",
        }
    ),
) -> ServiceTokenVerifier:
    return ServiceTokenVerifier(
        issuer=issuer,
        audience=audience,
        allowed_clients=allowed_clients,
        keys=JwksKeySource(f"{realm_url()}/protocol/openid-connect/certs"),
    )


def twin() -> tuple[str, str]:
    return required("CAP_KEYCLOAK_TWIN_CLIENT_ID"), required(
        "CAP_KEYCLOAK_TWIN_CLIENT_SECRET"
    )


def automation_dispatch() -> tuple[str, str]:
    return required("CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_ID"), required(
        "CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET"
    )


def schedule_activation() -> tuple[str, str]:
    return required("CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_ID"), required(
        "CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET"
    )


def simulator_history() -> tuple[str, str]:
    return required("CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_ID"), required(
        "CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET"
    )


def simulator_history_core_lifecycle_reader() -> tuple[str, str]:
    return "cap-simulator-history-core-lifecycle-reader", required(
        "CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET"
    )


def automation_policy_reader() -> tuple[str, str]:
    return required("CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_ID"), required(
        "CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET"
    )


def ai_core_reader() -> tuple[str, str]:
    return required("CAP_KEYCLOAK_AI_CORE_READER_CLIENT_ID"), required(
        "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET"
    )


def core_schedule_activation_facts_reader() -> tuple[str, str]:
    return required(
        "CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_ID"
    ), required("CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET")


def simulator_history_vision_reader() -> tuple[str, str]:
    return required("CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_ID"), required(
        "CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET"
    )


def operations_bff() -> tuple[str, str]:
    return required("CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_ID"), required(
        "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET"
    )


def test_twin_token_carries_the_capability_for_core() -> None:
    status, body = token(*twin(), SCOPE)
    assert status == 200
    principal = verifier().verify(body["access_token"])
    assert principal.client_id == "cap-twin"
    principal.require_scope(SCOPE)


def test_dispatch_token_carries_only_the_exact_dispatch_capability() -> None:
    status, body = token(*automation_dispatch(), DISPATCH_SCOPE)
    assert status == 200
    principal = verifier().verify(body["access_token"])
    assert principal.client_id == "cap-automation-dispatch"
    assert principal.scopes == frozenset({DISPATCH_SCOPE})
    principal.require_scope(DISPATCH_SCOPE)


def test_schedule_activation_token_carries_only_its_exact_capability() -> None:
    status, body = token(*schedule_activation(), SCHEDULE_ACTIVATION_SCOPE)
    assert status == 200
    principal = verifier().verify(body["access_token"])
    assert principal.client_id == "cap-automation-schedule-activation"
    assert principal.scopes == frozenset({SCHEDULE_ACTIVATION_SCOPE})


def test_simulator_history_token_carries_only_its_read_capability() -> None:
    status, body = token(*simulator_history(), SIMULATOR_IDENTITY_SCOPE)
    assert status == 200
    principal = verifier().verify(body["access_token"])
    assert principal.client_id == "cap-simulator-history"
    assert principal.scopes == frozenset({SIMULATOR_IDENTITY_SCOPE})


def test_chg126_core_history_reader_gets_only_its_exact_read_capability() -> None:
    status, body = token(
        *simulator_history_core_lifecycle_reader(), SIMULATOR_HISTORY_FACTS_SCOPE
    )
    assert status == 200
    principal = verifier(
        allowed_clients=frozenset({"cap-simulator-history-core-lifecycle-reader"})
    ).verify(body["access_token"])
    assert principal.client_id == "cap-simulator-history-core-lifecycle-reader"
    assert principal.scopes == frozenset({SIMULATOR_HISTORY_FACTS_SCOPE})
    principal.require_scope(SIMULATOR_HISTORY_FACTS_SCOPE)

    status, denied_scope = token(
        *simulator_history_core_lifecycle_reader(), "core:lot:dispatch"
    )
    assert status == 400
    assert denied_scope.get("error") == "invalid_scope"


def test_chg126_core_history_route_requires_the_exact_service_grant() -> None:
    """Exercise Core's auth boundary without inventing a valid production query."""
    route = (
        required("CAP_CORE_URL").rstrip("/")
        + "/internal/v1/simulator-history/lifecycle-dispatch-facts"
    )
    status, body = token(
        *simulator_history_core_lifecycle_reader(), SIMULATOR_HISTORY_FACTS_SCOPE
    )
    assert status == 200
    authorized = verifier(
        allowed_clients=frozenset({"cap-simulator-history-core-lifecycle-reader"})
    ).verify(body["access_token"])
    assert authorized.scopes == frozenset({SIMULATOR_HISTORY_FACTS_SCOPE})
    accepted = httpx.post(
        route,
        json={},
        headers={"Authorization": f"Bearer {body['access_token']}"},
        timeout=15,
    )
    assert (
        accepted.status_code == 422
    )  # Auth passed; contract validation rejected the empty query.

    anonymous = httpx.post(route, json={}, timeout=15)
    assert anonymous.status_code == 401

    status, wrong = token(
        *automation_policy_reader(), "core:dispatch-policy-facts:read"
    )
    assert status == 200
    wrong_principal = verifier(
        allowed_clients=frozenset({"cap-automation-policy-reader"})
    ).verify(wrong["access_token"])
    assert wrong_principal.scopes == frozenset({"core:dispatch-policy-facts:read"})
    denied = httpx.post(
        route,
        json={},
        headers={"Authorization": f"Bearer {wrong['access_token']}"},
        timeout=15,
    )
    assert denied.status_code == 403


@pytest.mark.parametrize(("scope", "audience"), POLICY_READER_SCOPE_AUDIENCES.items())
def test_policy_reader_uses_one_resource_scoped_read_capability(
    scope: str, audience: str
) -> None:
    status, body = token(*automation_policy_reader(), scope)
    assert status == 200
    principal = verifier(
        audience=audience,
        allowed_clients=frozenset({"cap-automation-policy-reader"}),
    ).verify(body["access_token"])
    assert principal.client_id == "cap-automation-policy-reader"
    assert principal.scopes == frozenset({scope})


def test_operations_bff_token_carries_only_its_order_query_capability() -> None:
    status, body = token(*operations_bff(), BFF_ORDER_QUERY_SCOPE)
    assert status == 200
    principal = verifier(allowed_clients=frozenset({"cap-operations-bff"})).verify(
        body["access_token"]
    )
    assert principal.client_id == "cap-operations-bff"
    assert principal.scopes == frozenset({BFF_ORDER_QUERY_SCOPE})


def test_ai_core_reader_token_has_only_the_dedicated_core_read_capability() -> None:
    status, body = token(*ai_core_reader(), AI_CORE_QUERY_SCOPE)
    assert status == 200
    principal = verifier(allowed_clients=frozenset({"cap-ai-core-reader"})).verify(
        body["access_token"]
    )
    assert principal.client_id == "cap-ai-core-reader"
    assert principal.scopes == frozenset({AI_CORE_QUERY_SCOPE})


def test_ai_intelligence_keeps_only_its_separate_twin_read_capability() -> None:
    status, body = token(
        required("CAP_KEYCLOAK_AI_CLIENT_ID"),
        required("CAP_KEYCLOAK_AI_CLIENT_SECRET"),
        AI_TWIN_SNAPSHOT_SCOPE,
    )
    assert status == 200
    principal = verifier(
        audience="digital-twin-service",
        allowed_clients=frozenset({"cap-ai-intelligence"}),
    ).verify(body["access_token"])
    assert principal.client_id == "cap-ai-intelligence"
    assert principal.scopes == frozenset({AI_TWIN_SNAPSHOT_SCOPE})


@pytest.mark.parametrize(
    ("scope", "audience"), CORE_SCHEDULE_FACTS_SCOPE_AUDIENCES.items()
)
def test_core_schedule_reader_gets_one_exact_read_capability(
    scope: str, audience: str
) -> None:
    status, body = token(*core_schedule_activation_facts_reader(), scope)
    assert status == 200
    principal = verifier(
        audience=audience,
        allowed_clients=frozenset({"cap-core-schedule-activation-facts-reader"}),
    ).verify(body["access_token"])
    assert principal.client_id == "cap-core-schedule-activation-facts-reader"
    assert principal.scopes == frozenset({scope})


def test_vision_history_reader_gets_only_the_exact_vision_read_capability() -> None:
    status, body = token(*simulator_history_vision_reader(), VISION_OBSERVATION_SCOPE)
    assert status == 200
    principal = verifier(
        audience="vision-service",
        allowed_clients=frozenset({"cap-simulator-history-vision-reader"}),
    ).verify(body["access_token"])
    assert principal.client_id == "cap-simulator-history-vision-reader"
    assert principal.scopes == frozenset({VISION_OBSERVATION_SCOPE})


def test_operations_bff_transport_queries_live_core_with_bound_context() -> None:
    """Exercise the production BFF HTTP adapter against real Keycloak and Core."""
    from operations_bff.actor import ActorContext
    from operations_bff.backend_context import (
        CORE_ORDER_QUERY_HTTP_CONTEXT,
        BoundCoreOrderQueryV1,
        CoreRequestContextV1,
        TrustedBackendContextV1,
    )
    from operations_bff.core_order_query import CoreOrderQueryHTTPClient

    status, body = token(*operations_bff(), BFF_ORDER_QUERY_SCOPE)
    assert status == 200
    principal = verifier(allowed_clients=frozenset({"cap-operations-bff"})).verify(
        body["access_token"]
    )
    principal.require_scope(BFF_ORDER_QUERY_SCOPE)
    assert principal.client_id == "cap-operations-bff"

    trace_id = "0123456789abcdef0123456789abcdef"
    traceparent = f"00-{trace_id}-0123456789abcdef-01"
    source_at = datetime.now(UTC).replace(microsecond=0)
    bound = BoundCoreOrderQueryV1(
        operation_id="core.order-query",
        operation_version=1,
        request=_BffOrderQuery("core.order-query.v1", "DEMO-ORDER-001"),
        context=TrustedBackendContextV1(
            actor=ActorContext("integration-user", ("auditor",), "DEMO", "DEMO-WORLD"),
            metadata=CoreRequestContextV1(
                world_id="DEMO-WORLD",
                correlation_id="bff-core-integration-correlation",
                causation_id=None,
                trace_id=trace_id,
                time_context=source_at,
                traceparent=traceparent,
            ),
        ),
    )
    client = CoreOrderQueryHTTPClient(
        base_url=required("CAP_CORE_URL"),
        token_provider=_RealServiceToken(body["access_token"]),
        client=httpx.Client(),
    )
    result = client.query(bound)

    assert result.payload["order"]["id"] == "DEMO-ORDER-001"
    context = result.payload["request_context"]
    assert context["context_version"] == CORE_ORDER_QUERY_HTTP_CONTEXT
    assert context["world_id"] == bound.context.metadata.world_id
    assert context["correlation_id"] == bound.context.metadata.correlation_id
    assert context["causation_id"] is None
    assert context["trace_id"] == trace_id
    assert context["traceparent"] == traceparent
    assert (
        datetime.fromisoformat(context["source_timestamp"].replace("Z", "+00:00"))
        == source_at
    )
    assert result.core_processed_at >= result.source_timestamp

    wrong_world = BoundCoreOrderQueryV1(
        operation_id=bound.operation_id,
        operation_version=bound.operation_version,
        request=bound.request,
        context=TrustedBackendContextV1(
            actor=ActorContext("integration-user", ("auditor",), "DEMO", "OTHER-WORLD"),
            metadata=CoreRequestContextV1(
                world_id="OTHER-WORLD",
                correlation_id=bound.context.metadata.correlation_id,
                causation_id=bound.context.metadata.causation_id,
                trace_id=trace_id,
                time_context=source_at,
                traceparent=traceparent,
            ),
        ),
    )
    from operations_bff.core_order_query import CoreOrderQueryTransportError

    with pytest.raises(CoreOrderQueryTransportError, match="CORE_WORLD_REJECTED"):
        client.query(wrong_world)


def test_authenticated_operations_bff_route_queries_live_core() -> None:
    """Join real service auth/Core HTTP with the session-gated BFF route."""
    from contextlib import suppress

    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from operations_bff.config import COOKIE_NAME, SessionConfig
    from operations_bff.core_order_query import CoreOrderQueryHTTPClient
    from operations_bff.core_query_route import mount_core_order_query_route
    from operations_bff.errors import BffError
    from operations_bff.session import (
        AuthenticatedIdentity,
        InMemorySessionStore,
        SessionManager,
    )

    status, body = token(*operations_bff(), BFF_ORDER_QUERY_SCOPE)
    assert status == 200
    principal = verifier(allowed_clients=frozenset({"cap-operations-bff"})).verify(
        body["access_token"]
    )
    assert principal.client_id == "cap-operations-bff"
    assert principal.scopes == frozenset({BFF_ORDER_QUERY_SCOPE})

    with suppress(Exception):
        trace.set_tracer_provider(TracerProvider())
    now = datetime.now(UTC).replace(microsecond=0)
    sessions = SessionManager(InMemorySessionStore(), SessionConfig())
    app = FastAPI()

    @app.middleware("http")
    async def set_correlation(request: Request, call_next):
        request.state.correlation_id = "bff-live-correlation-001"
        return await call_next(request)

    @app.exception_handler(BffError)
    def render_bff_error(_request: Request, error: BffError) -> JSONResponse:
        return JSONResponse(
            error.envelope("bff-live-correlation-001"), status_code=error.status
        )

    mount_core_order_query_route(
        app,
        sessions=sessions,
        client=CoreOrderQueryHTTPClient(
            base_url=required("CAP_CORE_URL"),
            token_provider=_RealServiceToken(body["access_token"]),
            client=httpx.Client(),
        ),
        core_world_id="DEMO-WORLD",
        clock=lambda: now,
    )

    authorized = TestClient(app)
    session = sessions.create(
        AuthenticatedIdentity(
            "integration-user", "Integration Operator", ("auditor",), "DEMO"
        ),
        now,
    )
    authorized.cookies.set(COOKIE_NAME, session.session_id)
    response = authorized.get("/v1/core/worlds/DEMO-WORLD/orders/DEMO-ORDER-001")
    assert response.status_code == 200
    payload = response.json()
    assert payload["data"]["order"]["id"] == "DEMO-ORDER-001"
    context = payload["context"]
    assert context["world_id"] == "DEMO-WORLD"
    assert context["correlation_id"] == "bff-live-correlation-001"
    assert context["causation_id"] is None
    assert context["trace_id"] != context["correlation_id"]
    assert context["traceparent"].split("-")[1] == context["trace_id"]
    source_at = datetime.fromisoformat(
        context["source_timestamp"].replace("Z", "+00:00")
    )
    processed_at = datetime.fromisoformat(
        context["core_processed_at"].replace("Z", "+00:00")
    )
    assert source_at.utcoffset() == UTC.utcoffset(source_at)
    assert processed_at >= source_at

    anonymous = TestClient(app)
    assert (
        anonymous.get("/v1/core/worlds/DEMO-WORLD/orders/DEMO-ORDER-001").status_code
        == 401
    )

    unauthorized_session = sessions.create(
        AuthenticatedIdentity(
            "integration-outsider", "Outsider", ("platform-admin",), "DEMO"
        ),
        now,
    )
    unauthorized = TestClient(app)
    unauthorized.cookies.set(COOKIE_NAME, unauthorized_session.session_id)
    assert (
        unauthorized.get("/v1/core/worlds/DEMO-WORLD/orders/DEMO-ORDER-001").status_code
        == 403
    )

    forged = authorized.get(
        "/v1/core/worlds/DEMO-WORLD/orders/DEMO-ORDER-001",
        headers={"X-Actor-ID": "integration-admin"},
    )
    assert forged.status_code == 400
    wrong_world = authorized.get("/v1/core/worlds/OTHER-WORLD/orders/DEMO-ORDER-001")
    assert wrong_world.status_code == 400


def test_operations_bff_cannot_obtain_other_capabilities() -> None:
    for scope in (DISPATCH_SCOPE, SCHEDULE_ACTIVATION_SCOPE, SIMULATOR_IDENTITY_SCOPE):
        status, body = token(*operations_bff(), scope)
        assert status == 400 and "access_token" not in body


def test_policy_reader_cannot_obtain_dispatch_or_schedule_mutation_scopes() -> None:
    for scope in (DISPATCH_SCOPE, SCHEDULE_ACTIVATION_SCOPE):
        status, body = token(*automation_policy_reader(), scope)
        assert status == 400 and "access_token" not in body


def test_twin_cannot_obtain_or_use_the_dispatch_capability() -> None:
    status, body = token(*twin(), DISPATCH_SCOPE)
    assert status == 400 and "access_token" not in body


@pytest.mark.parametrize(
    ("client", "scope"),
    [
        (schedule_activation, SIMULATOR_IDENTITY_SCOPE),
        (simulator_history, SCHEDULE_ACTIVATION_SCOPE),
        (simulator_history_vision_reader, SIMULATOR_IDENTITY_SCOPE),
        (simulator_history, VISION_OBSERVATION_SCOPE),
    ],
)
def test_authorized_clients_cannot_request_the_other_principals_capability(
    client: Callable[[], tuple[str, str]], scope: str
) -> None:
    status, body = token(*client(), scope)
    assert status == 400 and "access_token" not in body


def test_dispatch_token_without_its_scope_is_not_for_core() -> None:
    status, body = token(*automation_dispatch(), None)
    assert status == 200
    with pytest.raises(ServiceAuthError) as caught:
        verifier().verify(body["access_token"])
    assert caught.value.code == "AUDIENCE_MISMATCH"


def test_twin_token_without_the_scope_is_not_for_core() -> None:
    status, body = token(*twin(), None)
    assert status == 200
    with pytest.raises(ServiceAuthError) as caught:
        verifier().verify(body["access_token"])
    assert caught.value.code == "AUDIENCE_MISMATCH"


def test_other_clients_cannot_obtain_or_use_the_capability() -> None:
    status, body = token(
        required("CAP_KEYCLOAK_SMOKE_CLIENT_ID"),
        required("CAP_KEYCLOAK_SMOKE_CLIENT_SECRET"),
        SCOPE,
    )
    if status == 200:  # Keycloak ignores an unassigned optional scope
        assert SCOPE not in body.get("scope", "").split()
        with pytest.raises(ServiceAuthError):
            verifier().verify(body["access_token"])
    else:
        assert status == 400 and "access_token" not in body


def test_wrong_secret_gets_no_token() -> None:
    status, body = token(twin()[0], "not-the-secret", SCOPE)
    assert status == 401 and "access_token" not in body


def test_issuer_is_exact() -> None:
    status, body = token(*twin(), SCOPE, host=None)
    assert status == 200
    with pytest.raises(ServiceAuthError) as caught:
        verifier().verify(body["access_token"])
    assert caught.value.code == "ISSUER_MISMATCH"


def test_provider_obtains_a_granted_token_from_the_real_endpoint() -> None:
    client_id, secret = twin()
    provider = ClientCredentialsProvider(
        token_url=f"{realm_url()}/protocol/openid-connect/token",
        client_id=client_id,
        scopes=frozenset({SCOPE}),
        secret_env="SECRET",
        environ={"SECRET": secret},
    )
    host_issuer = realm_url()
    verifier(host_issuer).verify(provider.token()).require_scope(SCOPE)
    refused = ClientCredentialsProvider(
        token_url=f"{realm_url()}/protocol/openid-connect/token",
        client_id=client_id,
        scopes=frozenset({"core:commands:write"}),
        secret_env="SECRET",
        environ={"SECRET": secret},
    )
    with pytest.raises(CredentialError):
        refused.token()
