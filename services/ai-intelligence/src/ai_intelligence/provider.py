"""Provider-neutral invocation boundary with mandatory egress audit."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from .behavior import AIBehaviorBundle, ProviderIdentity, ProviderMode
from .egress import (
    EgressAuditor,
    EgressAuditRecord,
    EgressDecision,
    EgressDenied,
    OutboundPayload,
)


def _aware_timestamp(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


@dataclass(frozen=True)
class ProviderCallRequest:
    agent_run_id: str
    task_type: str
    payload: OutboundPayload

    def __post_init__(self) -> None:
        try:
            UUID(self.agent_run_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("agent_run_id must be a UUID") from None
        if not isinstance(self.task_type, str) or not self.task_type.strip():
            raise ValueError("task_type must be nonblank")
        if not isinstance(self.payload, OutboundPayload):
            raise ValueError("payload must be a validated OutboundPayload")


@dataclass(frozen=True)
class AuthorizedProviderRequest:
    """Exact audited JSON bytes; adapters cannot substitute an unaudited body."""

    agent_run_id: str
    task_type: str
    behavior_bundle_version: str
    payload_json: bytes
    payload_sha256: str


@dataclass(frozen=True)
class ProviderResponse:
    provider_id: str
    model_id: str
    model_revision: str | None
    raw_output: str

    def __post_init__(self) -> None:
        for field, value in (
            ("provider_id", self.provider_id),
            ("model_id", self.model_id),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be nonblank")
        if self.model_revision is not None and (
            not isinstance(self.model_revision, str) or not self.model_revision.strip()
        ):
            raise ValueError("model_revision must be nonblank when provided")
        if not isinstance(self.raw_output, str):
            raise ValueError("raw_output must be text")


class LLMProvider(Protocol):
    """Injected provider adapter; provider SDKs remain outside this package."""

    @property
    def identity(self) -> ProviderIdentity: ...

    async def complete(
        self, request: AuthorizedProviderRequest
    ) -> ProviderResponse: ...


@dataclass(frozen=True)
class ProviderInvocation:
    agent_run_id: str
    task_type: str
    behavior_bundle: AIBehaviorBundle
    behavior_bundle_version: str
    requested_provider: ProviderIdentity
    reported_provider_id: str
    reported_model_id: str
    reported_model_revision: str | None
    started_at: datetime
    completed_at: datetime
    request_sha256: str
    raw_output: str
    egress_audit: EgressAuditRecord

    def __post_init__(self) -> None:
        try:
            UUID(self.agent_run_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("agent_run_id must be a UUID") from None
        if self.behavior_bundle.provider != self.requested_provider:
            raise ValueError("requested provider differs from behavior bundle")
        if self.behavior_bundle_version != self.behavior_bundle.version:
            raise ValueError("behavior bundle version does not match its contents")
        if self.egress_audit.agent_run_id != self.agent_run_id:
            raise ValueError("egress audit is bound to a different AgentRun")
        if self.egress_audit.task_type != self.task_type:
            raise ValueError("egress audit is bound to a different task type")
        if self.egress_audit.behavior_bundle_version != self.behavior_bundle_version:
            raise ValueError("egress audit is bound to a different behavior bundle")
        if (
            self.egress_audit.provider_id != self.requested_provider.provider_id
            or self.egress_audit.model_id != self.requested_provider.model_id
            or self.egress_audit.provider_mode is not self.requested_provider.mode
        ):
            raise ValueError("egress audit provider binding does not match request")
        if self.egress_audit.payload_sha256 != self.request_sha256:
            raise ValueError("egress audit payload digest does not match request")
        if self.egress_audit.decision is not EgressDecision.ALLOW:
            raise ValueError("provider invocation requires an allowed egress audit")
        _aware_timestamp(self.started_at, "started_at")
        _aware_timestamp(self.completed_at, "completed_at")
        if self.completed_at < self.started_at:
            raise ValueError("completed_at cannot precede started_at")


class ProviderBindingError(Exception):
    """A provider cannot be used with the requested behavior identity."""


class ProviderGateway:
    """Audits every model-bound request before calling an injected adapter."""

    def __init__(
        self,
        auditor: EgressAuditor,
        audit_sink: Callable[[EgressAuditRecord], None],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not callable(audit_sink):
            raise ValueError("an egress audit sink is required")
        self._auditor = auditor
        self._audit_sink = audit_sink
        self._clock = clock

    async def invoke(
        self,
        request: ProviderCallRequest,
        behavior_bundle: AIBehaviorBundle,
        provider: LLMProvider,
    ) -> ProviderInvocation:
        identity = provider.identity
        if behavior_bundle.provider != identity:
            raise ProviderBindingError(
                "provider identity does not match behavior bundle"
            )
        if identity.mode is ProviderMode.DETERMINISTIC:
            raise ProviderBindingError("deterministic baseline is not an LLM provider")

        audit = self._auditor.audit(
            agent_run_id=request.agent_run_id,
            task_type=request.task_type,
            behavior_bundle_version=behavior_bundle.version,
            provider_id=identity.provider_id,
            model_id=identity.model_id,
            provider_mode=identity.mode,
            payload=request.payload,
        )
        self._audit_sink(audit)
        if audit.decision is not EgressDecision.ALLOW:
            raise EgressDenied(audit)

        started_at = self._clock()
        _aware_timestamp(started_at, "provider clock")
        authorized = AuthorizedProviderRequest(
            agent_run_id=request.agent_run_id,
            task_type=request.task_type,
            behavior_bundle_version=behavior_bundle.version,
            payload_json=request.payload.body_json,
            payload_sha256=request.payload.digest,
        )
        response = await provider.complete(authorized)
        completed_at = self._clock()
        _aware_timestamp(completed_at, "provider clock")
        if not isinstance(response, ProviderResponse):
            raise TypeError("provider must return a typed ProviderResponse")
        return ProviderInvocation(
            agent_run_id=request.agent_run_id,
            task_type=request.task_type,
            behavior_bundle=behavior_bundle,
            behavior_bundle_version=behavior_bundle.version,
            requested_provider=identity,
            reported_provider_id=response.provider_id,
            reported_model_id=response.model_id,
            reported_model_revision=response.model_revision,
            started_at=started_at,
            completed_at=completed_at,
            request_sha256=request.payload.digest,
            raw_output=response.raw_output,
            egress_audit=audit,
        )
