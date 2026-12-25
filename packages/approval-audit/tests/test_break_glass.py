"""WP-HITL-007 break-glass value rules (TEST-SEC-BREAKGLASS, unit level)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cap_approval_audit.break_glass import (
    HARD_LIMITS,
    BreakGlassError,
    BreakGlassGrant,
    BreakGlassReason,
    BreakGlassReview,
    BreakGlassUse,
    BreakGlassUsedRecord,
    PostgresBreakGlassStore,
    grant_from_document,
)
from cap_approval_audit.records import ActorContext, ActorType, SubjectReference

T0 = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
HUMAN = ActorContext("operator-7", ActorType.HUMAN, "SHIFT_SUPERVISOR", "L4")
TARGET = SubjectReference("Lot", "LOT-1")


def grant(**changes: Any) -> BreakGlassGrant:
    values: dict[str, Any] = {
        "grant_id": "bg-1",
        "actor": HUMAN,
        "reason": "approval service down while a Level 3 hold release is pending",
        "incident_ref": "INC-42",
        "action_class": "EXCEPTIONAL_GOVERNANCE_OVERRIDE",
        "action_id": "ReleaseMaterialHold",
        "target": TARGET,
        "world_id": "WORLD-1",
        "environment_id": "INTEGRATION",
        "overrides": frozenset({"APPROVAL_QUORUM"}),
        "policy_ref": "authority-policy.v1",
        "policy_version": "1",
        "policy_decision": "BREAK_GLASS_ONLY",
        "granted_at": T0,
        "expires_at": T0 + timedelta(minutes=30),
    }
    values.update(changes)
    return BreakGlassGrant(**values)


def use(**changes: Any) -> BreakGlassUse:
    values: dict[str, Any] = {
        "use_id": "use-1",
        "grant_id": "bg-1",
        "actor_id": "operator-7",
        "action_id": "ReleaseMaterialHold",
        "target": TARGET,
        "world_id": "WORLD-1",
        "command_ref": "cmd-9",
        "command_schema": "ReleaseMaterialHold.v1",
        "used_at": T0 + timedelta(minutes=5),
    }
    values.update(changes)
    return BreakGlassUse(**values)


def reason_of(build: Any) -> BreakGlassReason:
    with pytest.raises(BreakGlassError) as caught:
        build()
    return caught.value.reason


def test_valid_grant_round_trips_through_its_record() -> None:
    item = grant()
    assert grant_from_document(item.document()) == item


@pytest.mark.parametrize("actor_type", [ActorType.SERVICE])
def test_ai_or_service_principal_can_never_hold_break_glass(
    actor_type: ActorType,
) -> None:
    actor = ActorContext("ai-intelligence", actor_type, "AI_AGENT", "L4")
    assert (
        reason_of(lambda: grant(actor=actor)) is BreakGlassReason.HUMAN_ACTOR_REQUIRED
    )


def test_l4_authority_is_required() -> None:
    actor = replace(HUMAN, authority_level="L3")
    assert (
        reason_of(lambda: grant(actor=actor))
        is BreakGlassReason.BREAK_GLASS_AUTHORITY_REQUIRED
    )


@pytest.mark.parametrize(
    "decision", ["DENIED", "HUMAN_REQUIRED", "DUAL_APPROVAL_REQUIRED", "AUTO_ALLOWED"]
)
def test_only_explicit_break_glass_only_policy_result_is_eligible(
    decision: str,
) -> None:
    assert (
        reason_of(lambda: grant(policy_decision=decision))
        is BreakGlassReason.NOT_BREAK_GLASS_ELIGIBLE
    )


@pytest.mark.parametrize("action_class", ["DIRECT_DATABASE_MUTATION", "AI_BREAK_GLASS"])
def test_never_classes_are_refused(action_class: str) -> None:
    assert (
        reason_of(lambda: grant(action_class=action_class))
        is BreakGlassReason.ACTION_NEVER_BREAK_GLASS
    )


@pytest.mark.parametrize("limit", sorted(HARD_LIMITS))
def test_hard_limits_are_never_overridable(limit: str) -> None:
    overrides = frozenset({"APPROVAL_QUORUM", limit})
    assert (
        reason_of(lambda: grant(overrides=overrides))
        is BreakGlassReason.HARD_LIMIT_NOT_OVERRIDABLE
    )


def test_unknown_or_empty_override_is_refused() -> None:
    assert (
        reason_of(lambda: grant(overrides=frozenset({"EVERYTHING"})))
        is BreakGlassReason.OVERRIDE_UNKNOWN
    )
    assert (
        reason_of(lambda: grant(overrides=frozenset()))
        is BreakGlassReason.OVERRIDE_REQUIRED
    )


def test_window_must_be_forward_and_timezone_aware() -> None:
    assert reason_of(lambda: grant(expires_at=T0)) is BreakGlassReason.WINDOW_INVALID
    naive = datetime(2026, 12, 26, 9, 0)
    assert reason_of(lambda: grant(granted_at=naive)) is BreakGlassReason.FIELD_REQUIRED


@pytest.mark.parametrize("field", ["reason", "incident_ref", "action_id", "world_id"])
def test_mandatory_metadata_is_required(field: str) -> None:
    assert reason_of(lambda: grant(**{field: " "})) is BreakGlassReason.FIELD_REQUIRED


def test_use_requires_a_typed_command() -> None:
    assert (
        reason_of(lambda: use(command_ref=""))
        is BreakGlassReason.TYPED_COMMAND_REQUIRED
    )
    assert (
        reason_of(lambda: use(command_schema=" "))
        is BreakGlassReason.TYPED_COMMAND_REQUIRED
    )


def test_used_record_carries_all_mandatory_metadata() -> None:
    document = BreakGlassUsedRecord(use=use(), grant=grant()).document()
    assert document["event_type"] == "BREAK_GLASS_USED"
    assert document["severity"] == "HIGH"
    assert document["post_action_review"] == "REQUIRED"
    for key in (
        "actor",
        "reason",
        "incident_ref",
        "action_id",
        "target",
        "scope",
        "used_at",
    ):
        assert document[key]


def review(**changes: Any) -> BreakGlassReview:
    values: dict[str, Any] = {
        "review_id": "rev-1",
        "use_id": "use-1",
        "reviewer": ActorContext("qa-lead-2", ActorType.HUMAN, "QUALITY_LEAD", "L3"),
        "why_needed": "hold release blocked shipment",
        "why_normal_path_failed": "approval service outage",
        "what_applied": "ReleaseMaterialHold on LOT-1",
        "impact": "lot released 40 min earlier",
        "corrective_action_required": True,
        "corrective_action": "restore approval HA",
        "reviewed_at": T0 + timedelta(hours=2),
    }
    values.update(changes)
    return BreakGlassReview(**values)


def test_review_is_human_and_corrective_action_is_consistent() -> None:
    review()
    bot = ActorContext("svc", ActorType.SERVICE, "AUTOMATION", "L2")
    assert (
        reason_of(lambda: review(reviewer=bot)) is BreakGlassReason.HUMAN_ACTOR_REQUIRED
    )
    assert (
        reason_of(lambda: review(corrective_action=None))
        is BreakGlassReason.FIELD_REQUIRED
    )
    assert (
        reason_of(lambda: review(corrective_action_required=False))
        is BreakGlassReason.CORRECTIVE_ACTION_REQUIRED
    )


class _NoDatabase:
    async def execute(self, query: str, params: Any = ()) -> Any:
        raise AssertionError("refused grant must not reach the database")


def test_store_requires_a_configured_ceiling_and_enforces_it() -> None:
    with pytest.raises(BreakGlassError):
        PostgresBreakGlassStore(_NoDatabase(), max_duration=timedelta(0))
    store = PostgresBreakGlassStore(_NoDatabase(), max_duration=timedelta(minutes=15))
    with pytest.raises(BreakGlassError) as caught:
        asyncio.run(store.record_grant(grant()))
    assert caught.value.reason is BreakGlassReason.WINDOW_TOO_LONG
