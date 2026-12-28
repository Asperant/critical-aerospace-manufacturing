"""Provider-neutral invocation boundary with bounded execution and egress audit."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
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
    timeout_seconds: float
    estimated_tokens: int | None = None

    def __post_init__(self) -> None:
        try:
            UUID(self.agent_run_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("agent_run_id must be a UUID") from None
        if not isinstance(self.task_type, str) or not self.task_type.strip():
            raise ValueError("task_type must be nonblank")
        if not isinstance(self.payload, OutboundPayload):
            raise ValueError("payload must be a validated OutboundPayload")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, int | float)
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be a finite positive budget")
        if self.estimated_tokens is not None and (
            isinstance(self.estimated_tokens, bool)
            or not isinstance(self.estimated_tokens, int)
            or self.estimated_tokens < 0
        ):
            raise ValueError("estimated_tokens must be a non-negative integer")


@dataclass(frozen=True)
class AuthorizedProviderRequest:
    """Exact audited JSON bytes; adapters cannot substitute an unaudited body."""

    agent_run_id: str
    task_type: str
    behavior_bundle_version: str
    payload_json: bytes
    payload_sha256: str


@dataclass(frozen=True)
class ProviderUsage:
    """Usage facts reported by the trusted provider transport adapter."""

    input_tokens: int
    output_tokens: int
    cost: Decimal

    def __post_init__(self) -> None:
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0
            for value in (self.input_tokens, self.output_tokens)
        ):
            raise ValueError("provider token usage must be non-negative integers")
        if (
            not isinstance(self.cost, Decimal)
            or not self.cost.is_finite()
            or self.cost < 0
        ):
            raise ValueError("provider cost must be a finite non-negative Decimal")


@dataclass(frozen=True)
class ProviderResponse:
    provider_id: str
    model_id: str
    model_revision: str | None
    raw_output: str
    usage: ProviderUsage | None = None
    system_fingerprint: str | None = None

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
        if self.system_fingerprint is not None and (
            not isinstance(self.system_fingerprint, str)
            or not self.system_fingerprint.strip()
        ):
            raise ValueError("system_fingerprint must be nonblank when provided")
        if not isinstance(self.raw_output, str):
            raise ValueError("raw_output must be text")
        if self.usage is not None and not isinstance(self.usage, ProviderUsage):
            raise ValueError("usage must be trusted ProviderUsage metadata")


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
    usage: ProviderUsage | None
    egress_audit: EgressAuditRecord
    reported_system_fingerprint: str | None = None

    def __post_init__(self) -> None:
        try:
            UUID(self.agent_run_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("agent_run_id must be a UUID") from None
        if self.behavior_bundle.provider != self.requested_provider:
            raise ValueError("requested provider differs from behavior bundle")
        if self.behavior_bundle_version != self.behavior_bundle.version:
            raise ValueError("behavior bundle version does not match its contents")
        if self.reported_provider_id != self.requested_provider.provider_id:
            raise ValueError("reported provider differs from requested identity")
        if self.reported_model_id != self.requested_provider.model_id:
            raise ValueError("reported model differs from requested identity")
        if (
            self.requested_provider.model_revision is not None
            and self.reported_model_revision != self.requested_provider.model_revision
        ):
            raise ValueError("reported model revision differs from requested identity")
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
        if self.usage is not None and not isinstance(self.usage, ProviderUsage):
            raise ValueError("provider invocation usage is invalid")
        if self.egress_audit.decision is not EgressDecision.ALLOW:
            raise ValueError("provider invocation requires an allowed egress audit")
        _aware_timestamp(self.started_at, "started_at")
        _aware_timestamp(self.completed_at, "completed_at")
        if self.completed_at < self.started_at:
            raise ValueError("completed_at cannot precede started_at")


class ProviderFailureCode(StrEnum):
    TIMEOUT = "PROVIDER_TIMEOUT"
    FAILED = "PROVIDER_FAILURE"
    INVALID_RESPONSE = "PROVIDER_INVALID_RESPONSE"
    IDENTITY_MISMATCH = "PROVIDER_IDENTITY_MISMATCH"
    QUOTA_EXCEEDED = "PROVIDER_QUOTA_EXCEEDED"


class ProviderQuotaGuard(Protocol):
    """Atomic pre-request reservation and post-response usage reconciliation."""

    def reserve(self, estimated_tokens: int) -> object: ...

    def reconcile(self, reservation: object, actual_tokens: int) -> None: ...

    def release(self, reservation: object) -> None: ...


@dataclass(frozen=True)
class ProviderInvocationFailure:
    agent_run_id: str
    task_type: str
    behavior_bundle_version: str
    requested_provider: ProviderIdentity
    started_at: datetime
    failed_at: datetime
    request_sha256: str
    egress_audit: EgressAuditRecord
    code: ProviderFailureCode
    retry_after_seconds: float | None = None

    def __post_init__(self) -> None:
        try:
            UUID(self.agent_run_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("agent_run_id must be a UUID") from None
        if not isinstance(self.task_type, str) or not self.task_type.strip():
            raise ValueError("task_type must be nonblank")
        if (
            not isinstance(self.behavior_bundle_version, str)
            or not self.behavior_bundle_version.strip()
        ):
            raise ValueError("behavior_bundle_version must be nonblank")
        if not isinstance(self.requested_provider, ProviderIdentity):
            raise ValueError("requested provider identity is required")
        if not isinstance(self.code, ProviderFailureCode):
            raise ValueError("code must be a canonical ProviderFailureCode")
        if self.egress_audit.agent_run_id != self.agent_run_id:
            raise ValueError("egress audit is bound to a different AgentRun")
        if self.egress_audit.task_type != self.task_type:
            raise ValueError("egress audit is bound to a different task type")
        if self.egress_audit.behavior_bundle_version != self.behavior_bundle_version:
            raise ValueError("egress audit is bound to a different behavior bundle")
        if self.egress_audit.payload_sha256 != self.request_sha256:
            raise ValueError("egress audit payload digest does not match request")
        if (
            self.egress_audit.provider_id != self.requested_provider.provider_id
            or self.egress_audit.model_id != self.requested_provider.model_id
            or self.egress_audit.provider_mode is not self.requested_provider.mode
        ):
            raise ValueError("egress audit provider binding does not match request")
        if self.egress_audit.decision is not EgressDecision.ALLOW:
            raise ValueError("provider failure requires an allowed egress audit")
        _aware_timestamp(self.started_at, "started_at")
        _aware_timestamp(self.failed_at, "failed_at")
        if self.failed_at < self.started_at:
            raise ValueError("failed_at cannot precede started_at")


class ProviderExecutionError(Exception):
    """Sanitized provider failure with a durable, payload-free failure record."""

    def __init__(self, failure: ProviderInvocationFailure) -> None:
        self.failure = failure
        super().__init__(failure.code.value)


class ProviderQuotaError(ProviderExecutionError):
    """Upstream 429 or local quota guard rejection with retry metadata."""


class ProviderTransientError(ProviderExecutionError):
    """Transient upstream 5xx/timeout/transport failure safe for bounded retry."""


class ProviderBindingError(Exception):
    """A provider cannot be used with the requested behavior identity."""


class ProviderGateway:
    """Audits every model-bound request before a bounded injected adapter call."""

    def __init__(
        self,
        auditor: EgressAuditor,
        audit_sink: Callable[[EgressAuditRecord], None],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        quota_guard: ProviderQuotaGuard | None = None,
    ) -> None:
        if not callable(audit_sink):
            raise ValueError("an egress audit sink is required")
        self._auditor = auditor
        self._audit_sink = audit_sink
        self._clock = clock
        self._quota_guard = quota_guard

    def _failure(
        self,
        *,
        code: ProviderFailureCode,
        request: ProviderCallRequest,
        behavior_bundle: AIBehaviorBundle,
        identity: ProviderIdentity,
        audit: EgressAuditRecord,
        started_at: datetime,
        retry_after_seconds: float | None = None,
    ) -> ProviderExecutionError:
        failed_at = self._clock()
        _aware_timestamp(failed_at, "provider failure clock")
        failure = ProviderInvocationFailure(
            agent_run_id=request.agent_run_id,
            task_type=request.task_type,
            behavior_bundle_version=behavior_bundle.version,
            requested_provider=identity,
            started_at=started_at,
            failed_at=failed_at,
            request_sha256=request.payload.digest,
            egress_audit=audit,
            code=code,
            retry_after_seconds=retry_after_seconds,
        )
        if code is ProviderFailureCode.QUOTA_EXCEEDED:
            return ProviderQuotaError(failure)
        return ProviderExecutionError(failure)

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

        authorized = AuthorizedProviderRequest(
            agent_run_id=request.agent_run_id,
            task_type=request.task_type,
            behavior_bundle_version=behavior_bundle.version,
            payload_json=request.payload.body_json,
            payload_sha256=request.payload.digest,
        )
        started_at = self._clock()
        _aware_timestamp(started_at, "provider clock")
        reserved_tokens = (
            request.estimated_tokens
            if request.estimated_tokens is not None
            else max(1, math.ceil(len(request.payload.body_json) / 4))
        )
        reservation: object | None = None
        if self._quota_guard is not None:
            try:
                reservation = self._quota_guard.reserve(reserved_tokens)
            except Exception:
                raise self._failure(
                    code=ProviderFailureCode.QUOTA_EXCEEDED,
                    request=request,
                    behavior_bundle=behavior_bundle,
                    identity=identity,
                    audit=audit,
                    started_at=started_at,
                ) from None

        provider_task = asyncio.create_task(provider.complete(authorized))
        try:
            completed, _pending = await asyncio.wait(
                (provider_task,), timeout=request.timeout_seconds
            )
        except asyncio.CancelledError:
            provider_task.cancel()
            await asyncio.gather(provider_task, return_exceptions=True)
            if self._quota_guard is not None and reservation is not None:
                self._quota_guard.release(reservation)
            raise
        if not completed:
            provider_task.cancel()
            await asyncio.gather(provider_task, return_exceptions=True)
            if self._quota_guard is not None and reservation is not None:
                self._quota_guard.release(reservation)
            raise self._failure(
                code=ProviderFailureCode.TIMEOUT,
                request=request,
                behavior_bundle=behavior_bundle,
                identity=identity,
                audit=audit,
                started_at=started_at,
            ) from None
        try:
            response = provider_task.result()
        except asyncio.CancelledError:
            if self._quota_guard is not None and reservation is not None:
                self._quota_guard.release(reservation)
            raise self._failure(
                code=ProviderFailureCode.FAILED,
                request=request,
                behavior_bundle=behavior_bundle,
                identity=identity,
                audit=audit,
                started_at=started_at,
            ) from None
        except Exception as error:
            if self._quota_guard is not None and reservation is not None:
                self._quota_guard.release(reservation)
            if getattr(error, "code", None) == "PROVIDER_RATE_LIMITED":
                raw_retry = getattr(error, "retry_after_seconds", None)
                retry_after = (
                    float(raw_retry)
                    if isinstance(raw_retry, int | float) and raw_retry >= 0
                    else None
                )
                recorder = getattr(self._quota_guard, "record_rate_limit", None)
                if callable(recorder):
                    recorder(retry_after)
                raise self._failure(
                    code=ProviderFailureCode.QUOTA_EXCEEDED,
                    request=request,
                    behavior_bundle=behavior_bundle,
                    identity=identity,
                    audit=audit,
                    started_at=started_at,
                    retry_after_seconds=retry_after,
                ) from None
            if getattr(error, "transient", False) is True:
                raw_retry = getattr(error, "retry_after_seconds", None)
                retry_after = (
                    float(raw_retry)
                    if isinstance(raw_retry, int | float) and raw_retry >= 0
                    else None
                )
                transient_code = (
                    ProviderFailureCode.TIMEOUT
                    if getattr(error, "code", None) == "PROVIDER_TIMEOUT"
                    else ProviderFailureCode.FAILED
                )
                failure = ProviderInvocationFailure(
                    agent_run_id=request.agent_run_id,
                    task_type=request.task_type,
                    behavior_bundle_version=behavior_bundle.version,
                    requested_provider=identity,
                    started_at=started_at,
                    failed_at=self._clock(),
                    request_sha256=request.payload.digest,
                    egress_audit=audit,
                    code=transient_code,
                    retry_after_seconds=retry_after,
                )
                raise ProviderTransientError(failure) from None
            # Adapter details can contain response or credential data; expose only a
            # stable code and bound failure context to the caller-owned recorder.
            raise self._failure(
                code=ProviderFailureCode.FAILED,
                request=request,
                behavior_bundle=behavior_bundle,
                identity=identity,
                audit=audit,
                started_at=started_at,
            ) from None

        completed_at = self._clock()
        _aware_timestamp(completed_at, "provider clock")
        if not isinstance(response, ProviderResponse):
            if self._quota_guard is not None and reservation is not None:
                self._quota_guard.release(reservation)
            raise self._failure(
                code=ProviderFailureCode.INVALID_RESPONSE,
                request=request,
                behavior_bundle=behavior_bundle,
                identity=identity,
                audit=audit,
                started_at=started_at,
            ) from None
        if self._quota_guard is not None and reservation is not None:
            actual_tokens = (
                response.usage.input_tokens + response.usage.output_tokens
                if response.usage is not None
                else reserved_tokens
            )
            self._quota_guard.reconcile(reservation, actual_tokens)
        if (
            response.provider_id != identity.provider_id
            or response.model_id != identity.model_id
            or (
                identity.model_revision is not None
                and response.model_revision != identity.model_revision
            )
        ):
            raise self._failure(
                code=ProviderFailureCode.IDENTITY_MISMATCH,
                request=request,
                behavior_bundle=behavior_bundle,
                identity=identity,
                audit=audit,
                started_at=started_at,
            ) from None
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
            usage=response.usage,
            egress_audit=audit,
            reported_system_fingerprint=response.system_fingerprint,
        )
