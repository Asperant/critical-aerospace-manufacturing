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
import os
import re
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, cast
from uuid import UUID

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
    app = create_app(
        AgentRunApplication(
            service_verifier=service_verifier,
            actor_verifier=actor_verifier,
            store=PostgresAgentRunStore(database_url),
            orchestrator=orchestrator,
            request_validator=_request_validator(repo_root),
        ),
        tool_runtime=tool_runtime,
    )
    app.state.run_grant_broker = run_grant_broker
    return app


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
