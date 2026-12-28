import json
from contextlib import suppress
from datetime import UTC, datetime, timedelta

import httpx
from cap_service_auth import ActorContextSigner, ActorContextVerifier
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from operations_bff.ai_application import (
    AIApplicationHTTPClient,
    mount_ai_application_route,
)
from operations_bff.config import COOKIE_NAME, SessionConfig
from operations_bff.delegation import ACTOR_ASSERTION_ISSUER, AI_AUDIENCE
from operations_bff.errors import BffError
from operations_bff.session import (
    AuthenticatedIdentity,
    InMemorySessionStore,
    SessionManager,
)


class _Tokens:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def access_token(self, *, audience: str, scope: str) -> str:
        self.calls.append((audience, scope))
        return "opaque-service-token"


def _signer_pair() -> tuple[ActorContextSigner, ActorContextVerifier]:
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    public = key.public_key().public_bytes(
        Encoding.PEM, PublicFormat.SubjectPublicKeyInfo
    )
    issuer = "http://keycloak:8080/realms/cap-platform"
    return (
        ActorContextSigner(
            issuer=ACTOR_ASSERTION_ISSUER,
            idp_issuer=issuer,
            private_key=private,
            ttl=timedelta(minutes=2),
        ),
        ActorContextVerifier(
            issuer=ACTOR_ASSERTION_ISSUER,
            idp_issuer=issuer,
            audience=AI_AUDIENCE,
            public_key=public,
            max_ttl=timedelta(minutes=2),
        ),
    )


def test_authenticated_session_propagates_service_and_bound_actor_context() -> None:
    with suppress(Exception):
        trace.set_tracer_provider(TracerProvider())
    now = datetime.now(UTC)
    sessions = SessionManager(InMemorySessionStore(), SessionConfig())
    identity = AuthenticatedIdentity(
        "operator-1", "Operator", ("ops-controller",), "env-1"
    )
    record = sessions.create(identity, now)
    tokens = _Tokens()
    signer, verifier = _signer_pair()
    received: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(
            200,
            json={
                "schema_version": "ai.application-run.v1",
                "agent_run_id": "00000000-0000-4000-8000-000000000001",
                "state": "COMPLETED",
            },
        )

    outbound = httpx.Client(transport=httpx.MockTransport(handle))
    app = FastAPI()
    app.state.sessions = sessions
    app.state.clock = lambda: now

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        request.state.correlation_id = "bff-correlation-1"
        return await call_next(request)

    @app.exception_handler(BffError)
    def bff_error(_request: Request, error: BffError):
        return JSONResponse(
            error.envelope("bff-correlation-1"), status_code=error.status
        )

    mount_ai_application_route(
        app,
        sessions=sessions,
        client=AIApplicationHTTPClient(
            base_url="http://ai-intelligence:8090",
            service_credentials=tokens,
            read_service_credentials=tokens,
            actor_signer=signer,
            world_id="world-primary",
            http_client=outbound,
        ),
        clock=lambda: now,
    )
    browser = TestClient(app)
    browser.cookies.set(COOKIE_NAME, record.session_id)
    result = browser.post(
        "/v1/ai/agent-runs",
        json={
            "run_id": "run-17",
            "branch_id": "branch-main",
            "idempotency_key": "signal-triage-000001",
            "task_type": "SIGNAL_TRIAGE",
            "input_context": {"case_id": "CASE-17", "observations": []},
        },
        headers={"X-CSRF-Token": record.csrf_token},
    )

    assert result.status_code == 200
    assert tokens.calls == [(AI_AUDIENCE, "ai:agent-run:create")]
    assert len(received) == 1
    request = received[0]
    assert request.url.path == "/v1/agent-runs"
    assert request.headers["authorization"] == "Bearer opaque-service-token"
    assert request.headers["x-correlation-id"] == "bff-correlation-1"
    assert request.headers["traceparent"].startswith("00-")
    body = json.loads(request.content)
    assert body["world_id"] == "world-primary"
    assert body["run_id"] == "run-17"
    assert body["branch_id"] == "branch-main"
    assert body["correlation_id"] == "bff-correlation-1"
    actor = verifier.verify(
        request.headers["x-cap-actor-context"],
        world_id=body["world_id"],
        run_id=body["run_id"],
        branch_id=body["branch_id"],
        correlation_id=body["correlation_id"],
        now=now,
    )
    assert actor.subject == "operator-1"
    assert actor.roles == frozenset({"ops-controller"})
    assert actor.audience == AI_AUDIENCE
    assert "access_token" not in request.headers
    assert "x-actor-id" not in request.headers


def test_persisted_agent_run_read_uses_separate_scope_and_exact_session_binding() -> (
    None
):
    with suppress(Exception):
        trace.set_tracer_provider(TracerProvider())
    now = datetime.now(UTC)
    sessions = SessionManager(InMemorySessionStore(), SessionConfig())
    record = sessions.create(
        AuthenticatedIdentity("operator-1", "Operator", ("ops-controller",), "env-1"),
        now,
    )
    tokens = _Tokens()
    signer, verifier = _signer_pair()
    received: list[httpx.Request] = []
    expected_run = {
        "schema_version": "ai.application-run.v1",
        "agent_run_id": "00000000-0000-4000-8000-000000000001",
        "state": "COMPLETED",
        "state_history": ["CREATED", "COMPLETED"],
        "policy_version": "rca-v1",
        "toolset_version": "ai.tool-interface.v1",
        "request_digest": "a" * 64,
        "output": {
            "contract_version": "ai.root-cause-assessment.v1",
            "status": "INSUFFICIENT_EVIDENCE",
            "evidence_gaps": [{"source_type": "TWIN_PROJECTION", "status": "FAILED"}],
        },
        "failure_code": None,
        "idempotent_replay": False,
    }

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200, json=expected_run)

    outbound = httpx.Client(transport=httpx.MockTransport(handle))
    app = FastAPI()
    app.state.sessions = sessions

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        request.state.correlation_id = "read-correlation-1"
        return await call_next(request)

    @app.exception_handler(BffError)
    def bff_error(_request: Request, error: BffError):
        return JSONResponse(
            error.envelope("read-correlation-1"), status_code=error.status
        )

    mount_ai_application_route(
        app,
        sessions=sessions,
        client=AIApplicationHTTPClient(
            base_url="http://ai-intelligence:8090",
            service_credentials=tokens,
            read_service_credentials=tokens,
            actor_signer=signer,
            world_id="world-primary",
            http_client=outbound,
        ),
        clock=lambda: now,
    )
    browser = TestClient(app)
    browser.cookies.set(COOKIE_NAME, record.session_id)
    result = browser.get(
        "/v1/ai/agent-runs/00000000-0000-4000-8000-000000000001",
        params={"run_id": "run-17", "branch_id": "branch-main"},
    )

    assert result.status_code == 200
    assert result.json() == expected_run
    assert result.headers["cache-control"] == "no-store"
    assert tokens.calls == [(AI_AUDIENCE, "ai:agent-run:read")]
    assert len(received) == 1
    request = received[0]
    assert request.method == "GET"
    assert request.url.path == "/v1/agent-runs/00000000-0000-4000-8000-000000000001"
    assert (
        str(request.url.params)
        == "world_id=world-primary&run_id=run-17&branch_id=branch-main"
    )
    actor = verifier.verify(
        request.headers["x-cap-actor-context"],
        world_id="world-primary",
        run_id="run-17",
        branch_id="branch-main",
        correlation_id="read-correlation-1",
        now=now,
    )
    assert actor.subject == "operator-1"
    assert actor.audience == AI_AUDIENCE
    assert "access_token" not in request.headers
    assert "x-actor-id" not in request.headers


def test_ai_route_rejects_anonymous_and_browser_supplied_authority() -> None:
    now = datetime.now(UTC)
    sessions = SessionManager(InMemorySessionStore(), SessionConfig())
    signer, _ = _signer_pair()
    received: list[httpx.Request] = []
    outbound = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (
                received.append(request),
                httpx.Response(200, json={"schema_version": "ai.application-run.v1"}),
            )[1]
        )
    )
    app = FastAPI()
    app.state.sessions = sessions
    app.state.clock = lambda: now

    @app.exception_handler(BffError)
    def bff_error(_request: Request, error: BffError):
        return JSONResponse(error.envelope("corr-test"), status_code=error.status)

    mount_ai_application_route(
        app,
        sessions=sessions,
        client=AIApplicationHTTPClient(
            base_url="http://ai-intelligence:8090",
            service_credentials=_Tokens(),
            read_service_credentials=_Tokens(),
            actor_signer=signer,
            world_id="world-primary",
            http_client=outbound,
        ),
        clock=lambda: now,
    )
    browser = TestClient(app)
    payload = {
        "run_id": "run-17",
        "branch_id": "branch-main",
        "idempotency_key": "signal-triage-000001",
        "task_type": "SIGNAL_TRIAGE",
        "input_context": {"case_id": "CASE-17", "observations": []},
    }
    assert browser.post("/v1/ai/agent-runs", json=payload).status_code == 401
    assert (
        browser.get(
            "/v1/ai/agent-runs/00000000-0000-4000-8000-000000000001",
            params={"run_id": "run-17", "branch_id": "branch-main"},
        ).status_code
        == 401
    )

    record = sessions.create(
        AuthenticatedIdentity("operator-1", "Operator", ("ops-controller",), "env-1"),
        now,
    )
    browser.cookies.set(COOKIE_NAME, record.session_id)
    forged = browser.post(
        "/v1/ai/agent-runs",
        json={**payload, "actor_id": "admin"},
        headers={"X-CSRF-Token": record.csrf_token},
    )
    wrong_task = browser.post(
        "/v1/ai/agent-runs",
        json={**payload, "task_type": "MUTATE_CORE"},
        headers={"X-CSRF-Token": record.csrf_token},
    )
    forged_header = browser.post(
        "/v1/ai/agent-runs",
        json=payload,
        headers={"X-CSRF-Token": record.csrf_token, "X-Actor-ID": "admin"},
    )
    caller_world = browser.post(
        "/v1/ai/agent-runs",
        json={**payload, "world_id": "world-other"},
        headers={"X-CSRF-Token": record.csrf_token},
    )
    assert forged.status_code == 400
    assert wrong_task.status_code == 400
    assert forged_header.status_code == 400
    assert caller_world.status_code == 400
    assert received == []


def test_bff_proxies_rca_v2_invocation_with_server_bound_actor_context() -> None:
    received: list[httpx.Request] = []
    signer, verifier = _signer_pair()
    now = datetime.now(UTC)

    def ai_service(request: httpx.Request) -> httpx.Response:
        received.append(request)
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "schema_version": "ai.application-run.v1",
                "agent_run_id": body["agent_run_id"],
                "state": "COMPLETED",
                "state_history": ["CREATED", "AUTHORIZED", "COMPLETED"],
                "policy_version": "evidence-grounded-rca-v2",
                "toolset_version": "ai.tool-interface.v1",
                "request_digest": "b" * 64,
                "output": {
                    "contract_version": "ai.root-cause-assessment.v2",
                    "status": "ASSESSMENT_READY",
                    "incident_id": body["input_context"]["incident_id"],
                    "world_id": body["world_id"],
                },
            },
        )

    app = FastAPI()
    sessions = SessionManager(InMemorySessionStore(), SessionConfig())
    record = sessions.create(
        AuthenticatedIdentity("operator-rca-1", "Operator", ("operator",), "demo"),
        now,
    )
    app.state.sessions = sessions
    app.state.clock = lambda: now

    @app.middleware("http")
    async def bind_correlation(request: Request, call_next):
        request.state.correlation_id = "corr-rca-v2"
        return await call_next(request)

    tokens = _Tokens()
    mount_ai_application_route(
        app,
        sessions=sessions,
        client=AIApplicationHTTPClient(
            base_url="https://ai.internal",
            service_credentials=tokens,
            read_service_credentials=tokens,
            actor_signer=signer,
            world_id="DEMO-WORLD",
            http_client=httpx.Client(transport=httpx.MockTransport(ai_service)),
        ),
        clock=lambda: now,
    )

    browser = TestClient(app)
    browser.cookies.set(COOKIE_NAME, record.session_id)
    tracer = trace.get_tracer("test")
    with tracer.start_as_current_span("test-rca-v2"):
        response = browser.post(
            "/v1/ai/agent-runs",
            json={
                "run_id": "sim-run-1",
                "branch_id": "PRIMARY",
                "idempotency_key": "rca-v2-idem-00000001",
                "task_type": "ROOT_CAUSE_ASSESSMENT",
                "input_context": {
                    "incident_id": "INC-1",
                    "base_revision": "base-1",
                    "retrieval_query": "chatter stability",
                },
            },
            headers={"X-CSRF-Token": record.csrf_token},
        )

    assert response.status_code == 200
    assert (
        response.json()["output"]["contract_version"] == "ai.root-cause-assessment.v2"
    )
    assert len(received) == 1
    req = received[0]
    assert req.url.path == "/v2/agent-runs"
    forwarded = json.loads(req.content)
    assert forwarded["schema_version"] == "ai.rca-invocation.v2"
    assert forwarded["world_id"] == "DEMO-WORLD"
    verified = verifier.verify(
        req.headers["X-Cap-Actor-Context"],
        world_id="DEMO-WORLD",
        run_id="sim-run-1",
        branch_id="PRIMARY",
        correlation_id="corr-rca-v2",
        now=now,
    )
    assert verified.subject == "operator-rca-1"
