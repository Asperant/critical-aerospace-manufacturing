"""Read-only verification that supported Core effects reached the Twin.

The caller supplies a Core event already validated at its producer boundary.
This module compares that event with the current Twin projection; it does not
authenticate the event, query Core, execute commands, or advance canonical state.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .scheduling_snapshot import ReadScopeDenied, TwinReadContext

EFFECT_VERIFICATION_READ = "twin:effect-verification:read"


class EffectVerificationError(ValueError):
    """A supplied Core effect does not match a supported event contract."""


class EffectStatus(StrEnum):
    VERIFIED = "VERIFIED"
    PENDING = "PENDING"
    SUPERSEDED = "SUPERSEDED"
    MISMATCH = "MISMATCH"
    UNAVAILABLE = "UNAVAILABLE"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class CanonicalCoreEffect:
    """Minimal immutable view of a Core event used for effect verification."""

    event_id: str
    event_type: str
    producer: str
    causation_id: str
    world_id: str
    schema_version: int
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        for name in (
            "event_id",
            "event_type",
            "producer",
            "causation_id",
            "world_id",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise EffectVerificationError(
                    f"core_event.{name}: nonblank identity required"
                )
        if type(self.schema_version) is not int or self.schema_version < 1:
            raise EffectVerificationError(
                "core_event.schema_version: positive integer required"
            )
        if not isinstance(self.payload, Mapping):
            raise EffectVerificationError("core_event.payload: object required")
        object.__setattr__(self, "payload", deepcopy(dict(self.payload)))

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> CanonicalCoreEffect:
        required = {
            "event_id",
            "event_type",
            "producer",
            "causation_id",
            "world_id",
            "schema_version",
            "payload",
        }
        if not isinstance(value, Mapping) or not required <= set(value):
            raise EffectVerificationError("core_event: required fields missing")
        version = value["schema_version"]
        payload = value["payload"]
        if type(version) is not int or version < 1:
            raise EffectVerificationError(
                "core_event.schema_version: positive integer required"
            )
        return cls(
            event_id=value["event_id"],
            event_type=value["event_type"],
            producer=value["producer"],
            causation_id=value["causation_id"],
            world_id=value["world_id"],
            schema_version=version,
            payload=payload,
        )


@dataclass(frozen=True)
class TwinEffectProjection:
    """One read-only projected aggregate and its world freshness state."""

    world_id: str
    branch_id: str
    freshness: str
    entity: Mapping[str, Any] | None
    applied_event: bool


@dataclass(frozen=True)
class EffectVerificationResult:
    event_id: str
    event_type: str
    command_id: str
    world_id: str
    branch_id: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    status: EffectStatus
    reason_code: str


@dataclass(frozen=True)
class EffectRunVerification:
    results: tuple[EffectVerificationResult, ...]

    @property
    def unresolved_count(self) -> int:
        return sum(
            result.status is not EffectStatus.VERIFIED for result in self.results
        )

    @property
    def converged(self) -> bool:
        return bool(self.results) and self.unresolved_count == 0


class ConvergenceAssertionError(RuntimeError):
    """A closed-loop run ended with effects that are not verified in the Twin."""


ProjectionProvider = Callable[
    [str, str, str, str, str, int], TwinEffectProjection | None
]


def _nonblank(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EffectVerificationError(f"{field}: nonblank string required")
    return value


def _positive_version(value: Any, field: str) -> int:
    if type(value) is not int or value < 1:
        raise EffectVerificationError(f"{field}: positive integer required")
    return value


def _expected_projection(
    effect: CanonicalCoreEffect,
) -> tuple[str, str, int, str, dict[str, Any]]:
    if effect.producer != "manufacturing-core":
        raise EffectVerificationError(
            "core_event.producer: manufacturing-core required"
        )
    payload = effect.payload
    event_type = effect.event_type
    if payload.get("event_type") != event_type:
        raise EffectVerificationError(
            "core_event: envelope/payload event type mismatch"
        )
    if payload.get("schema_version") != effect.schema_version:
        raise EffectVerificationError("core_event: envelope/payload version mismatch")

    if event_type == "production.lot-held":
        required = {
            "event_type",
            "schema_version",
            "aggregate_type",
            "aggregate_id",
            "aggregate_version",
            "lot_id",
            "lot_revision",
            "material_hold_id",
            "reason",
        }
        if effect.schema_version not in {1, 2} or set(payload) != required:
            raise EffectVerificationError(
                "core_event.payload: unsupported LotHeld schema"
            )
        if not isinstance(payload["reason"], str) or not payload["reason"].strip():
            raise EffectVerificationError(
                "core_event.payload.reason: nonblank string required"
            )
        projected_fields = {
            "hold_id": _nonblank(payload["material_hold_id"], "material_hold_id"),
            "hold_reason": payload["reason"],
        }
    elif event_type == "production.lot-dispatch-authorized":
        required = {
            "event_type",
            "schema_version",
            "aggregate_type",
            "aggregate_id",
            "aggregate_version",
            "lot_id",
            "lot_revision",
            "dispatch_id",
        }
        if effect.schema_version != 1 or set(payload) != required:
            raise EffectVerificationError(
                "core_event.payload: unsupported LotDispatchAuthorized schema"
            )
        if payload["dispatch_id"] != effect.causation_id:
            raise EffectVerificationError(
                "core_event: dispatch identity does not match command causation"
            )
        projected_fields = {
            "dispatch_id": _nonblank(payload["dispatch_id"], "dispatch_id"),
            "dispatchable": True,
        }
    else:
        raise LookupError("UNSUPPORTED_CORE_EFFECT")

    aggregate_type = _nonblank(payload["aggregate_type"], "aggregate_type")
    aggregate_id = _nonblank(payload["aggregate_id"], "aggregate_id")
    lot_id = _nonblank(payload["lot_id"], "lot_id")
    if aggregate_type != "Lot" or aggregate_id != lot_id:
        raise EffectVerificationError("core_event.payload: aggregate identity mismatch")
    aggregate_version = _positive_version(
        payload["aggregate_version"], "aggregate_version"
    )
    source_revision = _nonblank(payload["lot_revision"], "lot_revision")
    return (
        aggregate_type,
        aggregate_id,
        aggregate_version,
        source_revision,
        projected_fields,
    )


class EffectVerificationAPI:
    """Read-only Twin view for exact, currently supported Core effect events."""

    def __init__(
        self,
        projection_provider: ProjectionProvider,
        consumer_scopes: Mapping[str, frozenset[str]],
    ) -> None:
        self._projection_provider = projection_provider
        self._consumer_scopes = {
            consumer: frozenset(scopes) for consumer, scopes in consumer_scopes.items()
        }

    def verify_effect(
        self,
        context: TwinReadContext,
        effect: CanonicalCoreEffect | Mapping[str, Any],
        *,
        branch_id: str,
    ) -> EffectVerificationResult:
        self._authorize(context)
        parsed = (
            effect
            if isinstance(effect, CanonicalCoreEffect)
            else CanonicalCoreEffect.from_mapping(effect)
        )
        branch = _nonblank(branch_id, "branch_id")
        try:
            aggregate_type, aggregate_id, version, source_revision, fields = (
                _expected_projection(parsed)
            )
        except LookupError:
            return self._result(
                parsed,
                branch,
                "Lot",
                str(parsed.payload.get("lot_id", "")),
                0,
                EffectStatus.UNSUPPORTED,
                "UNSUPPORTED_CORE_EFFECT",
            )
        except EffectVerificationError:
            raise

        try:
            projection = self._projection_provider(
                parsed.event_id,
                parsed.world_id,
                branch,
                aggregate_type,
                aggregate_id,
                version,
            )
        except Exception:
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.UNAVAILABLE,
                "TWIN_QUERY_UNAVAILABLE",
            )
        if projection is None:
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.PENDING,
                "TWIN_EFFECT_NOT_PROJECTED",
            )
        if not isinstance(projection, TwinEffectProjection):
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.UNAVAILABLE,
                "INVALID_TWIN_PROJECTION",
            )
        if projection.world_id != parsed.world_id or projection.branch_id != branch:
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.MISMATCH,
                "TWIN_SCOPE_MISMATCH",
            )
        if projection.freshness != "FRESH":
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.UNAVAILABLE,
                "TWIN_PROJECTION_NOT_FRESH",
            )
        if projection.entity is None:
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.PENDING,
                "TWIN_ENTITY_NOT_PROJECTED",
            )
        if not isinstance(projection.entity, Mapping):
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.UNAVAILABLE,
                "INVALID_TWIN_ENTITY",
            )

        entity = projection.entity
        if (
            entity.get("aggregate_type") != aggregate_type
            or entity.get("aggregate_id") != aggregate_id
        ):
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.MISMATCH,
                "TWIN_AGGREGATE_MISMATCH",
            )
        projected_version = entity.get("aggregate_version")
        if type(projected_version) is not int or projected_version < 1:
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.UNAVAILABLE,
                "TWIN_REVISION_INVALID",
            )
        if projected_version < version:
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.PENDING,
                "TWIN_REVISION_BEHIND",
            )
        if type(projection.applied_event) is not bool:
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.UNAVAILABLE,
                "TWIN_EVENT_LEDGER_INVALID",
            )
        if not projection.applied_event:
            return self._result(
                parsed,
                branch,
                aggregate_type,
                aggregate_id,
                version,
                EffectStatus.MISMATCH,
                "TWIN_EVENT_NOT_IN_APPLIED_LEDGER",
            )
        advanced = projected_version > version
        if not advanced:
            if entity.get("source_event_id") != parsed.event_id:
                return self._result(
                    parsed,
                    branch,
                    aggregate_type,
                    aggregate_id,
                    version,
                    EffectStatus.MISMATCH,
                    "TWIN_SOURCE_EVENT_MISMATCH",
                )
            if entity.get("source_revision") != source_revision:
                return self._result(
                    parsed,
                    branch,
                    aggregate_type,
                    aggregate_id,
                    version,
                    EffectStatus.MISMATCH,
                    "TWIN_SOURCE_REVISION_MISMATCH",
                )
        for field, expected in fields.items():
            if field not in entity:
                return self._result(
                    parsed,
                    branch,
                    aggregate_type,
                    aggregate_id,
                    version,
                    EffectStatus.SUPERSEDED if advanced else EffectStatus.MISMATCH,
                    "TWIN_EFFECT_FIELD_MISSING",
                )
            if entity[field] != expected:
                return self._result(
                    parsed,
                    branch,
                    aggregate_type,
                    aggregate_id,
                    version,
                    EffectStatus.SUPERSEDED if advanced else EffectStatus.MISMATCH,
                    "TWIN_EFFECT_FIELD_MISMATCH",
                )
        return self._result(
            parsed,
            branch,
            aggregate_type,
            aggregate_id,
            version,
            EffectStatus.VERIFIED,
            "TWIN_EFFECT_RETAINED_AFTER_ADVANCE" if advanced else "TWIN_EFFECT_MATCHED",
        )

    def verify_run(
        self,
        context: TwinReadContext,
        effects: Sequence[CanonicalCoreEffect | Mapping[str, Any]],
        *,
        branch_id: str,
    ) -> EffectRunVerification:
        self._authorize(context)
        if not effects:
            raise EffectVerificationError("effects: at least one Core effect required")
        parsed = tuple(
            effect
            if isinstance(effect, CanonicalCoreEffect)
            else CanonicalCoreEffect.from_mapping(effect)
            for effect in effects
        )
        event_ids = [effect.event_id for effect in parsed]
        if len(set(event_ids)) != len(event_ids):
            raise EffectVerificationError("effects: duplicate event identity")
        return EffectRunVerification(
            tuple(
                self.verify_effect(context, effect, branch_id=branch_id)
                for effect in parsed
            )
        )

    def _authorize(self, context: TwinReadContext) -> None:
        if not isinstance(context, TwinReadContext):
            raise ReadScopeDenied("authenticated Twin read context required")
        scopes = self._consumer_scopes.get(context.consumer_id)
        if scopes is None or EFFECT_VERIFICATION_READ not in scopes:
            raise ReadScopeDenied("consumer has no effect verification read scope")
        if EFFECT_VERIFICATION_READ not in context.scopes:
            raise ReadScopeDenied(
                "authenticated context lacks effect verification scope"
            )

    @staticmethod
    def _result(
        effect: CanonicalCoreEffect,
        branch_id: str,
        aggregate_type: str,
        aggregate_id: str,
        aggregate_version: int,
        status: EffectStatus,
        reason_code: str,
    ) -> EffectVerificationResult:
        return EffectVerificationResult(
            event_id=effect.event_id,
            event_type=effect.event_type,
            command_id=effect.causation_id,
            world_id=effect.world_id,
            branch_id=branch_id,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            aggregate_version=aggregate_version,
            status=status,
            reason_code=reason_code,
        )


def assert_run_converged(result: EffectRunVerification) -> None:
    """Fail closed when a closed-loop run has any unresolved Twin effect."""
    if not result.converged:
        raise ConvergenceAssertionError(
            f"Twin convergence unresolved for {result.unresolved_count} effect(s)"
        )
