from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from hitl_approval.api import (
    _approval_list_binding,
    _decode_approval_cursor,
    _encode_approval_cursor,
)


def test_approval_cursor_is_scope_bound_and_round_trips_keyset() -> None:
    scope = {"world_id": "world-1", "run_id": "run-1", "branch_id": "main"}
    timestamp = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    cursor = _encode_approval_cursor(
        ("approval-1", None, None, None, None, None, None, None, timestamp, None),
        scope,
    )
    assert _decode_approval_cursor(cursor, expected_scope=scope) == (
        timestamp,
        "approval-1",
    )
    with pytest.raises(HTTPException) as error:
        _decode_approval_cursor(
            cursor,
            expected_scope={
                "world_id": "other",
                "run_id": "run-1",
                "branch_id": "main",
            },
        )
    assert error.value.status_code == 422


def test_approval_list_binding_preserves_exact_revision_and_policy_fields() -> None:
    binding = {
        "action_proposal_id": "proposal-1",
        "proposal_revision": "proposal-r2",
        "recovery_plan_id": None,
        "recovery_plan_content_digest": None,
        "schedule_candidate_id": None,
        "target": "component-1",
        "target_revision": "component-r4",
        "target_scope": {"target_id": "component-1", "component_id": "component-1"},
        "world_id": "world-1",
        "run_id": "run-1",
        "branch_id": "main",
        "base_revision": "core-r3",
        "expected_revision": "core-r4",
        "decision_context_version": "context-r2",
        "policy_version": "policy-v3",
        "idempotency_key": "must-not-be-in-list-summary",
        "authority": {
            "risk_class": "R2",
            "policy_id": "rework",
            "policy_version": "policy-v3",
            "action_id": "rework",
            "action_version": 1,
            "variant": None,
            "authority_level": "L2",
            "decision": "HUMAN_REQUIRED",
            "reason_code": "QUALITY",
            "hard_human_required": True,
            "dual_approval_required": False,
            "required_approver_roles": ["QUALITY_MANAGER"],
            "required_approval_count": 1,
        },
    }
    summary = _approval_list_binding(binding)
    assert summary["expected_revision"] == "core-r4"
    assert summary["policy_version"] == "policy-v3"
    assert "idempotency_key" not in summary
