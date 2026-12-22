"""Authenticated, durable HTTP application for the bounded AI boundary.

The first application task is deliberately the existing deterministic
``SIGNAL_TRIAGE`` baseline. It does not claim RCA, provider execution, evidence
verification, or proposal authority. Every request still passes the trusted
BFF actor assertion, scoped service token, deterministic orchestrator, and a
durable idempotent run store.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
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
from fastapi import FastAPI, Header, Response
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator, FormatChecker

from .baseline import TriageObservation, TriageRequest, TriageSignal
from .orchestrator import (
    AgentBudgetProfile,
    AgentRunRequest,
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
from .tool_registry import ActorContext, ToolContext, ToolRegistry, WorldKind

CLIENT_ID = "cap-operations-bff"
SERVICE_IDENTITY = "cap-ai-intelligence"
SERVICE_AUDIENCE = "ai-intelligence-service"
SERVICE_SCOPE = "ai:agent-run:create"
SERVICE_READ_SCOPE = "ai:agent-run:read"
ACTOR_AUDIENCE = "ai-intelligence-service"
POLICY_VERSION = "signal-triage-v1"
TOOLSET_VERSION = "ai.tool-interface.v1"
TRACEPARENT = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")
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
        if (
            isinstance(output, Mapping)
            and output.get("contract_version") == "ai.root-cause-assessment.v1"
        ):
            try:
                validate_persisted_assessment_binding(
                    output, expected_world_id=world_id
                )
            except AssessmentError as error:
                # Do not return malformed or cross-world typed RCA from storage.
                raise AgentRunStoreError("PERSISTENCE_UNAVAILABLE") from error
        return record


def create_app(application: AgentRunApplication) -> FastAPI:
    """Create a strict HTTP surface; no provider, task policy or credentials default."""
    app = FastAPI(title="AI Intelligence Application", docs_url=None, redoc_url=None)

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
    """Build the deterministic-only service from explicit runtime inputs."""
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
    registry = ToolRegistry.load(repo_root, authorizer=_deny_tools)
    orchestrator = DeterministicOrchestrator(
        registry, _NoProvider(), _authorize_signal_triage
    )
    return create_app(
        AgentRunApplication(
            service_verifier=service_verifier,
            actor_verifier=actor_verifier,
            store=PostgresAgentRunStore(database_url),
            orchestrator=orchestrator,
            request_validator=_request_validator(repo_root),
        )
    )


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


def _deny_tools(*_args: object, **_kwargs: object) -> bool:
    return False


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
