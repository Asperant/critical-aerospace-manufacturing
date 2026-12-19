"""Deterministic, read-only projection core.

The projector owns a rebuildable read model. It never emits commands or mutates
canonical manufacturing state. Event identity and aggregate versions are kept
separately so retries, stale deliveries and gaps cannot silently advance state.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any


class AdmissionError(ValueError):
    """The event cannot be admitted into this world's projection."""


class ProjectionOrderError(AdmissionError):
    """An event is older than the applied aggregate revision."""


class ProjectionGap(AdmissionError):
    """An event skips an aggregate revision and requires reconciliation."""


@dataclass(frozen=True)
class ProjectionEvent:
    event_id: str
    event_type: str
    world_id: str
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int
    payload: Mapping[str, Any]
    branch_id: str = "PRIMARY"

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> ProjectionEvent:
        required = {
            "event_id",
            "event_type",
            "world_id",
            "aggregate_type",
            "aggregate_id",
            "aggregate_version",
            "payload",
        }
        if set(value) - required - {"branch_id"} or not required <= set(value):
            raise AdmissionError("event: required projection fields missing")
        text_fields = (
            "event_id",
            "event_type",
            "world_id",
            "aggregate_type",
            "aggregate_id",
        )
        if any(
            not isinstance(value[name], str) or not value[name].strip()
            for name in text_fields
        ):
            raise AdmissionError("event: nonblank identity required")
        version = value["aggregate_version"]
        if type(version) is not int or version < 1:
            raise AdmissionError("aggregate_version: positive integer required")
        payload = value["payload"]
        if not isinstance(payload, Mapping):
            raise AdmissionError("payload: object required")
        branch = value.get("branch_id", "PRIMARY")
        if not isinstance(branch, str) or not branch.strip():
            raise AdmissionError("branch_id: nonblank string required")
        return cls(**{**value, "branch_id": branch})


@dataclass
class ProjectionState:
    world_id: str
    branch_id: str = "PRIMARY"
    entities: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    applied_events: dict[str, int] = field(default_factory=dict)
    aggregate_revisions: dict[tuple[str, str], int] = field(default_factory=dict)
    source_revision: str | None = None
    status: str = "FRESH"
    degraded_reason: str | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "world_id": self.world_id,
            "branch_id": self.branch_id,
            "entities": deepcopy(self.entities),
            "applied_events": dict(self.applied_events),
            "aggregate_revisions": dict(self.aggregate_revisions),
            "source_revision": self.source_revision,
            "status": self.status,
            "degraded_reason": self.degraded_reason,
        }


@dataclass(frozen=True)
class ApplyResult:
    outcome: str
    event_id: str
    source_revision: str
    status: str


Handler = Callable[[ProjectionState, ProjectionEvent], None]

EPISTEMIC_CLASSES = frozenset(
    {"ACTUAL", "OBSERVED", "INFERRED", "PREDICTED", "PLANNED", "COUNTERFACTUAL"}
)


def _entity_key(event: ProjectionEvent) -> tuple[str, str]:
    return event.aggregate_type, event.aggregate_id


def _set_entity(
    state: ProjectionState,
    event: ProjectionEvent,
    *,
    epistemic_class: str | None = None,
    **fields: Any,
) -> None:
    epistemic_class = event.payload.get(
        "epistemic_class", epistemic_class or "OBSERVED"
    )
    if epistemic_class not in EPISTEMIC_CLASSES:
        raise AdmissionError("epistemic_class: unsupported class")
    key = _entity_key(event)
    current = dict(state.entities.get(key, {}))
    current.update(fields)
    current.update(
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id,
        aggregate_version=event.aggregate_version,
        source_event_id=event.event_id,
        source_revision=event.payload.get(
            "source_revision", event.payload.get("lot_revision", event.event_id)
        ),
        epistemic_class=epistemic_class,
    )
    state.entities[key] = current


def _production(state: ProjectionState, event: ProjectionEvent) -> None:
    if event.event_type == "production.lot-held":
        _set_entity(
            state,
            event,
            hold_id=event.payload.get("material_hold_id"),
            hold_reason=event.payload.get("reason"),
        )
    elif event.event_type == "production.material-hold-released":
        current = state.entities.get(_entity_key(event), {})
        if current.get("hold_id") != event.payload.get("hold_id"):
            state.status = "STALE"
            state.degraded_reason = "released hold mismatch requires reconciliation"
            raise ProjectionGap(
                "released hold does not match projected hold; reconciliation required"
            )
        _set_entity(state, event, hold_id=None, hold_reason=None)
    elif event.event_type == "production.lot-dispatch-authorized":
        _set_entity(
            state,
            event,
            dispatch_id=event.payload.get("dispatch_id"),
            dispatchable=True,
        )
    else:
        _set_entity(
            state, event, observation="PRODUCTION_EVENT", payload=dict(event.payload)
        )


def _equipment(state: ProjectionState, event: ProjectionEvent) -> None:
    _set_entity(
        state,
        event,
        equipment_state=event.payload.get(
            "state", event.payload.get("status", "OBSERVED")
        ),
        payload=dict(event.payload),
    )


def _quality(state: ProjectionState, event: ProjectionEvent) -> None:
    _set_entity(
        state,
        event,
        quality_state=event.payload.get("state", "OBSERVED"),
        payload=dict(event.payload),
    )


_ACTIVATED_KEYS = frozenset(
    {
        "event_type",
        "schema_version",
        "aggregate_type",
        "aggregate_id",
        "aggregate_version",
        "world_id",
        "activation_id",
        "proposal_id",
        "schedule_id",
        "schedule_revision",
        "run_id",
        "branch_id",
        "source_revision",
        "source_digest",
        "validator_evidence_id",
        "validator_evidence_digest",
        "approval_id",
        "approver_id",
        "policy_revision",
    }
)
_INVALIDATED_KEYS = frozenset(
    {
        "event_type",
        "schema_version",
        "aggregate_type",
        "aggregate_id",
        "aggregate_version",
        "world_id",
        "activation_id",
        "schedule_id",
        "schedule_revision",
        "activated_source_revision",
        "current_source_revision",
        "reason",
    }
)


def _schedule(state: ProjectionState, event: ProjectionEvent) -> None:
    payload = event.payload
    activated = event.event_type == "planning.schedule-activated"
    invalidated = event.event_type == "planning.schedule-invalidated"
    expected = (
        _ACTIVATED_KEYS if activated else _INVALIDATED_KEYS if invalidated else None
    )
    if expected is None or set(payload) != expected:
        raise AdmissionError("schedule payload: unsupported or incomplete contract")
    if (
        payload.get("schema_version") != 1
        or type(payload.get("schema_version")) is not int
        or payload.get("aggregate_type") != "Schedule"
        or payload.get("aggregate_id") != event.aggregate_id
        or type(payload.get("aggregate_version")) is not int
        or payload.get("aggregate_version") != event.aggregate_version
        or payload.get("world_id") != event.world_id
        or payload.get("schedule_id") != event.aggregate_id
        or payload.get("branch_id", event.branch_id) != event.branch_id
    ):
        raise AdmissionError("schedule payload: aggregate or scope mismatch")
    text_fields = tuple(
        expected
        - {
            "schema_version",
            "aggregate_version",
            "source_digest",
            "validator_evidence_digest",
        }
    )
    if any(
        not isinstance(payload.get(name), str)
        or not payload[name].strip()
        or any(char.isspace() for char in payload[name])
        for name in text_fields
    ):
        raise AdmissionError("schedule payload: nonblank identity required")
    if activated:
        for name in ("source_digest", "validator_evidence_digest"):
            value = payload.get(name)
            if (
                not isinstance(value, str)
                or len(value) != 71
                or not value.startswith("sha256:")
                or any(char not in "0123456789abcdef" for char in value[7:])
            ):
                raise AdmissionError("schedule payload: digest invalid")
        _set_entity(
            state,
            event,
            schedule_status="ACTIVE",
            activation_id=payload["activation_id"],
            proposal_id=payload["proposal_id"],
            schedule_revision=payload["schedule_revision"],
            run_id=payload["run_id"],
            schedule_branch_id=payload["branch_id"],
            source_revision=payload["source_revision"],
            source_digest=payload["source_digest"],
            validator_evidence_id=payload["validator_evidence_id"],
            validator_evidence_digest=payload["validator_evidence_digest"],
            approval_id=payload["approval_id"],
            approver_id=payload["approver_id"],
            policy_revision=payload["policy_revision"],
            epistemic_class="ACTUAL",
        )
        return
    current = state.entities.get(("Schedule", event.aggregate_id))
    if (
        current is None
        or current.get("schedule_status") != "ACTIVE"
        or current.get("activation_id") != payload.get("activation_id")
        or current.get("schedule_revision") != payload.get("schedule_revision")
        or current.get("source_revision") != payload.get("activated_source_revision")
        or current.get("schedule_branch_id") != event.branch_id
    ):
        raise AdmissionError("schedule invalidation: active fact binding mismatch")
    _set_entity(
        state,
        event,
        schedule_status="INVALIDATED",
        invalidation_reason=payload["reason"],
        current_source_revision=payload["current_source_revision"],
        epistemic_class="ACTUAL",
    )


HANDLERS: dict[str, Handler] = {
    "production": _production,
    "equipment": _equipment,
    "quality": _quality,
    "planning": _schedule,
}


class Projector:
    """Apply admitted events to one explicitly scoped operational world."""

    def __init__(self, state: ProjectionState):
        if not state.world_id.strip() or not state.branch_id.strip():
            raise AdmissionError("projection scope must be explicit")
        self.state = state

    def apply(self, event: ProjectionEvent) -> ApplyResult:
        if (
            event.world_id != self.state.world_id
            or event.branch_id != self.state.branch_id
        ):
            raise AdmissionError("event scope does not match projection")
        if event.event_id in self.state.applied_events:
            return ApplyResult(
                "DUPLICATE",
                event.event_id,
                self.state.source_revision or event.event_id,
                self.state.status,
            )
        key = _entity_key(event)
        previous = self.state.aggregate_revisions.get(key, 0)
        if event.aggregate_version <= previous:
            raise ProjectionOrderError("event is older than applied aggregate revision")
        if event.aggregate_version != previous + 1:
            self.state.status = "STALE"
            self.state.degraded_reason = "projection gap requires reconciliation"
            raise ProjectionGap("aggregate revision gap requires reconciliation")
        namespace = event.event_type.split(".", 1)[0]
        handler = HANDLERS.get(namespace)
        if handler is None:
            raise AdmissionError("unsupported event namespace")
        handler(self.state, event)
        self.state.applied_events[event.event_id] = event.aggregate_version
        self.state.aggregate_revisions[key] = event.aggregate_version
        self.state.source_revision = event.event_id
        self.state.status = "FRESH"
        self.state.degraded_reason = None
        return ApplyResult(
            "PROCESSED", event.event_id, event.event_id, self.state.status
        )

    def catch_up(self, events: list[ProjectionEvent]) -> list[ApplyResult]:
        """Apply a deterministic ordered batch; gaps fail closed."""
        return [self.apply(event) for event in events]

    def query(self, aggregate_type: str, aggregate_id: str) -> dict[str, Any] | None:
        value = self.state.entities.get((aggregate_type, aggregate_id))
        if value is None:
            return None
        result = deepcopy(value)
        result["freshness"] = self.state.status
        return result

    def mark_degraded(self, reason: str) -> None:
        """Mark a recoverable projection dependency issue without hiding STALE."""

        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason must be nonblank")
        if self.state.status != "STALE":
            self.state.status = "DEGRADED"
        self.state.degraded_reason = reason

    def health(self) -> dict[str, Any]:
        return {
            "status": self.state.status,
            "freshness": self.state.status,
            "world_id": self.state.world_id,
            "branch_id": self.state.branch_id,
            "source_revision": self.state.source_revision,
            "applied_event_count": len(self.state.applied_events),
            "epistemic_classes": sorted(
                {
                    value["epistemic_class"]
                    for value in self.state.entities.values()
                    if "epistemic_class" in value
                }
            ),
            "degraded_reason": getattr(self.state, "degraded_reason", None),
        }
