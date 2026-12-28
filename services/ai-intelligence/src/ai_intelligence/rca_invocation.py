"""Trusted composition adapter for authenticated RCA v2 invocations."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from cap_service_auth.actor_context import VerifiedActorContext

from .orchestrator import AgentRunRequest, AgentRunResult, TerminalOutcome
from .root_cause_assessment import seal_assessment_evidence_digests
from .tool_authorization import RequestScopedRunGrantBroker
from .tool_registry import ActorContext, ToolContext, WorldKind


class RcaInvocationCaller(Protocol):
    """The server-bound retrieval caller used by the authenticated route."""

    async def execute(
        self, request: AgentRunRequest, *, retrieval_query: str
    ) -> AgentRunResult: ...


class OperationalContextSource(Protocol):
    """Trusted service adapters that resolve operational facts for one request."""

    def __call__(
        self, body: Mapping[str, Any], actor: VerifiedActorContext
    ) -> Mapping[str, Any] | Awaitable[Mapping[str, Any]]: ...


class WorldKindResolver(Protocol):
    def __call__(self, actor: VerifiedActorContext) -> WorldKind: ...


@dataclass(frozen=True, slots=True)
class BoundRcaInvocationHandler:
    """Bind verified HTTP context to the server-owned RCA caller."""

    caller: RcaInvocationCaller
    grant_broker: RequestScopedRunGrantBroker
    resolve_operational_context: OperationalContextSource
    resolve_world_kind: WorldKindResolver
    allowed_tool_ids: frozenset[str]
    tool_policy_version: str = "rca-run-tool-policy-v2"
    grant_ttl: timedelta = timedelta(minutes=7)

    async def execute(
        self,
        body: Mapping[str, Any],
        *,
        actor: VerifiedActorContext,
        traceparent: str,
        causation_id: str | None,
    ) -> AgentRunResult:
        del traceparent, causation_id  # HTTP middleware and durable store bind these.
        raw_input = body["input_context"]
        if not isinstance(raw_input, Mapping):
            raise ValueError("RCA_INPUT_CONTEXT_INVALID")
        incident_id = raw_input.get("incident_id")
        base_revision = raw_input.get("base_revision")
        retrieval_query = raw_input.get("retrieval_query")
        if (
            not isinstance(incident_id, str)
            or not incident_id.strip()
            or not isinstance(base_revision, str)
            or not base_revision.strip()
            or not isinstance(retrieval_query, str)
            or not retrieval_query.strip()
        ):
            raise ValueError("RCA_INPUT_CONTEXT_INVALID")

        resolved = self.resolve_operational_context(body, actor)
        if inspect.isawaitable(resolved):
            resolved = await resolved
        operational = dict(resolved)
        if "documentary_context" in operational:
            raise ValueError("RCA_DOCUMENTARY_CONTEXT_IS_SERVER_OWNED")
        if "incident_id" in operational and operational["incident_id"] != incident_id:
            raise ValueError("RCA_INCIDENT_BINDING_MISMATCH")
        if (
            "base_revision" in operational
            and operational["base_revision"] != base_revision
        ):
            raise ValueError("RCA_REVISION_BINDING_MISMATCH")
        operational["incident_id"] = incident_id
        operational["base_revision"] = base_revision

        run_id = str(body["agent_run_id"])
        request = AgentRunRequest(
            agent_run_id=run_id,
            tool_context=ToolContext(
                world_id=actor.world_id,
                world_kind=self.resolve_world_kind(actor),
                task_type="ROOT_CAUSE_ANALYSIS",
                allowed_tool_ids=self.allowed_tool_ids,
                actor_context=ActorContext(
                    initiated_by=f"service:{actor.audience}",
                    service_identity="cap-ai-intelligence",
                    delegated_actor=actor.subject,
                    correlation_id=actor.correlation_id,
                    agent_run_id=run_id,
                ),
            ),
            input_context=operational,
        )
        if self.grant_ttl <= timedelta(0):
            raise ValueError("RCA_GRANT_TTL_INVALID")
        grant = self.grant_broker.issue(
            policy_version=self.tool_policy_version,
            context=request.tool_context,
            expires_at=datetime.now(UTC) + self.grant_ttl,
        )
        with self.grant_broker.bind(grant):
            result = await self.caller.execute(
                request,
                retrieval_query=retrieval_query,
            )
        if (
            result.outcome is TerminalOutcome.COMPLETED
            and isinstance(result.output, Mapping)
            and result.output.get("contract_version") == "ai.root-cause-assessment.v2"
        ):
            return replace(
                result,
                output=seal_assessment_evidence_digests(result.output),
            )
        return result


__all__ = [
    "BoundRcaInvocationHandler",
    "OperationalContextSource",
    "RcaInvocationCaller",
]
