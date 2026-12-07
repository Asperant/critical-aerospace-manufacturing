"""Immutable, value-checked approval and protected-action audit records."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TypeAlias, cast

JsonValue: TypeAlias = (
    None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class ApprovalRecordError(ValueError):
    """A record cannot safely represent a canonical approval/audit fact."""


class ActorType(StrEnum):
    HUMAN = "HUMAN"
    SERVICE = "SERVICE"


class ApprovalDecision(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    REQUEST_ALTERNATIVE = "REQUEST_ALTERNATIVE"


class ActionOutcome(StrEnum):
    NOT_EXECUTED = "NOT_EXECUTED"
    COMMAND_ISSUED = "COMMAND_ISSUED"
    EFFECT_OBSERVED = "EFFECT_OBSERVED"
    EFFECT_VERIFIED = "EFFECT_VERIFIED"
    EFFECT_FAILED = "EFFECT_FAILED"


def _nonblank(value: object, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ApprovalRecordError(f"{field} must be a nonblank string")


def _optional_nonblank(value: str | None, field: str) -> None:
    if value is not None:
        _nonblank(value, field)


def _expect(value: object, expected: type[object], field: str) -> None:
    if not isinstance(value, expected):
        raise ApprovalRecordError(f"{field} has an invalid type")


def _aware(value: object, field: str) -> None:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ApprovalRecordError(f"{field} must include a timezone")


def _validate_json(value: object, path: str = "binding") -> None:
    if value is None or isinstance(value, str | bool | int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ApprovalRecordError(f"{path} contains a non-finite number")
        return
    if isinstance(value, list):
        for index, item in enumerate(cast(list[object], value)):
            _validate_json(item, f"{path}[{index}]")
        return
    if isinstance(value, Mapping):
        for key, item in cast(Mapping[object, object], value).items():
            if not isinstance(key, str):
                raise ApprovalRecordError(f"{path} keys must be strings")
            _validate_json(item, f"{path}.{key}")
        return
    raise ApprovalRecordError(f"{path} contains a value that is not JSON")


def _check_binding_reference(
    binding: Mapping[str, object],
    field_names: tuple[str, ...],
    expected: str,
    label: str,
    *,
    digest: bool = False,
) -> None:
    for field_name in field_names:
        if field_name not in binding:
            continue
        value = binding[field_name]
        if not isinstance(value, str) or not value.strip():
            raise ApprovalRecordError(f"revision binding {label} is invalid")
        normalized = value.removeprefix("sha256:") if digest else value
        if digest and not _SHA256.fullmatch(normalized):
            raise ApprovalRecordError(f"revision binding {label} is invalid")
        if normalized != expected:
            raise ApprovalRecordError(
                f"record {label} differs from its exact revision binding"
            )


def _canonical_object(value: Mapping[str, object]) -> str:
    if not value:
        raise ApprovalRecordError("revision binding must be a non-empty object")
    _validate_json(value)
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        decoded: object = json.loads(encoded)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ApprovalRecordError("revision binding is not valid JSON") from exc
    if not isinstance(decoded, dict):
        raise ApprovalRecordError("revision binding must encode a JSON object")
    return encoded


@dataclass(frozen=True, slots=True)
class RevisionBindingSnapshot:
    """Preserve exact binding content as canonical JSON plus a content digest."""

    canonical_json: str
    sha256: str

    def __post_init__(self) -> None:
        _nonblank(self.canonical_json, "binding canonical_json")
        try:
            value: object = json.loads(self.canonical_json)
        except json.JSONDecodeError as exc:
            raise ApprovalRecordError("binding canonical_json is invalid") from exc
        if not isinstance(value, dict) or not value:
            raise ApprovalRecordError(
                "binding canonical_json must be a non-empty object"
            )
        _validate_json(cast(object, value))
        if _canonical_object(cast(Mapping[str, object], value)) != self.canonical_json:
            raise ApprovalRecordError("binding JSON must use canonical encoding")
        if not _SHA256.fullmatch(self.sha256):
            raise ApprovalRecordError("binding sha256 must be lowercase hexadecimal")
        expected = hashlib.sha256(self.canonical_json.encode("utf-8")).hexdigest()
        if self.sha256 != expected:
            raise ApprovalRecordError("binding digest does not match its content")

    @classmethod
    def capture(cls, value: Mapping[str, object]) -> RevisionBindingSnapshot:
        encoded = _canonical_object(value)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        return cls(canonical_json=encoded, sha256=digest)

    def as_object(self) -> dict[str, JsonValue]:
        """Return a fresh decoded copy; callers cannot mutate the stored snapshot."""
        value: object = json.loads(self.canonical_json)
        if not isinstance(value, dict):
            raise ApprovalRecordError("binding snapshot is not a JSON object")
        return cast(dict[str, JsonValue], value)


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Identity and authority metadata resolved by the trusted application boundary."""

    principal_id: str
    actor_type: ActorType
    role: str
    authority_level: str

    def __post_init__(self) -> None:
        _nonblank(self.principal_id, "actor principal_id")
        _nonblank(self.role, "actor role")
        _nonblank(self.authority_level, "actor authority_level")
        _expect(self.actor_type, ActorType, "actor_type")


@dataclass(frozen=True, slots=True)
class SubjectReference:
    """Opaque subject identity retained with an approval decision."""

    kind: str
    subject_id: str

    def __post_init__(self) -> None:
        _nonblank(self.kind, "subject kind")
        _nonblank(self.subject_id, "subject_id")


@dataclass(frozen=True, slots=True)
class ApprovalRecord:
    """One immutable approval decision and its proposal-to-effect audit links.

    A separate record is written for each decision, so dual approvals remain
    individually attributable. This model records the policy result; it does not
    authenticate the actor, authorize the action, or verify the operational effect.
    """

    approval_record_id: str
    approval_request_id: str
    action_class: str
    subject: SubjectReference
    proposal_ref: str
    plan_ref: str | None
    plan_sha256: str | None
    decision: ApprovalDecision
    decision_reason: str
    actor: ActorContext
    policy_ref: str
    policy_version: str
    policy_result: str
    revision_binding: RevisionBindingSnapshot
    world_id: str
    environment_id: str
    proposed_at: datetime
    decided_at: datetime
    action_outcome: ActionOutcome = ActionOutcome.NOT_EXECUTED
    command_ref: str | None = None
    command_version: str | None = None
    command_sha256: str | None = None
    executed_at: datetime | None = None
    effect_ref: str | None = None
    effect_at: datetime | None = None
    verification_ref: str | None = None
    verified_at: datetime | None = None

    def __post_init__(self) -> None:
        required = (
            (self.approval_record_id, "approval_record_id"),
            (self.approval_request_id, "approval_request_id"),
            (self.action_class, "action_class"),
            (self.proposal_ref, "proposal_ref"),
            (self.decision_reason, "decision_reason"),
            (self.policy_ref, "policy_ref"),
            (self.policy_version, "policy_version"),
            (self.policy_result, "policy_result"),
            (self.world_id, "world_id"),
            (self.environment_id, "environment_id"),
        )
        for value, field_name in required:
            _nonblank(value, field_name)
        for value, field_name in (
            (self.plan_ref, "plan_ref"),
            (self.command_ref, "command_ref"),
            (self.command_version, "command_version"),
            (self.effect_ref, "effect_ref"),
            (self.verification_ref, "verification_ref"),
        ):
            _optional_nonblank(value, field_name)
        _expect(self.subject, SubjectReference, "subject")
        _expect(self.actor, ActorContext, "actor")
        _expect(self.revision_binding, RevisionBindingSnapshot, "revision_binding")
        _expect(self.decision, ApprovalDecision, "decision")
        _expect(self.action_outcome, ActionOutcome, "action_outcome")
        _aware(self.proposed_at, "proposed_at")
        _aware(self.decided_at, "decided_at")
        if self.decided_at < self.proposed_at:
            raise ApprovalRecordError("decision timestamp precedes proposal timestamp")
        binding = self.revision_binding.as_object()
        if binding.get("world_id") != self.world_id:
            raise ApprovalRecordError("record WorldID differs from its exact binding")
        _check_binding_reference(
            binding,
            ("proposal_id", "action_proposal_id"),
            self.proposal_ref,
            "proposal reference",
        )
        if self.plan_ref is not None:
            _check_binding_reference(
                binding,
                ("recovery_plan_id", "plan_id"),
                self.plan_ref,
                "plan reference",
            )
            if self.plan_sha256 is not None:
                _check_binding_reference(
                    binding,
                    ("content_digest", "plan_sha256", "recovery_plan_content_digest"),
                    self.plan_sha256,
                    "plan digest",
                    digest=True,
                )
        base_revision = binding.get("base_revision")
        if not isinstance(base_revision, str) or not base_revision.strip():
            raise ApprovalRecordError("revision binding must preserve base_revision")

        if self.plan_ref is None:
            if self.plan_sha256 is not None:
                raise ApprovalRecordError("plan digest requires a plan reference")
        elif not _SHA256.fullmatch(self.plan_sha256 or ""):
            raise ApprovalRecordError(
                "plan reference requires a lowercase SHA-256 digest"
            )

        self._validate_execution_links()

    def _validate_execution_links(self) -> None:
        if (
            self.decision is not ApprovalDecision.APPROVED
            and self.action_outcome is not ActionOutcome.NOT_EXECUTED
        ):
            raise ApprovalRecordError(
                "non-approved decisions cannot have command effects"
            )
        if self.action_outcome is ActionOutcome.NOT_EXECUTED:
            if any(
                value is not None
                for value in (
                    self.command_ref,
                    self.command_version,
                    self.command_sha256,
                    self.executed_at,
                    self.effect_ref,
                    self.effect_at,
                    self.verification_ref,
                    self.verified_at,
                )
            ):
                raise ApprovalRecordError(
                    "not-executed record cannot carry effect links"
                )
            return

        if not self.command_ref or not self.command_version or not self.executed_at:
            raise ApprovalRecordError(
                "issued command requires identity, version and timestamp"
            )
        _aware(self.executed_at, "executed_at")
        if self.executed_at < self.decided_at:
            raise ApprovalRecordError("command timestamp precedes approval decision")
        if not _SHA256.fullmatch(self.command_sha256 or ""):
            raise ApprovalRecordError(
                "issued command requires a lowercase SHA-256 digest"
            )

        has_effect = self.action_outcome in {
            ActionOutcome.EFFECT_OBSERVED,
            ActionOutcome.EFFECT_VERIFIED,
            ActionOutcome.EFFECT_FAILED,
        }
        effect_values_complete = (
            self.effect_ref is not None and self.effect_at is not None
        )
        if (self.effect_ref is None) != (
            self.effect_at is None
        ) or has_effect != effect_values_complete:
            raise ApprovalRecordError(
                "effect state requires exactly one effect reference/time"
            )
        if self.effect_at is not None:
            _aware(self.effect_at, "effect_at")
            if self.effect_at < self.executed_at:
                raise ApprovalRecordError("effect timestamp precedes command timestamp")

        verified = self.action_outcome in {
            ActionOutcome.EFFECT_VERIFIED,
            ActionOutcome.EFFECT_FAILED,
        }
        verification_values_complete = (
            self.verification_ref is not None and self.verified_at is not None
        )
        if (self.verification_ref is None) != (
            self.verified_at is None
        ) or verified != verification_values_complete:
            raise ApprovalRecordError(
                "verified outcome requires verification reference/time"
            )
        if self.verified_at is not None:
            _aware(self.verified_at, "verified_at")
            if self.effect_at is None or self.verified_at < self.effect_at:
                raise ApprovalRecordError(
                    "verification timestamp precedes observed effect"
                )

    def payload(self) -> dict[str, object]:
        """Return the stable JSON payload persisted as the audit record."""
        return {
            "schema_version": "approval-record.v1",
            "approval_record_id": self.approval_record_id,
            "approval_request_id": self.approval_request_id,
            "action_class": self.action_class,
            "subject": {
                "kind": self.subject.kind,
                "subject_id": self.subject.subject_id,
            },
            "proposal_ref": self.proposal_ref,
            "plan_ref": self.plan_ref,
            "plan_sha256": self.plan_sha256,
            "decision": self.decision.value,
            "decision_reason": self.decision_reason,
            "actor": {
                "principal_id": self.actor.principal_id,
                "actor_type": self.actor.actor_type.value,
                "role": self.actor.role,
                "authority_level": self.actor.authority_level,
            },
            "policy": {
                "ref": self.policy_ref,
                "version": self.policy_version,
                "result": self.policy_result,
            },
            "revision_binding": {
                "canonical_json": self.revision_binding.canonical_json,
                "sha256": self.revision_binding.sha256,
            },
            "world_id": self.world_id,
            "environment_id": self.environment_id,
            "timestamps": {
                "proposed_at": self.proposed_at.isoformat(),
                "decided_at": self.decided_at.isoformat(),
                "executed_at": self.executed_at.isoformat()
                if self.executed_at
                else None,
                "effect_at": self.effect_at.isoformat() if self.effect_at else None,
                "verified_at": self.verified_at.isoformat()
                if self.verified_at
                else None,
            },
            "action_outcome": self.action_outcome.value,
            "command": {
                "ref": self.command_ref,
                "version": self.command_version,
                "sha256": self.command_sha256,
            },
            "effect_ref": self.effect_ref,
            "verification_ref": self.verification_ref,
        }

    def canonical_json(self) -> str:
        return json.dumps(
            self.payload(),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()
