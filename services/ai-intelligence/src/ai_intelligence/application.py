"""Authenticated, durable HTTP application for the bounded AI boundary.

The v1 endpoint remains the deterministic ``SIGNAL_TRIAGE`` baseline. The v2
RCA endpoint is registered only when a trusted server-side handler is supplied;
it binds the signed BFF actor, strict invocation, rights-filtered retrieval
caller, output assessment, and durable idempotent run store.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, cast
from uuid import UUID

import httpx
from cap_agent_run_store import (
    AgentRunRecord,
    AgentRunStoreError,
    PostgresAgentRunStore,
)
from cap_service_auth import (
    ActorContextVerifier,
    JwksKeySource,
    ServiceAuthError,
    ServiceTokenVerifier,
    bearer_token,
)
from cap_service_auth.actor_context import VerifiedActorContext
from fastapi import FastAPI, Header, Response
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator, FormatChecker

from .baseline import TriageObservation, TriageRequest, TriageSignal
from .orchestrator import (
    AgentBudgetProfile,
    AgentRunRequest,
    AgentRunResult,
    AgentState,
    AgentTaskPolicy,
    DeterministicOrchestrator,
    ProviderRequest,
    ProviderTurn,
    ReferenceConstraint,
    TerminalOutcome,
)
from .root_cause_assessment import (
    AssessmentError,
    validate_persisted_assessment_binding,
)
from .runtime_composition import (
    AuthenticatedAiToolRuntime,
    compose_ai_tool_runtime_from_environment,
)
from .tool_authorization import RequestScopedRunGrantBroker
from .tool_registry import ActorContext, ToolContext, WorldKind

CLIENT_ID = "cap-operations-bff"
SERVICE_IDENTITY = "cap-ai-intelligence"
SERVICE_AUDIENCE = "ai-intelligence-service"
SERVICE_SCOPE = "ai:agent-run:create"
SERVICE_READ_SCOPE = "ai:agent-run:read"
ACTOR_AUDIENCE = "ai-intelligence-service"
POLICY_VERSION = "signal-triage-v1"
TOOLSET_VERSION = "ai.tool-interface.v1"
TRACEPARENT = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")
_request_traceparent: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ai_request_traceparent", default=None
)
_ERRORS = {
    "AUTHENTICATION_REQUIRED": 401,
    "AUTHORIZATION_DENIED": 403,
    "INVALID_REQUEST": 422,
    "IDEMPOTENCY_CONFLICT": 409,
    "ACTOR_ASSERTION_REPLAY": 409,
    "RUN_IN_PROGRESS": 409,
    "RUN_NOT_FOUND": 404,
    "PERSISTENCE_UNAVAILABLE": 503,
}


class AgentRunStore(Protocol):
    async def reserve(
        self,
        *,
        agent_run_id: str,
        client_id: str,
        idempotency_key: str,
        request_digest: str,
        assertion_id: str,
        world_id: str,
        run_id: str,
        branch_id: str,
        correlation_id: str,
        causation_id: str | None,
        traceparent: str,
        actor_subject: str,
        actor_roles: tuple[str, ...],
        policy_version: str,
        now: datetime,
    ) -> tuple[AgentRunRecord, bool]: ...

    async def finish(
        self,
        *,
        agent_run_id: str,
        state: str,
        state_history: tuple[str, ...],
        output: Mapping[str, Any] | None,
        failure_code: str | None,
        now: datetime,
    ) -> AgentRunRecord: ...

    async def get_authorized(
        self,
        *,
        agent_run_id: str,
        actor_subject: str,
        world_id: str,
        run_id: str,
        branch_id: str,
    ) -> AgentRunRecord | None: ...

    async def check(self) -> None: ...


@dataclass(frozen=True, slots=True)
class AgentRunApplication:
    """Run authentication, binding, deterministic orchestration and persistence."""

    service_verifier: ServiceTokenVerifier
    actor_verifier: ActorContextVerifier
    store: AgentRunStore
    orchestrator: DeterministicOrchestrator
    request_validator: Draft202012Validator

    async def invoke(
        self,
        body: Mapping[str, Any],
        *,
        authorization: str | None,
        actor_assertion: str | None,
        traceparent: str | None,
        causation_id: str | None,
    ) -> AgentRunRecord:
        try:
            principal = self.service_verifier.verify(bearer_token(authorization))
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHENTICATION_REQUIRED") from error
        if principal.client_id != CLIENT_ID or principal.audience != SERVICE_AUDIENCE:
            raise AgentRunStoreError("AUTHORIZATION_DENIED")
        try:
            principal.require_exact_scopes(frozenset({SERVICE_SCOPE}))
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHORIZATION_DENIED") from error

        if list(self.request_validator.iter_errors(dict(body))):
            raise AgentRunStoreError("INVALID_REQUEST")
        if not isinstance(traceparent, str) or not TRACEPARENT.fullmatch(traceparent):
            raise AgentRunStoreError("INVALID_REQUEST")
        if causation_id is not None and (
            not causation_id.strip() or len(causation_id) > 128
        ):
            raise AgentRunStoreError("INVALID_REQUEST")

        try:
            actor = self.actor_verifier.verify(
                actor_assertion or "",
                world_id=cast(str, body["world_id"]),
                run_id=cast(str, body["run_id"]),
                branch_id=cast(str, body["branch_id"]),
                correlation_id=cast(str, body["correlation_id"]),
            )
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHORIZATION_DENIED") from error

        input_context = cast(dict[str, Any], body["input_context"])
        try:
            observations = tuple(
                TriageObservation(
                    evidence_id=cast(str, item["evidence_id"]),
                    signal=TriageSignal(cast(str, item["signal"])),
                )
                for item in cast(list[dict[str, Any]], input_context["observations"])
            )
            triage = TriageRequest(cast(str, input_context["case_id"]), observations)
        except (TypeError, ValueError) as error:
            raise AgentRunStoreError("INVALID_REQUEST") from error

        digest_payload = {
            "invocation": dict(body),
            "actor_subject": actor.subject,
            "actor_roles": sorted(actor.roles),
            "traceparent": traceparent,
            "causation_id": causation_id,
        }
        request_digest = hashlib.sha256(
            json.dumps(
                digest_payload, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
        ).hexdigest()
        now = datetime.now(UTC)
        try:
            existing, created = await self.store.reserve(
                agent_run_id=cast(str, body["agent_run_id"]),
                client_id=principal.client_id,
                idempotency_key=cast(str, body["idempotency_key"]),
                request_digest=request_digest,
                assertion_id=actor.assertion_id,
                world_id=actor.world_id,
                run_id=actor.run_id,
                branch_id=actor.branch_id,
                correlation_id=actor.correlation_id,
                causation_id=causation_id,
                traceparent=traceparent,
                actor_subject=actor.subject,
                actor_roles=tuple(sorted(actor.roles)),
                policy_version=POLICY_VERSION,
                now=now,
            )
        except AgentRunStoreError:
            raise
        except Exception as error:
            raise AgentRunStoreError("PERSISTENCE_UNAVAILABLE") from error

        if not created:
            if existing.request_digest != request_digest:
                raise AgentRunStoreError("IDEMPOTENCY_CONFLICT")
            if existing.state == "ACCEPTED":
                raise AgentRunStoreError("RUN_IN_PROGRESS")
            return AgentRunRecord(
                agent_run_id=existing.agent_run_id,
                state=existing.state,
                state_history=existing.state_history,
                policy_version=existing.policy_version,
                toolset_version=existing.toolset_version,
                request_digest=existing.request_digest,
                output=existing.output,
                failure_code=existing.failure_code,
                idempotent_replay=True,
            )

        run_id = cast(str, body["agent_run_id"])
        request = AgentRunRequest(
            agent_run_id=run_id,
            tool_context=ToolContext(
                world_id=actor.world_id,
                world_kind=WorldKind.PRIMARY,
                task_type="SIGNAL_TRIAGE",
                allowed_tool_ids=frozenset(),
                actor_context=ActorContext(
                    initiated_by=f"service:{CLIENT_ID}",
                    service_identity=SERVICE_IDENTITY,
                    delegated_actor=actor.subject,
                    correlation_id=actor.correlation_id,
                    agent_run_id=run_id,
                ),
            ),
            input_context={"case_id": input_context["case_id"]},
        )
        task_policy = _triage_policy(
            frozenset(item.evidence_id for item in observations)
        )
        budget = _triage_budget()
        result = await self.orchestrator.execute_deterministic_triage(
            request,
            task_policy,
            budget,
            triage,
        )
        state_history = tuple(event.state.value for event in result.state_history)
        state = (
            "COMPLETED"
            if result.outcome is TerminalOutcome.COMPLETED
            else result.outcome.value
        )
        try:
            return await self.store.finish(
                agent_run_id=run_id,
                state=state,
                state_history=state_history,
                output=result.output,
                failure_code=result.failure_code,
                now=datetime.now(UTC),
            )
        except Exception as error:
            raise AgentRunStoreError("PERSISTENCE_UNAVAILABLE") from error

    async def read(
        self,
        agent_run_id: str,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
        correlation_id: str | None,
        authorization: str | None,
        actor_assertion: str | None,
        traceparent: str | None,
    ) -> AgentRunRecord:
        """Read one durable AgentRun only under its exact authenticated binding."""
        try:
            UUID(agent_run_id)
        except (TypeError, ValueError) as error:
            raise AgentRunStoreError("INVALID_REQUEST") from error
        if any(
            not isinstance(value, str) or not value.strip() or len(value) > 128
            for value in (world_id, run_id, branch_id, correlation_id)
        ):
            raise AgentRunStoreError("INVALID_REQUEST")
        if not isinstance(traceparent, str) or not TRACEPARENT.fullmatch(traceparent):
            raise AgentRunStoreError("INVALID_REQUEST")
        try:
            principal = self.service_verifier.verify(bearer_token(authorization))
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHENTICATION_REQUIRED") from error
        if principal.client_id != CLIENT_ID or principal.audience != SERVICE_AUDIENCE:
            raise AgentRunStoreError("AUTHORIZATION_DENIED")
        try:
            principal.require_exact_scopes(frozenset({SERVICE_READ_SCOPE}))
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHORIZATION_DENIED") from error
        try:
            actor = self.actor_verifier.verify(
                actor_assertion or "",
                world_id=world_id,
                run_id=run_id,
                branch_id=branch_id,
                correlation_id=cast(str, correlation_id),
            )
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHORIZATION_DENIED") from error
        try:
            record = await self.store.get_authorized(
                agent_run_id=agent_run_id,
                actor_subject=actor.subject,
                world_id=world_id,
                run_id=run_id,
                branch_id=branch_id,
            )
        except Exception as error:
            raise AgentRunStoreError("PERSISTENCE_UNAVAILABLE") from error
        if record is None:
            raise AgentRunStoreError("RUN_NOT_FOUND")
        if record.state == "ACCEPTED":
            raise AgentRunStoreError("RUN_IN_PROGRESS")
        output = record.output
        if isinstance(output, Mapping) and output.get("contract_version") in {
            "ai.root-cause-assessment.v1",
            "ai.root-cause-assessment.v2",
        }:
            try:
                validate_persisted_assessment_binding(
                    output, expected_world_id=world_id
                )
            except AssessmentError as error:
                # Do not return malformed or cross-world typed RCA from storage.
                raise AgentRunStoreError("PERSISTENCE_UNAVAILABLE") from error
        return record


class RcaInvocationHandler(Protocol):
    """Trusted server composition that runs one bound RCA request."""

    async def execute(
        self,
        body: Mapping[str, Any],
        *,
        actor: VerifiedActorContext,
        traceparent: str,
        causation_id: str | None,
    ) -> AgentRunResult: ...


RCA_POLICY_VERSION = "evidence-grounded-rca-v2"


@dataclass(frozen=True, slots=True)
class RcaInvocationApplication:
    """Authenticate, persist, and bind one strict RCA v2 invocation."""

    service_verifier: ServiceTokenVerifier
    actor_verifier: ActorContextVerifier
    store: AgentRunStore
    request_validator: Draft202012Validator
    handler: RcaInvocationHandler

    async def invoke(
        self,
        body: Mapping[str, Any],
        *,
        authorization: str | None,
        actor_assertion: str | None,
        traceparent: str | None,
        causation_id: str | None,
    ) -> AgentRunRecord:
        try:
            principal = self.service_verifier.verify(bearer_token(authorization))
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHENTICATION_REQUIRED") from error
        if principal.client_id != CLIENT_ID or principal.audience != SERVICE_AUDIENCE:
            raise AgentRunStoreError("AUTHORIZATION_DENIED")
        try:
            principal.require_exact_scopes(frozenset({SERVICE_SCOPE}))
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHORIZATION_DENIED") from error

        if list(self.request_validator.iter_errors(dict(body))):
            raise AgentRunStoreError("INVALID_REQUEST")
        if not isinstance(traceparent, str) or not TRACEPARENT.fullmatch(traceparent):
            raise AgentRunStoreError("INVALID_REQUEST")
        if causation_id is not None and (
            not causation_id.strip() or len(causation_id) > 128
        ):
            raise AgentRunStoreError("INVALID_REQUEST")
        try:
            actor = self.actor_verifier.verify(
                actor_assertion or "",
                world_id=cast(str, body["world_id"]),
                run_id=cast(str, body["run_id"]),
                branch_id=cast(str, body["branch_id"]),
                correlation_id=cast(str, body["correlation_id"]),
            )
        except ServiceAuthError as error:
            raise AgentRunStoreError("AUTHORIZATION_DENIED") from error

        digest_payload = {
            "invocation": dict(body),
            "actor_subject": actor.subject,
            "actor_roles": sorted(actor.roles),
            "traceparent": traceparent,
            "causation_id": causation_id,
        }
        request_digest = hashlib.sha256(
            json.dumps(
                digest_payload, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
        ).hexdigest()
        now = datetime.now(UTC)
        try:
            existing, created = await self.store.reserve(
                agent_run_id=cast(str, body["agent_run_id"]),
                client_id=principal.client_id,
                idempotency_key=cast(str, body["idempotency_key"]),
                request_digest=request_digest,
                assertion_id=actor.assertion_id,
                world_id=actor.world_id,
                run_id=actor.run_id,
                branch_id=actor.branch_id,
                correlation_id=actor.correlation_id,
                causation_id=causation_id,
                traceparent=traceparent,
                actor_subject=actor.subject,
                actor_roles=tuple(sorted(actor.roles)),
                policy_version=RCA_POLICY_VERSION,
                now=now,
            )
        except AgentRunStoreError:
            raise
        except Exception as error:
            raise AgentRunStoreError("PERSISTENCE_UNAVAILABLE") from error

        if not created:
            if existing.request_digest != request_digest:
                raise AgentRunStoreError("IDEMPOTENCY_CONFLICT")
            if existing.state == "ACCEPTED":
                raise AgentRunStoreError("RUN_IN_PROGRESS")
            return AgentRunRecord(
                agent_run_id=existing.agent_run_id,
                state=existing.state,
                state_history=existing.state_history,
                policy_version=existing.policy_version,
                toolset_version=existing.toolset_version,
                request_digest=existing.request_digest,
                output=existing.output,
                failure_code=existing.failure_code,
                idempotent_replay=True,
            )

        run_id = cast(str, body["agent_run_id"])
        try:
            result = await self.handler.execute(
                body,
                actor=actor,
                traceparent=traceparent,
                causation_id=causation_id,
            )
            output = result.output
            if result.agent_run_id != run_id:
                raise AssessmentError("RCA_RUN_BINDING_MISMATCH")
            if result.outcome is TerminalOutcome.COMPLETED and output is None:
                raise AssessmentError("RCA_OUTPUT_REQUIRED")
            if output is not None:
                if not isinstance(output, Mapping):
                    raise AssessmentError("RCA_V2_OUTPUT_REQUIRED")
                if output.get("contract_version") != "ai.root-cause-assessment.v2":
                    raise AssessmentError("RCA_V2_OUTPUT_REQUIRED")
                request_context = cast(dict[str, Any], body["input_context"])
                if (
                    output.get("incident_id") != request_context["incident_id"]
                    or output.get("base_revision") != request_context["base_revision"]
                ):
                    raise AssessmentError("RCA_REQUEST_BINDING_MISMATCH")
                validate_persisted_assessment_binding(
                    output, expected_world_id=actor.world_id
                )
            state_history = tuple(event.state.value for event in result.state_history)
            state = (
                "COMPLETED"
                if result.outcome is TerminalOutcome.COMPLETED
                else result.outcome.value
            )
            failure_code = result.failure_code
        except AssessmentError:
            state = "FAILED"
            state_history = ("CREATED", "AUTHENTICATED", "CONTEXT_BOUND", "FAILED")
            output = None
            failure_code = "RCA_OUTPUT_BINDING_INVALID"
        except Exception:
            state = "FAILED"
            state_history = ("CREATED", "AUTHENTICATED", "CONTEXT_BOUND", "FAILED")
            output = None
            failure_code = "RCA_RUNTIME_FAILURE"
        try:
            return await self.store.finish(
                agent_run_id=run_id,
                state=state,
                state_history=state_history,
                output=output,
                failure_code=failure_code,
                now=datetime.now(UTC),
            )
        except Exception as error:
            raise AgentRunStoreError("PERSISTENCE_UNAVAILABLE") from error


def create_app(
    application: AgentRunApplication,
    *,
    rca_application: RcaInvocationApplication | None = None,
    tool_runtime: AuthenticatedAiToolRuntime | None = None,
) -> FastAPI:
    """Create a strict HTTP surface; no provider, task policy or credentials default."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if tool_runtime is not None:
                await tool_runtime.aclose()

    app = FastAPI(
        title="AI Intelligence Application",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.ai_tool_runtime = tool_runtime

    @app.middleware("http")
    async def bind_request_traceparent(request: Any, call_next: Any) -> Any:
        value = request.headers.get("traceparent")
        token = _request_traceparent.set(
            value if isinstance(value, str) and TRACEPARENT.fullmatch(value) else None
        )
        try:
            return await call_next(request)
        finally:
            _request_traceparent.reset(token)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "live"}

    @app.get("/health/ready")
    async def ready(response: Response) -> dict[str, str]:
        try:
            await application.store.check()
        except Exception:
            response.status_code = 503
            return {"status": "not_ready"}
        return {"status": "ready"}

    @app.post("/v1/agent-runs", status_code=200)
    async def invoke(
        body: dict[str, Any],
        authorization: str | None = Header(default=None, alias="Authorization"),
        actor_assertion: str | None = Header(default=None, alias="X-Cap-Actor-Context"),
        traceparent: str | None = Header(default=None, alias="traceparent"),
        causation_id: str | None = Header(default=None, alias="X-Cap-Causation-ID"),
    ) -> JSONResponse:
        try:
            record = await application.invoke(
                body,
                authorization=authorization,
                actor_assertion=actor_assertion,
                traceparent=traceparent,
                causation_id=causation_id,
            )
        except AgentRunStoreError as error:
            status = _ERRORS.get(error.code, 400)
            return JSONResponse(
                status_code=status,
                content={
                    "schema_version": "ai.application-error.v1",
                    "code": error.code,
                },
            )
        return JSONResponse(content=_run_response(record))

    if rca_application is not None:

        @app.post("/v2/agent-runs", status_code=200)
        async def invoke_rca(
            body: dict[str, Any],
            authorization: str | None = Header(default=None, alias="Authorization"),
            actor_assertion: str | None = Header(
                default=None, alias="X-Cap-Actor-Context"
            ),
            traceparent: str | None = Header(default=None, alias="traceparent"),
            causation_id: str | None = Header(default=None, alias="X-Cap-Causation-ID"),
        ) -> JSONResponse:
            try:
                record = await rca_application.invoke(
                    body,
                    authorization=authorization,
                    actor_assertion=actor_assertion,
                    traceparent=traceparent,
                    causation_id=causation_id,
                )
            except AgentRunStoreError as error:
                status = _ERRORS.get(error.code, 400)
                return JSONResponse(
                    status_code=status,
                    content={
                        "schema_version": "ai.application-error.v1",
                        "code": error.code,
                    },
                )
            return JSONResponse(content=_run_response(record))

    @app.get("/v1/agent-runs/{agent_run_id}")
    async def read(
        agent_run_id: str,
        world_id: str,
        run_id: str,
        branch_id: str,
        authorization: str | None = Header(default=None, alias="Authorization"),
        actor_assertion: str | None = Header(default=None, alias="X-Cap-Actor-Context"),
        traceparent: str | None = Header(default=None, alias="traceparent"),
        correlation_id: str | None = Header(default=None, alias="X-Correlation-ID"),
    ) -> JSONResponse:
        try:
            record = await application.read(
                agent_run_id,
                world_id=world_id,
                run_id=run_id,
                branch_id=branch_id,
                correlation_id=correlation_id,
                authorization=authorization,
                actor_assertion=actor_assertion,
                traceparent=traceparent,
            )
        except AgentRunStoreError as error:
            status = _ERRORS.get(error.code, 400)
            return JSONResponse(
                status_code=status,
                content={
                    "schema_version": "ai.application-error.v1",
                    "code": error.code,
                },
            )
        return JSONResponse(
            content=_run_response(record), headers={"Cache-Control": "no-store"}
        )

    return app


def _run_response(record: AgentRunRecord) -> dict[str, Any]:
    return {
        "schema_version": "ai.application-run.v1",
        "agent_run_id": record.agent_run_id,
        "state": record.state,
        "state_history": list(record.state_history),
        "policy_version": record.policy_version,
        "toolset_version": record.toolset_version,
        "request_digest": record.request_digest,
        "output": record.output,
        "failure_code": record.failure_code,
        "idempotent_replay": record.idempotent_replay,
    }


def app_from_environment() -> FastAPI:
    """Build the service with authenticated read adapters and fail-closed grants."""
    database_url = os.environ["CAP_AI_DATABASE_URL"]
    issuer = os.environ["CAP_KEYCLOAK_ISSUER"]
    jwks_url = os.environ["CAP_KEYCLOAK_JWKS_URL"]
    public_key = Path(os.environ["CAP_BFF_ACTOR_CONTEXT_PUBLIC_KEY_FILE"]).read_bytes()
    repo_root = Path(os.environ.get("CAP_AI_REPOSITORY_ROOT", "/app"))
    service_verifier = ServiceTokenVerifier(
        issuer=issuer,
        audience=SERVICE_AUDIENCE,
        allowed_clients=frozenset({CLIENT_ID}),
        keys=JwksKeySource(jwks_url),
    )
    actor_verifier = ActorContextVerifier(
        issuer="operations-bff",
        idp_issuer=issuer,
        audience=ACTOR_AUDIENCE,
        public_key=public_key,
    )
    # The broker resolves only a verified grant bound around the current
    # authenticated RCA invocation. Until that handler is composed, dispatch
    # remains denied because no request-local grant is active.
    run_grant_broker = RequestScopedRunGrantBroker()
    tool_runtime = asyncio.run(
        compose_ai_tool_runtime_from_environment(
            repo_root,
            resolve_run_grant=run_grant_broker.resolve,
            trace_headers=lambda: {"traceparent": _request_traceparent.get() or ""},
            environ=os.environ,
        )
    )
    registry = tool_runtime.registry
    orchestrator = DeterministicOrchestrator(
        registry, _NoProvider(), _authorize_signal_triage
    )
    store = PostgresAgentRunStore(database_url)
    rca_app: RcaInvocationApplication | None = None
    if os.environ.get("CAP_AI_RCA_ENABLED", "").strip().lower() in {"1", "true", "yes"}:
        rca_app = _rca_app_from_environment(
            os.environ,
            repo_root=repo_root,
            service_verifier=service_verifier,
            actor_verifier=actor_verifier,
            store=store,
            registry=registry,
            run_grant_broker=run_grant_broker,
        )
    app = create_app(
        AgentRunApplication(
            service_verifier=service_verifier,
            actor_verifier=actor_verifier,
            store=store,
            orchestrator=orchestrator,
            request_validator=_request_validator(repo_root),
        ),
        rca_application=rca_app,
        tool_runtime=tool_runtime,
    )
    app.state.run_grant_broker = run_grant_broker
    return app


def _required_env(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required when CAP_AI_RCA_ENABLED is true")
    return value


def _rca_budget() -> AgentBudgetProfile:
    return AgentBudgetProfile(
        max_wall_time_seconds=420,
        max_llm_calls=12,
        max_tool_calls=8,
        max_calls_per_tool=4,
        max_parallel_tools=2,
        max_retries=0,
        max_input_tokens=60000,
        max_output_tokens=8000,
        context_budget_tokens=16000,
        cost_budget=Decimal("0"),
        cost_unit="USD",
        max_async_jobs=0,
    )


def _authorize_rca_run(request: AgentRunRequest) -> bool:
    actor = request.tool_context.actor_context
    return (
        request.tool_context.task_type == "ROOT_CAUSE_ANALYSIS"
        and actor is not None
        and actor.service_identity == SERVICE_IDENTITY
    )


def _rag_profile_options_from_env(
    environ: Mapping[str, str], retrieval_mode_cls: type[Any]
) -> dict[str, Any]:
    """Parse optional RAG retrieval profile parameters with backwards-compatible defaults."""
    raw_mode = environ.get("CAP_RAG_RETRIEVAL_MODE", "HYBRID").strip().upper()
    try:
        mode = retrieval_mode_cls(raw_mode)
    except ValueError as exc:
        raise ValueError(f"unsupported CAP_RAG_RETRIEVAL_MODE: {raw_mode!r}") from exc

    fusion = environ.get("CAP_RAG_FUSION", "RRF").strip().upper()
    if fusion not in {"RRF", "WEIGHTED_RRF"}:
        raise ValueError(f"unsupported CAP_RAG_FUSION: {fusion!r}")

    def _int_opt(name: str, default: int) -> int:
        raw = environ.get(name, "").strip()
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError as exc:
            raise ValueError(f"{name} must be an integer") from exc
        if value <= 0:
            raise ValueError(f"{name} must be positive")
        return value

    def _float_opt(name: str) -> float | None:
        raw = environ.get(name, "").strip()
        if not raw:
            return None
        try:
            return float(raw)
        except ValueError as exc:
            raise ValueError(f"{name} must be a float") from exc

    dense_weight = _float_opt("CAP_RAG_DENSE_WEIGHT")
    sparse_weight = _float_opt("CAP_RAG_SPARSE_WEIGHT")
    return {
        "mode": mode,
        "fusion": fusion,
        "dense_weight": dense_weight,
        "sparse_weight": sparse_weight,
        "rrf_k": _int_opt("CAP_RAG_RRF_K", 60),
        "top_k": _int_opt("CAP_RAG_TOP_K", 5),
        "candidate_k": _int_opt("CAP_RAG_CANDIDATE_K", 20),
    }


def _rca_app_from_environment(
    environ: Mapping[str, str],
    *,
    repo_root: Path,
    service_verifier: ServiceTokenVerifier,
    actor_verifier: ActorContextVerifier,
    store: PostgresAgentRunStore,
    registry: Any,
    run_grant_broker: RequestScopedRunGrantBroker,
) -> RcaInvocationApplication:
    """Compose the unified RCA v2 application from explicit runtime bindings."""
    from cap_rag_corpus_registry.records import (
        CorpusVersionRecord,
        KnowledgeChunkRecord,
    )
    from cap_rag_corpus_registry.registry import Registry as RagRegistry
    from qdrant_client import QdrantClient

    from .agent_provider_gateway import GatewayAgentProvider
    from .behavior import AIBehaviorBundle
    from .egress import EgressAuditor
    from .openai_chat_payload import (
        OpenAICompatibleChatPayloadBuilder,
        SlidingWindowQuotaGuard,
        authorized_tools_for_phase,
        compose_gemini_candidate_provider,
        compose_groq_free_provider,
        estimate_chat_tokens,
        file_secret_source,
    )
    from .provider import ProviderGateway
    from .provider_pool import ProviderPoolCandidate, QuotaAwareRunProviderSelector
    from .rag.bge_m3 import BgeM3DenseEncoder
    from .rag.retrieval import RetrievalMode, SparseVocabulary
    from .rca_composition import (
        RCA_ALLOWED_TOOL_IDS,
        RCA_TOOL_POLICY_VERSION,
        compose_bound_rag_context_source,
        compose_rca_application_with_core_client,
        compose_simulator_world_context_client,
        rca_task_policy,
    )
    from .service_credentials import (
        ai_core_rca_context_credentials,
        ai_simulator_world_context_credentials,
    )

    core_base_url = _required_env(environ, "CAP_AI_CORE_BASE_URL")
    sim_base_url = _required_env(environ, "CAP_AI_SIMULATOR_BASE_URL")
    qdrant_url = _required_env(environ, "CAP_QDRANT_URL")
    qdrant_read_key = _required_env(environ, "CAP_QDRANT_READ_API_KEY")
    rag_dsn = _required_env(environ, "CAP_RAG_RUNTIME_DSN")
    collection_name = _required_env(environ, "CAP_RAG_COLLECTION_NAME")
    corpus_version_id = _required_env(environ, "CAP_RAG_CORPUS_VERSION_ID")
    profile_id = _required_env(environ, "CAP_RAG_RETRIEVAL_PROFILE_ID")
    provider_kind = environ.get("CAP_AI_PROVIDER_KIND", "groq").strip().lower()

    provider_configs: list[tuple[Any, SlidingWindowQuotaGuard]] = []
    provider_secrets: list[str] = []
    pool_selector: QuotaAwareRunProviderSelector | None = None
    provider: Any = _NoProvider()

    if provider_kind == "groq":
        groq_key = _required_env(environ, "GROQ_API_KEY")
        llm_provider = compose_groq_free_provider(
            model_revision=environ.get("CAP_AI_GROQ_MODEL", "").strip() or None,
            http_client=httpx.AsyncClient(timeout=30.0),
        )
        quota_state_raw = environ.get("CAP_AI_QUOTA_STATE_FILE", "").strip()
        quota_state_path = Path(quota_state_raw) if quota_state_raw else None
        quota_guard = SlidingWindowQuotaGuard(
            max_short_wait_seconds=65.0,
            clock=time.time if quota_state_path is not None else time.monotonic,
            state_path=quota_state_path,
        )
        provider_secrets.append(groq_key)
        provider_configs.append((llm_provider, quota_guard))
    elif provider_kind == "pool":
        groq_key = _required_env(environ, "GROQ_API_KEY")
        gemini_model = environ.get(
            "CAP_AI_GEMINI_MODEL", "gemini-3.5-flash-lite"
        ).strip()
        if gemini_model != "gemini-3.5-flash-lite":
            raise ValueError("GEMINI_FREE_MODEL_NOT_VERIFIED")
        gemini_source = file_secret_source(
            Path(_required_env(environ, "CAP_AI_GEMINI_API_KEY_FILE"))
        )
        gemini_key = gemini_source()
        if not isinstance(gemini_key, str) or not gemini_key.strip():
            raise ValueError("provider credential file is unavailable")
        groq_state_path = Path(_required_env(environ, "CAP_AI_QUOTA_STATE_FILE"))
        gemini_state_base = Path(
            _required_env(environ, "CAP_AI_GEMINI_QUOTA_STATE_FILE")
        )
        gemini_state_path = gemini_state_base.with_name(
            f"{gemini_state_base.name}.{gemini_model}"
        )

        def _positive_limit(name: str) -> int:
            raw = _required_env(environ, name)
            try:
                value = int(raw)
            except ValueError:
                raise ValueError(f"{name} must be a positive integer") from None
            if value <= 0:
                raise ValueError(f"{name} must be a positive integer")
            return value

        groq_provider = compose_groq_free_provider(
            model_revision=environ.get("CAP_AI_GROQ_MODEL", "").strip() or None,
            http_client=httpx.AsyncClient(timeout=30.0),
        )
        gemini_provider = compose_gemini_candidate_provider(
            model_id=gemini_model,
            # Keep the audited secret snapshot and transport credential aligned.
            # A mounted key rotation takes effect on the next service startup.
            secret_source=lambda: gemini_key,
            http_client=httpx.AsyncClient(timeout=30.0),
        )
        groq_guard = SlidingWindowQuotaGuard(
            max_short_wait_seconds=2.0,
            clock=time.time,
            state_path=groq_state_path,
        )
        gemini_guard = SlidingWindowQuotaGuard(
            max_rpm=_positive_limit("CAP_AI_GEMINI_FREE_RPM"),
            max_tpm=_positive_limit("CAP_AI_GEMINI_FREE_TPM"),
            max_rpd=_positive_limit("CAP_AI_GEMINI_FREE_RPD"),
            max_tpd=_positive_limit("CAP_AI_GEMINI_FREE_TPD"),
            max_short_wait_seconds=2.0,
            clock=time.time,
            state_path=gemini_state_path,
        )
        provider_secrets.extend((groq_key, gemini_key))
        # Candidate order is policy: prefer the verified zero-cost Gemini route,
        # then fall back to Groq when Gemini's local free quota is unavailable.
        provider_configs.extend(
            ((gemini_provider, gemini_guard), (groq_provider, groq_guard))
        )
    elif provider_kind == "test-double":
        provider = _NoProvider()
    else:
        raise ValueError(f"UNSUPPORTED_AI_PROVIDER_KIND: {provider_kind}")

    if provider_configs:
        task_policy = rca_task_policy(repo_root)
        auditor = EgressAuditor(known_secrets=tuple(provider_secrets))
        audit_logger = logging.getLogger("uvicorn.error")

        def _log_provider_audit(rec: Any) -> None:
            usage = getattr(rec, "usage", None)
            audit_logger.info(
                "provider_audit run_id=%s model=%s fingerprint=%s input_tokens=%s output_tokens=%s cost=%s",
                getattr(rec, "agent_run_id", None),
                getattr(rec, "reported_model_id", None),
                getattr(rec, "reported_system_fingerprint", None),
                getattr(usage, "input_tokens", None),
                getattr(usage, "output_tokens", None),
                getattr(usage, "cost", None),
            )

        def _resolve_phase_tools(req: Any) -> Any:
            if req.phase not in task_policy.required_tool_phases:
                return ()
            grant = run_grant_broker.active_grant(req.agent_run_id)
            if grant is None:
                return ()
            return authorized_tools_for_phase(
                registry,
                ToolContext(
                    world_id=grant.world_id,
                    world_kind=WorldKind.PRIMARY,
                    task_type=grant.task_type,
                    allowed_tool_ids=grant.allowed_tool_ids,
                    actor_context=ActorContext(
                        initiated_by=f"service:{ACTOR_AUDIENCE}",
                        service_identity=SERVICE_IDENTITY,
                        delegated_actor=grant.actor_subject,
                        correlation_id=req.agent_run_id,
                        agent_run_id=req.agent_run_id,
                    ),
                ),
                req.phase,
                phase_allowed_tools=dict.fromkeys(
                    task_policy.required_tool_phases, RCA_ALLOWED_TOOL_IDS
                ),
            )

        def _compose_agent_provider(
            llm_provider: Any, quota_guard: SlidingWindowQuotaGuard
        ) -> GatewayAgentProvider:
            bundle = AIBehaviorBundle(
                provider=llm_provider.identity,
                prompt_version="rca-prompt-v2",
                toolset_version=TOOLSET_VERSION,
                retrieval_config_version=profile_id,
                agent_config_version="rca-agent-v2",
                runtime_config_version="0.1.0",
                policy_guardrail_version=RCA_TOOL_POLICY_VERSION,
            )
            return GatewayAgentProvider(
                gateway=ProviderGateway(
                    auditor, lambda _rec: None, quota_guard=quota_guard
                ),
                llm_provider=llm_provider,
                behavior_bundle=bundle,
                build_payload=OpenAICompatibleChatPayloadBuilder(
                    model_id=llm_provider.identity.model_id,
                    source_ref="rca-runtime-v2",
                    external_processing_permitted=True,
                    resolve_tools=_resolve_phase_tools,
                    is_final_phase=lambda req: req.phase == task_policy.phases[-1],
                    final_output_schema=task_policy.output_schema,
                    required_tool_phases=task_policy.required_tool_phases,
                ),
                estimate_tokens=lambda req: estimate_chat_tokens(
                    req,
                    resolve_tools=_resolve_phase_tools,
                    is_final_phase=lambda r: r.phase == task_policy.phases[-1],
                    final_output_schema=task_policy.output_schema,
                    required_tool_phases=task_policy.required_tool_phases,
                ),
                invocation_sink=_log_provider_audit,
                max_turn_output_tokens=1000,
                provider_retry_limit=1 if provider_kind == "pool" else 0,
                max_provider_retry_after_seconds=2.0,
            )

        agent_providers = tuple(
            _compose_agent_provider(llm_provider, quota_guard)
            for llm_provider, quota_guard in provider_configs
        )
        provider = agent_providers[0]
        if provider_kind == "pool":
            pool_selector = QuotaAwareRunProviderSelector(
                tuple(
                    ProviderPoolCandidate(
                        agent_provider,
                        lambda tokens, guard=quota_guard: guard.required_wait_seconds(
                            time.time(), tokens
                        ),
                        max_wait_seconds=0.0,
                    )
                    for agent_provider, (_llm_provider, quota_guard) in zip(
                        agent_providers, provider_configs, strict=True
                    )
                )
            )

    rag_reg = RagRegistry.connect(rag_dsn)
    try:
        members = rag_reg.corpus_members(corpus_version_id)
        if not members:
            raise ValueError(f"RAG corpus_version_id not found: {corpus_version_id}")
        corpus_row = rag_reg.conn.execute(
            "SELECT content_sha256, created_at FROM rag.corpus_version WHERE corpus_version_id = %s",
            (corpus_version_id,),
        ).fetchone()
        if corpus_row is None:
            raise ValueError(f"RAG corpus_version_id not found: {corpus_version_id}")
        corpus = CorpusVersionRecord(
            corpus_version_id=corpus_version_id,
            document_version_ids=members,
            content_sha256=corpus_row["content_sha256"],
            created_at=corpus_row["created_at"],
        )
        chunk_rows = rag_reg.conn.execute(
            "SELECT chunk_id, document_version_id, section_path, ordinal, identity_occurrence, "
            "content, content_sha256, source_location, chunk_policy_version "
            "FROM rag.knowledge_chunk WHERE document_version_id = ANY(%s) ORDER BY document_version_id, ordinal",
            (list(members),),
        ).fetchall()
        chunks = tuple(
            KnowledgeChunkRecord(
                chunk_id=row["chunk_id"],
                document_version_id=row["document_version_id"],
                section_path=tuple(row["section_path"]),
                ordinal=row["ordinal"],
                identity_occurrence=row["identity_occurrence"],
                content=row["content"],
                content_sha256=row["content_sha256"],
                source_location=row["source_location"],
                chunk_policy_version=row["chunk_policy_version"],
            )
            for row in chunk_rows
        )
    finally:
        rag_reg.close()

    encoder = BgeM3DenseEncoder(
        batch_size=2,
        torch_threads=2,
        cache_dir=environ.get("HF_HUB_CACHE") or environ.get("HF_HOME"),
    )
    vocabulary = SparseVocabulary.from_chunks(corpus_version_id, chunks)
    qdrant_client = QdrantClient(url=qdrant_url, api_key=qdrant_read_key, timeout=30)
    rag_opts = _rag_profile_options_from_env(environ, RetrievalMode)
    context_source = compose_bound_rag_context_source(
        qdrant_client=qdrant_client,
        corpus=corpus,
        canonical_chunks=chunks,
        vocabulary=vocabulary,
        encoder=encoder,
        collection_name=collection_name,
        expected_corpus_version_id=corpus_version_id,
        expected_profile_id=profile_id,
        **rag_opts,
    )

    rca_orchestrator = DeterministicOrchestrator(
        registry,
        provider,
        _authorize_rca_run,
        provider_selector=pool_selector,
    )
    rca_app, _core_client = compose_rca_application_with_core_client(
        repo_root=repo_root,
        service_verifier=service_verifier,
        actor_verifier=actor_verifier,
        store=store,
        request_validator=_rca_request_validator(repo_root),
        context_source=context_source,
        orchestrator=rca_orchestrator,
        budget=_rca_budget(),
        grant_broker=run_grant_broker,
        core_base_url=core_base_url,
        core_credentials=ai_core_rca_context_credentials(environ),
        read_simulator_world_context=compose_simulator_world_context_client(
            simulator_base_url=sim_base_url,
            credentials=ai_simulator_world_context_credentials(environ),
        ),
        trace_headers=lambda: {"traceparent": _request_traceparent.get() or ""},
    )
    return rca_app


def _request_validator(repo_root: Path) -> Draft202012Validator:
    path = (
        repo_root
        / "services/ai-intelligence/contracts/v1/ai.application-invocation.v1.schema.json"
    )
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError("AI invocation contract unavailable") from error
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _rca_request_validator(repo_root: Path) -> Draft202012Validator:
    path = (
        repo_root
        / "services/ai-intelligence/contracts/v2/ai.rca-invocation.v2.schema.json"
    )
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError("RCA invocation v2 contract unavailable") from error
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _triage_policy(evidence_ids: frozenset[str]) -> AgentTaskPolicy:
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": [
            "case_id",
            "status",
            "reason_code",
            "evidence_ids",
            "behavior_mode",
            "behavior_version",
        ],
        "properties": {
            "case_id": {"type": "string"},
            "status": {
                "enum": [
                    "REVIEW_REQUIRED",
                    "NO_ANOMALY_OBSERVED",
                    "INSUFFICIENT_EVIDENCE",
                ]
            },
            "reason_code": {"type": "string"},
            "evidence_ids": {"type": "array", "items": {"type": "string"}},
            "behavior_mode": {"const": "DETERMINISTIC_NON_LLM"},
            "behavior_version": {"const": "deterministic-triage-v1"},
        },
    }
    return AgentTaskPolicy(
        task_type="SIGNAL_TRIAGE",
        phases=(AgentState.EVIDENCE_NORMALIZATION,),
        output_schema=schema,
        reference_constraints=(
            ReferenceConstraint(
                path=("evidence_ids",),
                allowed_values=evidence_ids or frozenset({"__no_evidence__"}),
                required=False,
            ),
        ),
    )


def _triage_budget() -> AgentBudgetProfile:
    return AgentBudgetProfile(
        max_wall_time_seconds=2,
        max_llm_calls=1,
        max_tool_calls=0,
        max_calls_per_tool=1,
        max_parallel_tools=1,
        max_retries=0,
        max_input_tokens=0,
        max_output_tokens=0,
        context_budget_tokens=1,
        cost_budget=Decimal("0"),
        cost_unit="USD",
        max_async_jobs=0,
    )


def _authorize_signal_triage(request: AgentRunRequest) -> bool:
    actor = request.tool_context.actor_context
    return (
        request.tool_context.task_type == "SIGNAL_TRIAGE"
        and actor is not None
        and actor.service_identity == SERVICE_IDENTITY
        and not request.tool_context.allowed_tool_ids
    )


class _NoProvider:
    def estimate_input_tokens(self, request: ProviderRequest) -> int:
        del request
        raise AssertionError("deterministic baseline must not call a provider")

    async def generate(
        self,
        request: ProviderRequest,
        *,
        max_output_tokens: int,
        remaining_cost: Decimal,
        cost_unit: str,
        timeout_seconds: float,
    ) -> ProviderTurn:
        del request, max_output_tokens, remaining_cost, cost_unit, timeout_seconds
        raise AssertionError("deterministic baseline must not call a provider")
