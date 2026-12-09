"""Fail-closed expiry, binding-freshness and replay checks for approval use.

This module is the semantic decision component only. The caller supplies the
approved risk-class expiry configuration, exact binding verifier and durable,
atomic nonce store used by the protected execution path.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol, cast


class ApprovalRiskClass(StrEnum):
    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"


class ApprovalFreshnessStatus(StrEnum):
    FRESH_AND_UNREPLAYED = "FRESH_AND_UNREPLAYED"
    REJECTED = "REJECTED"


class FreshnessFailureCode(StrEnum):
    EXPIRED = "APPROVAL_EXPIRED"
    ISSUED_IN_FUTURE = "APPROVAL_ISSUED_IN_FUTURE"
    INVALID_EXPIRY = "APPROVAL_EXPIRY_INVALID"
    EXCEEDS_POLICY = "APPROVAL_EXPIRY_EXCEEDS_POLICY"
    STALE_BINDING = "APPROVAL_BINDING_STALE"
    BINDING_UNVERIFIABLE = "APPROVAL_BINDING_UNVERIFIABLE"
    REPLAYED_NONCE = "APPROVAL_NONCE_REPLAYED"
    REPLAY_STORE_UNAVAILABLE = "APPROVAL_REPLAY_STORE_UNAVAILABLE"


_NONCE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")


def _aware(value_object: object, field: str) -> None:
    if (
        not isinstance(value_object, datetime)
        or value_object.tzinfo is None
        or value_object.utcoffset() is None
    ):
        raise ValueError(f"{field} must be timezone-aware")


def _nonblank(value: object, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonblank")


def _copy_policy(value: object) -> dict[object, object]:
    if not isinstance(value, Mapping):
        raise ValueError("max_validity_by_risk must be an explicit mapping")
    typed_mapping = cast(Mapping[object, object], value)
    copied: dict[object, object] = {}
    for key, item in typed_mapping.items():
        copied[key] = item
    return copied


def _is_risk_class(value: object) -> bool:
    return isinstance(value, ApprovalRiskClass)


def _is_positive_duration(value: object) -> bool:
    return isinstance(value, timedelta) and value > timedelta(0)


def _is_valid_nonce(value: object) -> bool:
    return isinstance(value, str) and bool(_NONCE_PATTERN.fullmatch(value))


def _is_result_status(value: object) -> bool:
    return isinstance(value, ApprovalFreshnessStatus)


@dataclass(frozen=True)
class ApprovalFreshnessPolicy:
    """Explicit maximum validity by risk class; there are deliberately no defaults."""

    max_validity_by_risk: Mapping[ApprovalRiskClass, timedelta]

    def __post_init__(self) -> None:
        values = _copy_policy(self.max_validity_by_risk)
        if set(values) != set(ApprovalRiskClass):
            raise ValueError("expiry policy must define every risk class exactly once")
        for risk_class, maximum in values.items():
            if not _is_risk_class(risk_class):
                raise ValueError("expiry policy keys must be canonical risk classes")
            if not _is_positive_duration(maximum):
                raise ValueError("each risk class needs a positive maximum validity")
        object.__setattr__(self, "max_validity_by_risk", MappingProxyType(values))


@dataclass(frozen=True)
class ApprovalFreshnessRequest:
    """Bound approval metadata needed immediately before protected execution."""

    approval_id: str
    nonce: str = field(repr=False)
    risk_class: ApprovalRiskClass
    issued_at: datetime
    expires_at: datetime
    binding: object = field(repr=False)

    def __post_init__(self) -> None:
        _nonblank(self.approval_id, "approval_id")
        if not _is_valid_nonce(self.nonce):
            raise ValueError("nonce must be a 256-bit URL-safe token")
        if not _is_risk_class(self.risk_class):
            raise ValueError("risk_class must be a canonical approval risk class")
        _aware(self.issued_at, "issued_at")
        _aware(self.expires_at, "expires_at")


@dataclass(frozen=True)
class ApprovalFreshnessResult:
    approval_id: str
    status: ApprovalFreshnessStatus
    failure_code: FreshnessFailureCode | None
    checked_at: datetime
    nonce_sha256: str

    def __post_init__(self) -> None:
        _nonblank(self.approval_id, "approval_id")
        if not _is_result_status(self.status):
            raise ValueError("status must be canonical")
        if self.status is ApprovalFreshnessStatus.FRESH_AND_UNREPLAYED:
            if self.failure_code is not None:
                raise ValueError("fresh result cannot have a failure code")
        elif not isinstance(self.failure_code, FreshnessFailureCode):
            raise ValueError("rejected result requires a canonical failure code")
        _aware(self.checked_at, "checked_at")
        if not re.fullmatch(r"[0-9a-f]{64}", self.nonce_sha256):
            raise ValueError("nonce_sha256 must be a lowercase SHA-256 digest")


class NonceReplayStore(Protocol):
    """Durable store contract: atomically consume a nonce digest exactly once."""

    def consume_once(
        self, *, nonce_sha256: str, approval_id: str, consumed_at: datetime
    ) -> bool:
        """Return true only when this digest was newly reserved for this approval."""
        ...


BindingVerifier = Callable[[object, object], bool]


def new_approval_nonce() -> str:
    """Create an unguessable 256-bit nonce; callers persist only its digest."""

    return secrets.token_urlsafe(32)


def verify_for_execution(
    request: ApprovalFreshnessRequest,
    *,
    policy: ApprovalFreshnessPolicy,
    now: datetime,
    current_binding: object,
    binding_is_current: BindingVerifier,
    replay_store: NonceReplayStore,
) -> ApprovalFreshnessResult:
    """Return a value-free decision; rejection never reaches execution.

    The binding verifier must compare the exact proposal/plan/action/world/revision
    binding established when approval was granted with the current execution input.
    The replay store must provide a durable atomic reservation. A store outage or
    unverifiable binding rejects. A passing result is only this freshness gate; it
    does not replace identity, policy, authorization or effect verification.
    """

    _aware(now, "now")
    if not callable(binding_is_current):
        raise ValueError("an exact binding verifier is required")
    if not callable(getattr(replay_store, "consume_once", None)):
        # Method presence does not prove the store's atomicity or durability; those
        # are deployment obligations validated by integration tests.
        raise ValueError("a nonce replay store is required")
    nonce_digest = hashlib.sha256(request.nonce.encode("ascii")).hexdigest()

    def rejected(code: FreshnessFailureCode) -> ApprovalFreshnessResult:
        return ApprovalFreshnessResult(
            approval_id=request.approval_id,
            status=ApprovalFreshnessStatus.REJECTED,
            failure_code=code,
            checked_at=now,
            nonce_sha256=nonce_digest,
        )

    if request.expires_at <= request.issued_at:
        return rejected(FreshnessFailureCode.INVALID_EXPIRY)
    if request.issued_at > now:
        return rejected(FreshnessFailureCode.ISSUED_IN_FUTURE)
    if now >= request.expires_at:
        return rejected(FreshnessFailureCode.EXPIRED)
    maximum = policy.max_validity_by_risk[request.risk_class]
    try:
        policy_deadline = request.issued_at + maximum
    except OverflowError:
        return rejected(FreshnessFailureCode.EXCEEDS_POLICY)
    if request.expires_at > policy_deadline:
        return rejected(FreshnessFailureCode.EXCEEDS_POLICY)

    try:
        current = binding_is_current(request.binding, current_binding)
    except Exception:
        return rejected(FreshnessFailureCode.BINDING_UNVERIFIABLE)
    if current is not True:
        return rejected(FreshnessFailureCode.STALE_BINDING)

    try:
        consumed = replay_store.consume_once(
            nonce_sha256=nonce_digest,
            approval_id=request.approval_id,
            consumed_at=now,
        )
    except Exception:
        return rejected(FreshnessFailureCode.REPLAY_STORE_UNAVAILABLE)
    if consumed is not True:
        return rejected(FreshnessFailureCode.REPLAYED_NONCE)

    return ApprovalFreshnessResult(
        approval_id=request.approval_id,
        status=ApprovalFreshnessStatus.FRESH_AND_UNREPLAYED,
        failure_code=None,
        checked_at=now,
        nonce_sha256=nonce_digest,
    )
