"""WP-HITL-007 break-glass grants, audited uses and mandatory post-action review.

Break-glass is the Level 4 exceptional governance path (02 §HITL Level 4): human
only, never available to AI, bounded in time, target and action class, and it may
override soft policy only (normal approval quorum, soft governance gates, timing
constraints). Identity, audit, typed command schema, world isolation, target
existence, Core domain invariants, data-integrity checks and Oracle isolation are
never overridable, and a break-glass use is never a direct database mutation: the
authorized use still travels as a typed command that Core validates.

Every authorized use is itself the high-risk ``BREAK_GLASS_USED`` audit record:
:meth:`PostgresBreakGlassStore.authorize_use` writes it inside the caller's
transaction before returning, so there is no authorized use without its record.
Each use stays pending until a human post-action review is appended.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol, cast

from cap_approval_audit.records import ActorContext, ActorType, SubjectReference

LOG = logging.getLogger("cap.audit.break_glass")

BREAK_GLASS_DECISION = "BREAK_GLASS_ONLY"
BREAK_GLASS_AUTHORITY_LEVEL = "L4"
BREAK_GLASS_EVENT = "BREAK_GLASS_USED"

HARD_LIMITS = frozenset(
    {
        "IDENTITY",
        "AUDIT",
        "TYPED_COMMAND_SCHEMA",
        "WORLD_ISOLATION",
        "TARGET_EXISTENCE",
        "CORE_DOMAIN_INVARIANTS",
        "DATA_INTEGRITY",
        "ORACLE_ISOLATION",
    }
)
OVERRIDABLE = frozenset(
    {"APPROVAL_QUORUM", "SOFT_GOVERNANCE_GATE", "TIMING_CONSTRAINT"}
)
NEVER_BREAK_GLASS = frozenset({"DIRECT_DATABASE_MUTATION", "AI_BREAK_GLASS"})


class BreakGlassReason(StrEnum):
    HUMAN_ACTOR_REQUIRED = "HUMAN_ACTOR_REQUIRED"
    BREAK_GLASS_AUTHORITY_REQUIRED = "BREAK_GLASS_AUTHORITY_REQUIRED"
    NOT_BREAK_GLASS_ELIGIBLE = "NOT_BREAK_GLASS_ELIGIBLE"
    ACTION_NEVER_BREAK_GLASS = "ACTION_NEVER_BREAK_GLASS"
    HARD_LIMIT_NOT_OVERRIDABLE = "HARD_LIMIT_NOT_OVERRIDABLE"
    OVERRIDE_UNKNOWN = "OVERRIDE_UNKNOWN"
    OVERRIDE_REQUIRED = "OVERRIDE_REQUIRED"
    WINDOW_INVALID = "WINDOW_INVALID"
    WINDOW_TOO_LONG = "WINDOW_TOO_LONG"
    FIELD_REQUIRED = "FIELD_REQUIRED"
    GRANT_NOT_FOUND = "GRANT_NOT_FOUND"
    GRANT_CONFLICT = "GRANT_CONFLICT"
    ACTOR_MISMATCH = "ACTOR_MISMATCH"
    ACTION_MISMATCH = "ACTION_MISMATCH"
    TARGET_MISMATCH = "TARGET_MISMATCH"
    WORLD_MISMATCH = "WORLD_MISMATCH"
    GRANT_NOT_ACTIVE = "GRANT_NOT_ACTIVE"
    TYPED_COMMAND_REQUIRED = "TYPED_COMMAND_REQUIRED"
    USE_CONFLICT = "USE_CONFLICT"
    USE_NOT_FOUND = "USE_NOT_FOUND"
    REVIEW_CONFLICT = "REVIEW_CONFLICT"
    REVIEW_BEFORE_USE = "REVIEW_BEFORE_USE"
    CORRECTIVE_ACTION_REQUIRED = "CORRECTIVE_ACTION_REQUIRED"


class BreakGlassError(ValueError):
    """A break-glass grant, use or review was refused; nothing was authorized."""

    def __init__(self, reason: BreakGlassReason, detail: str = "") -> None:
        self.reason = reason
        super().__init__(f"{reason.value}: {detail}" if detail else reason.value)


def _require(condition: bool, reason: BreakGlassReason, detail: str = "") -> None:
    if not condition:
        raise BreakGlassError(reason, detail)


def _text(value: object, name: str) -> None:
    _require(
        isinstance(value, str) and bool(value.strip()),
        BreakGlassReason.FIELD_REQUIRED,
        name,
    )


def _aware(value: object, name: str) -> None:
    _require(
        isinstance(value, datetime) and value.utcoffset() is not None,
        BreakGlassReason.FIELD_REQUIRED,
        f"{name} must be timezone-aware",
    )


def _digest(document: dict[str, object]) -> tuple[str, str]:
    canonical = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return canonical, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _actor_document(actor: ActorContext) -> dict[str, object]:
    return {
        "principal_id": actor.principal_id,
        "actor_type": actor.actor_type.value,
        "role": actor.role,
        "authority_level": actor.authority_level,
    }


@dataclass(frozen=True, slots=True)
class BreakGlassGrant:
    """One human, time-, target- and action-class-limited exceptional override."""

    grant_id: str
    actor: ActorContext
    reason: str
    incident_ref: str
    action_class: str
    action_id: str
    target: SubjectReference
    world_id: str
    environment_id: str
    overrides: frozenset[str]
    policy_ref: str
    policy_version: str
    policy_decision: str
    granted_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        for name in (
            "grant_id",
            "reason",
            "incident_ref",
            "action_class",
            "action_id",
            "world_id",
            "environment_id",
            "policy_ref",
            "policy_version",
        ):
            _text(getattr(self, name), name)
        _require(
            self.actor.actor_type is ActorType.HUMAN,
            BreakGlassReason.HUMAN_ACTOR_REQUIRED,
            "AI and service principals can never use break-glass",
        )
        _require(
            self.actor.authority_level == BREAK_GLASS_AUTHORITY_LEVEL,
            BreakGlassReason.BREAK_GLASS_AUTHORITY_REQUIRED,
        )
        _require(
            self.action_class not in NEVER_BREAK_GLASS,
            BreakGlassReason.ACTION_NEVER_BREAK_GLASS,
            self.action_class,
        )
        # DENIED never implies break-glass eligibility; only an explicit
        # BREAK_GLASS_ONLY policy result does.
        _require(
            self.policy_decision == BREAK_GLASS_DECISION,
            BreakGlassReason.NOT_BREAK_GLASS_ELIGIBLE,
            self.policy_decision,
        )
        _require(
            isinstance(cast(object, self.overrides), frozenset),
            BreakGlassReason.OVERRIDE_REQUIRED,
        )
        _require(bool(self.overrides), BreakGlassReason.OVERRIDE_REQUIRED)
        hard = sorted(self.overrides & HARD_LIMITS)
        _require(not hard, BreakGlassReason.HARD_LIMIT_NOT_OVERRIDABLE, ",".join(hard))
        unknown = sorted(self.overrides - OVERRIDABLE)
        _require(not unknown, BreakGlassReason.OVERRIDE_UNKNOWN, ",".join(unknown))
        _aware(self.granted_at, "granted_at")
        _aware(self.expires_at, "expires_at")
        _require(self.expires_at > self.granted_at, BreakGlassReason.WINDOW_INVALID)

    def document(self) -> dict[str, object]:
        return {
            "schema_version": "break-glass-grant.v1",
            "grant_id": self.grant_id,
            "actor": _actor_document(self.actor),
            "reason": self.reason,
            "incident_ref": self.incident_ref,
            "action_class": self.action_class,
            "action_id": self.action_id,
            "target": {"kind": self.target.kind, "subject_id": self.target.subject_id},
            "world_id": self.world_id,
            "environment_id": self.environment_id,
            "overrides": sorted(self.overrides),
            "policy_ref": self.policy_ref,
            "policy_version": self.policy_version,
            "policy_decision": self.policy_decision,
            "granted_at": self.granted_at.isoformat(),
            "expires_at": self.expires_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class BreakGlassUse:
    """A request to exercise one grant through one typed command."""

    use_id: str
    grant_id: str
    actor_id: str
    action_id: str
    target: SubjectReference
    world_id: str
    command_ref: str
    command_schema: str
    used_at: datetime

    def __post_init__(self) -> None:
        for name in ("use_id", "grant_id", "actor_id", "action_id", "world_id"):
            _text(getattr(self, name), name)
        _require(
            isinstance(cast(object, self.command_ref), str)
            and bool(self.command_ref.strip())
            and isinstance(cast(object, self.command_schema), str)
            and bool(self.command_schema.strip()),
            BreakGlassReason.TYPED_COMMAND_REQUIRED,
            "break-glass is never a direct database mutation",
        )
        _aware(self.used_at, "used_at")


@dataclass(frozen=True, slots=True)
class BreakGlassUsedRecord:
    """The explicit high-risk audit record of one authorized use."""

    use: BreakGlassUse
    grant: BreakGlassGrant
    event_type: str = field(default=BREAK_GLASS_EVENT, init=False)
    severity: str = field(default="HIGH", init=False)

    def document(self) -> dict[str, object]:
        grant = self.grant
        return {
            "schema_version": "break-glass-used.v1",
            "event_type": self.event_type,
            "severity": self.severity,
            "use_id": self.use.use_id,
            "grant_id": grant.grant_id,
            "grant_sha256": _digest(grant.document())[1],
            "actor": _actor_document(grant.actor),
            "reason": grant.reason,
            "incident_ref": grant.incident_ref,
            "action_class": grant.action_class,
            "action_id": grant.action_id,
            "target": {
                "kind": grant.target.kind,
                "subject_id": grant.target.subject_id,
            },
            "scope": {
                "world_id": grant.world_id,
                "environment_id": grant.environment_id,
                "overrides": sorted(grant.overrides),
                "expires_at": grant.expires_at.isoformat(),
            },
            "command_ref": self.use.command_ref,
            "command_schema": self.use.command_schema,
            "used_at": self.use.used_at.isoformat(),
            "post_action_review": "REQUIRED",
        }


@dataclass(frozen=True, slots=True)
class BreakGlassReview:
    """Mandatory human post-action review of one break-glass use."""

    review_id: str
    use_id: str
    reviewer: ActorContext
    why_needed: str
    why_normal_path_failed: str
    what_applied: str
    impact: str
    corrective_action_required: bool
    corrective_action: str | None
    reviewed_at: datetime

    def __post_init__(self) -> None:
        for name in (
            "review_id",
            "use_id",
            "why_needed",
            "why_normal_path_failed",
            "what_applied",
            "impact",
        ):
            _text(getattr(self, name), name)
        _require(
            self.reviewer.actor_type is ActorType.HUMAN,
            BreakGlassReason.HUMAN_ACTOR_REQUIRED,
            "post-action review is human-only",
        )
        _require(
            type(self.corrective_action_required) is bool,
            BreakGlassReason.FIELD_REQUIRED,
            "corrective_action_required",
        )
        if self.corrective_action_required:
            _text(self.corrective_action, "corrective_action")
        else:
            _require(
                self.corrective_action is None,
                BreakGlassReason.CORRECTIVE_ACTION_REQUIRED,
                "corrective_action is only recorded when required",
            )
        _aware(self.reviewed_at, "reviewed_at")

    def document(self) -> dict[str, object]:
        return {
            "schema_version": "break-glass-review.v1",
            "review_id": self.review_id,
            "use_id": self.use_id,
            "reviewer": _actor_document(self.reviewer),
            "why_needed": self.why_needed,
            "why_normal_path_failed": self.why_normal_path_failed,
            "what_applied": self.what_applied,
            "impact": self.impact,
            "corrective_action_required": self.corrective_action_required,
            "corrective_action": self.corrective_action,
            "reviewed_at": self.reviewed_at.isoformat(),
        }


class BreakGlassCursor(Protocol):
    async def fetchone(self) -> Sequence[object] | None: ...
    async def fetchall(self) -> list[Sequence[object]]: ...


class BreakGlassConnection(Protocol):
    async def execute(
        self, query: str, params: Sequence[object] = ()
    ) -> BreakGlassCursor: ...


_GRANT_INSERT = """
INSERT INTO audit.break_glass_grants (
    grant_id, actor_id, actor_type, actor_role, authority_level, reason,
    incident_ref, action_class, action_id, target_kind, target_id, world_id,
    environment_id, overrides, policy_ref, policy_version, policy_decision,
    granted_at, expires_at, record_json, record_sha256
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
    %s::jsonb, %s
)
ON CONFLICT (grant_id) DO NOTHING
RETURNING grant_id
"""

_USE_INSERT = """
INSERT INTO audit.break_glass_uses (
    use_id, grant_id, actor_id, action_id, target_kind, target_id, world_id,
    event_type, severity, command_ref, command_schema, used_at, record_json,
    record_sha256
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s
)
ON CONFLICT (use_id) DO NOTHING
RETURNING use_id
"""

_REVIEW_INSERT = """
INSERT INTO audit.break_glass_reviews (
    review_id, use_id, reviewer_id, reviewer_type, corrective_action_required,
    reviewed_at, record_json, record_sha256
) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
ON CONFLICT (review_id) DO NOTHING
RETURNING review_id
"""


class PostgresBreakGlassStore:
    """Append-only break-glass persistence; the caller owns the transaction.

    ``max_duration`` is the deployment's break-glass window ceiling; there is
    no default, so an unconfigured deployment cannot open any grant.
    """

    def __init__(
        self, connection: BreakGlassConnection, *, max_duration: timedelta
    ) -> None:
        _require(
            isinstance(cast(object, max_duration), timedelta)
            and max_duration > timedelta(0),
            BreakGlassReason.WINDOW_TOO_LONG,
            "a positive max_duration is required",
        )
        self._connection = connection
        self._max_duration = max_duration

    async def record_grant(self, grant: BreakGlassGrant) -> str:
        _require(
            grant.expires_at - grant.granted_at <= self._max_duration,
            BreakGlassReason.WINDOW_TOO_LONG,
            f"window exceeds {self._max_duration}",
        )
        canonical, digest = _digest(grant.document())
        cursor = await self._connection.execute(
            _GRANT_INSERT,
            (
                grant.grant_id,
                grant.actor.principal_id,
                grant.actor.actor_type.value,
                grant.actor.role,
                grant.actor.authority_level,
                grant.reason,
                grant.incident_ref,
                grant.action_class,
                grant.action_id,
                grant.target.kind,
                grant.target.subject_id,
                grant.world_id,
                grant.environment_id,
                sorted(grant.overrides),
                grant.policy_ref,
                grant.policy_version,
                grant.policy_decision,
                grant.granted_at,
                grant.expires_at,
                canonical,
                digest,
            ),
        )
        if await cursor.fetchone() is None:
            await self._same_digest(
                "break_glass_grants",
                "grant_id",
                grant.grant_id,
                digest,
                BreakGlassReason.GRANT_CONFLICT,
            )
        return digest

    async def authorize_use(self, use: BreakGlassUse) -> BreakGlassUsedRecord:
        """Validate a use against its grant and append its BREAK_GLASS_USED record."""
        grant = await self._grant(use.grant_id)
        _require(
            use.actor_id == grant.actor.principal_id, BreakGlassReason.ACTOR_MISMATCH
        )
        _require(use.action_id == grant.action_id, BreakGlassReason.ACTION_MISMATCH)
        _require(use.target == grant.target, BreakGlassReason.TARGET_MISMATCH)
        _require(use.world_id == grant.world_id, BreakGlassReason.WORLD_MISMATCH)
        _require(
            grant.granted_at <= use.used_at < grant.expires_at,
            BreakGlassReason.GRANT_NOT_ACTIVE,
        )
        record = BreakGlassUsedRecord(use=use, grant=grant)
        canonical, digest = _digest(record.document())
        cursor = await self._connection.execute(
            _USE_INSERT,
            (
                use.use_id,
                use.grant_id,
                use.actor_id,
                use.action_id,
                use.target.kind,
                use.target.subject_id,
                use.world_id,
                record.event_type,
                record.severity,
                use.command_ref,
                use.command_schema,
                use.used_at,
                canonical,
                digest,
            ),
        )
        if await cursor.fetchone() is None:
            await self._same_digest(
                "break_glass_uses",
                "use_id",
                use.use_id,
                digest,
                BreakGlassReason.USE_CONFLICT,
            )
        LOG.warning(
            canonical
        )  # high-visibility alert; the audit row above is authoritative
        return record

    async def record_review(self, review: BreakGlassReview) -> str:
        row = await (
            await self._connection.execute(
                "SELECT used_at FROM audit.break_glass_uses WHERE use_id = %s",
                (review.use_id,),
            )
        ).fetchone()
        if row is None:
            raise BreakGlassError(BreakGlassReason.USE_NOT_FOUND, review.use_id)
        used_at: object = row[0]
        _require(
            isinstance(used_at, datetime) and review.reviewed_at >= used_at,
            BreakGlassReason.REVIEW_BEFORE_USE,
        )
        canonical, digest = _digest(review.document())
        cursor = await self._connection.execute(
            _REVIEW_INSERT,
            (
                review.review_id,
                review.use_id,
                review.reviewer.principal_id,
                review.reviewer.actor_type.value,
                review.corrective_action_required,
                review.reviewed_at,
                canonical,
                digest,
            ),
        )
        if await cursor.fetchone() is None:
            await self._same_digest(
                "break_glass_reviews",
                "review_id",
                review.review_id,
                digest,
                BreakGlassReason.REVIEW_CONFLICT,
            )
        return digest

    async def pending_reviews(self) -> tuple[str, ...]:
        """Uses that still lack their mandatory post-action review."""
        cursor = await self._connection.execute(
            "SELECT u.use_id FROM audit.break_glass_uses u "
            "LEFT JOIN audit.break_glass_reviews r ON r.use_id = u.use_id "
            "WHERE r.use_id IS NULL ORDER BY u.used_at, u.use_id",
        )
        return tuple(str(row[0]) for row in await cursor.fetchall())

    async def _grant(self, grant_id: str) -> BreakGlassGrant:
        row = await (
            await self._connection.execute(
                "SELECT record_json FROM audit.break_glass_grants WHERE grant_id = %s FOR SHARE",
                (grant_id,),
            )
        ).fetchone()
        if row is None:
            raise BreakGlassError(BreakGlassReason.GRANT_NOT_FOUND, grant_id)
        return grant_from_document(row[0])

    async def _same_digest(
        self, table: str, key: str, value: str, digest: str, reason: BreakGlassReason
    ) -> None:
        row = await (
            await self._connection.execute(
                f"SELECT record_sha256 FROM audit.{table} WHERE {key} = %s",  # noqa: S608 - fixed identifiers
                (value,),
            )
        ).fetchone()
        _require(row is not None and row[0] == digest, reason, value)


def _field(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    _require(
        isinstance(value, str), BreakGlassReason.GRANT_NOT_FOUND, f"record field {key}"
    )
    return cast(str, value)


def _section(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = data.get(key)
    _require(
        isinstance(value, Mapping),
        BreakGlassReason.GRANT_NOT_FOUND,
        f"record field {key}",
    )
    return cast(Mapping[str, object], value)


def grant_from_document(document: object) -> BreakGlassGrant:
    """Rebuild (and re-validate) a stored grant from its canonical record."""
    _require(
        isinstance(document, Mapping),
        BreakGlassReason.GRANT_NOT_FOUND,
        "record unreadable",
    )
    data = cast(Mapping[str, object], document)
    actor = _section(data, "actor")
    target = _section(data, "target")
    overrides = data.get("overrides")
    _require(
        isinstance(overrides, list)
        and all(isinstance(item, str) for item in cast(list[object], overrides)),
        BreakGlassReason.GRANT_NOT_FOUND,
        "record field overrides",
    )
    return BreakGlassGrant(
        grant_id=_field(data, "grant_id"),
        actor=ActorContext(
            principal_id=_field(actor, "principal_id"),
            actor_type=ActorType(_field(actor, "actor_type")),
            role=_field(actor, "role"),
            authority_level=_field(actor, "authority_level"),
        ),
        reason=_field(data, "reason"),
        incident_ref=_field(data, "incident_ref"),
        action_class=_field(data, "action_class"),
        action_id=_field(data, "action_id"),
        target=SubjectReference(
            kind=_field(target, "kind"), subject_id=_field(target, "subject_id")
        ),
        world_id=_field(data, "world_id"),
        environment_id=_field(data, "environment_id"),
        overrides=frozenset(cast(list[str], overrides)),
        policy_ref=_field(data, "policy_ref"),
        policy_version=_field(data, "policy_version"),
        policy_decision=_field(data, "policy_decision"),
        granted_at=datetime.fromisoformat(_field(data, "granted_at")),
        expires_at=datetime.fromisoformat(_field(data, "expires_at")),
    )
