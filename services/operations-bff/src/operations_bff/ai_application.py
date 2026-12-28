"""Authenticated BFF transport to the fixed AI application boundary."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import propagate, trace

from .actor import Authenticated, authenticate_request
from .delegation import AI_AUDIENCE, issue_session_actor_assertion
from .errors import (
    AgentRunInProgress,
    AgentRunNotFound,
    BadRequest,
    PermissionDenied,
    Unavailable,
)
from .session import SessionManager

AI_SCOPE = "ai:agent-run:create"
AI_READ_SCOPE = "ai:agent-run:read"


class ScopedTokenProvider(Protocol):
    def access_token(self, *, audience: str, scope: str) -> str: ...


class ActorAssertionSigner(Protocol):
    def issue(
        self,
        *,
        subject: str,
        roles: tuple[str, ...],
        authenticated_at: datetime,
        audience: str,
        world_id: str,
        run_id: str,
        branch_id: str,
        correlation_id: str,
        now: datetime,
    ) -> str: ...


@dataclass(frozen=True)
class AIInvocation:
    run_id: str
    branch_id: str
    idempotency_key: str
    task_type: str
    input_context: Mapping[str, Any]


def _invocation(payload: object) -> AIInvocation:
    if not isinstance(payload, dict):
        raise BadRequest("AI invocation does not match the contract")
    expected = {"run_id", "branch_id", "idempotency_key", "task_type", "input_context"}
    if set(payload) != expected:
        raise BadRequest("AI invocation does not match the contract")
    for field in ("run_id", "branch_id", "idempotency_key", "task_type"):
        value = payload[field]
        if not isinstance(value, str) or not value.strip():
            raise BadRequest("AI invocation does not match the contract")
    if len(payload["run_id"]) > 128 or len(payload["branch_id"]) > 128:
        raise BadRequest("AI invocation does not match the contract")
    if not 16 <= len(payload["idempotency_key"]) <= 128:
        raise BadRequest("AI invocation does not match the contract")
    if payload["task_type"] not in {"SIGNAL_TRIAGE", "ROOT_CAUSE_ASSESSMENT"}:
        raise BadRequest("AI task is not available through this boundary")
    context = payload["input_context"]
    if not isinstance(context, dict):
        raise BadRequest("AI invocation does not match the contract")
    return AIInvocation(
        run_id=payload["run_id"],
        branch_id=payload["branch_id"],
        idempotency_key=payload["idempotency_key"],
        task_type=payload["task_type"],
        input_context=context,
    )


class AIApplicationHTTPClient:
    """Use an exact BFF service credential plus a session-derived assertion."""

    def __init__(
        self,
        *,
        base_url: str,
        service_credentials: ScopedTokenProvider,
        read_service_credentials: ScopedTokenProvider,
        actor_signer: ActorAssertionSigner,
        world_id: str,
        http_client: httpx.Client,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("AI base URL must be absolute HTTP(S)")
        if not world_id.strip():
            raise ValueError("AI world id is required")
        self._base_url = base_url.rstrip("/")
        self._credentials = service_credentials
        self._read_credentials = read_service_credentials
        self._signer = actor_signer
        self._world_id = world_id
        self._http = http_client

    def invoke(
        self,
        invocation: AIInvocation,
        *,
        authenticated: Authenticated,
        correlation_id: str,
        now: datetime,
    ) -> Mapping[str, Any]:
        if (
            not correlation_id.strip()
            or now.tzinfo is None
            or now.utcoffset() != UTC.utcoffset(now)
        ):
            raise Unavailable("BFF request context is unavailable")
        try:
            token = self._credentials.access_token(audience=AI_AUDIENCE, scope=AI_SCOPE)
            assertion = issue_session_actor_assertion(
                self._signer,
                authenticated,
                audience=AI_AUDIENCE,
                world_id=self._world_id,
                run_id=invocation.run_id,
                branch_id=invocation.branch_id,
                correlation_id=correlation_id,
                now=now,
            )
        except Exception as error:
            raise Unavailable("AI service credentials are unavailable") from error
        if not isinstance(token, str) or not token.strip():
            raise Unavailable("AI service credentials are unavailable")

        carrier: dict[str, str] = {}
        propagate.inject(carrier)
        traceparent = carrier.get("traceparent")
        if not traceparent:
            raise Unavailable("BFF trace context is unavailable")
        is_rca_v2 = invocation.task_type == "ROOT_CAUSE_ASSESSMENT"
        body = {
            "schema_version": (
                "ai.rca-invocation.v2" if is_rca_v2 else "ai.application-invocation.v1"
            ),
            "agent_run_id": str(uuid4()),
            "world_id": self._world_id,
            "run_id": invocation.run_id,
            "branch_id": invocation.branch_id,
            "correlation_id": correlation_id,
            "idempotency_key": invocation.idempotency_key,
            "task_type": invocation.task_type,
            "input_context": dict(invocation.input_context),
        }
        target_path = "/v2/agent-runs" if is_rca_v2 else "/v1/agent-runs"
        post_kwargs: dict[str, Any] = {}
        if is_rca_v2:
            post_kwargs["timeout"] = 180.0
        try:
            response = self._http.post(
                f"{self._base_url}{target_path}",
                json=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Cap-Actor-Context": assertion,
                    "traceparent": traceparent,
                    "X-Correlation-ID": correlation_id,
                    "Accept": "application/json",
                    "Cache-Control": "no-store",
                },
                **post_kwargs,
            )
        except httpx.HTTPError as error:
            raise Unavailable("AI application is unavailable") from error
        if response.status_code in {401, 403}:
            raise PermissionDenied("AI invocation was denied")
        if response.status_code != 200:
            raise Unavailable("AI application is unavailable")
        try:
            result = response.json()
        except ValueError as error:
            raise Unavailable("AI application response is invalid") from error
        if (
            not isinstance(result, dict)
            or result.get("schema_version") != "ai.application-run.v1"
        ):
            raise Unavailable("AI application response is invalid")
        return result

    @property
    def world_id(self) -> str:
        return self._world_id

    def read(
        self,
        agent_run_id: str,
        *,
        run_id: str,
        branch_id: str,
        authenticated: Authenticated,
        correlation_id: str,
        now: datetime,
    ) -> Mapping[str, Any] | None:
        if (
            not agent_run_id.strip()
            or not run_id.strip()
            or not branch_id.strip()
            or not correlation_id.strip()
            or now.tzinfo is None
            or now.utcoffset() != UTC.utcoffset(now)
        ):
            raise BadRequest("AI run query context is invalid")
        try:
            token = self._read_credentials.access_token(
                audience=AI_AUDIENCE, scope=AI_READ_SCOPE
            )
            assertion = issue_session_actor_assertion(
                self._signer,
                authenticated,
                audience=AI_AUDIENCE,
                world_id=self._world_id,
                run_id=run_id,
                branch_id=branch_id,
                correlation_id=correlation_id,
                now=now,
            )
        except Exception as error:
            raise Unavailable("AI service credentials are unavailable") from error
        carrier: dict[str, str] = {}
        propagate.inject(carrier)
        traceparent = carrier.get("traceparent")
        if not traceparent:
            raise Unavailable("BFF trace context is unavailable")
        try:
            response = self._http.get(
                f"{self._base_url}/v1/agent-runs/{agent_run_id}",
                params={
                    "world_id": self._world_id,
                    "run_id": run_id,
                    "branch_id": branch_id,
                },
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Cap-Actor-Context": assertion,
                    "traceparent": traceparent,
                    "X-Correlation-ID": correlation_id,
                    "Accept": "application/json",
                    "Cache-Control": "no-store",
                },
            )
        except httpx.HTTPError as error:
            raise Unavailable("AI application is unavailable") from error
        if response.status_code in {401, 403}:
            raise PermissionDenied("AI run read was denied")
        if response.status_code == 404:
            return None
        if response.status_code == 409:
            raise AgentRunInProgress("AI run is still in progress")
        if response.status_code != 200:
            raise Unavailable("AI application is unavailable")
        try:
            result = response.json()
        except ValueError as error:
            raise Unavailable("AI application response is invalid") from error
        if (
            not isinstance(result, dict)
            or result.get("schema_version") != "ai.application-run.v1"
            or result.get("agent_run_id") != agent_run_id
        ):
            raise Unavailable("AI application response is invalid")
        return result


def mount_ai_application_route(
    app: FastAPI,
    *,
    sessions: SessionManager,
    client: AIApplicationHTTPClient,
    clock: Callable[[], datetime],
) -> None:
    """Expose one session-gated AI invocation; caller identity is never forwarded."""

    def invoke(request: Request, payload: dict[str, Any]) -> JSONResponse:
        authenticated = authenticate_request(
            sessions,
            method="POST",
            cookies=request.cookies,
            headers=request.headers,
            now=clock(),
        )
        invocation = _invocation(payload)
        correlation_id = getattr(request.state, "correlation_id", None)
        if not isinstance(correlation_id, str) or not correlation_id.strip():
            raise Unavailable("BFF correlation context is unavailable")
        tracer = trace.get_tracer("operations-bff.ai-application")
        with tracer.start_as_current_span("bff.ai-agent-run"):
            try:
                result = client.invoke(
                    invocation,
                    authenticated=authenticated,
                    correlation_id=correlation_id,
                    now=clock(),
                )
            except ValueError as error:
                raise BadRequest("AI invocation context is invalid") from error
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    app.add_api_route(
        "/v1/ai/agent-runs",
        invoke,
        methods=["POST"],
        name="invokeAiAgentRun",
        operation_id="invokeAiAgentRun",
        response_class=JSONResponse,
    )

    def read(
        request: Request, agent_run_id: str, run_id: str, branch_id: str
    ) -> JSONResponse:
        authenticated = authenticate_request(
            sessions,
            method="GET",
            cookies=request.cookies,
            headers=request.headers,
            now=clock(),
        )
        correlation_id = getattr(request.state, "correlation_id", None)
        if not isinstance(correlation_id, str) or not correlation_id.strip():
            raise Unavailable("BFF correlation context is unavailable")
        result = client.read(
            agent_run_id,
            run_id=run_id,
            branch_id=branch_id,
            authenticated=authenticated,
            correlation_id=correlation_id,
            now=clock(),
        )
        if result is None:
            raise AgentRunNotFound("AI run was not found")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    app.add_api_route(
        "/v1/ai/agent-runs/{agent_run_id}",
        read,
        methods=["GET"],
        name="readAiAgentRun",
        operation_id="readAiAgentRun",
        response_class=JSONResponse,
    )
