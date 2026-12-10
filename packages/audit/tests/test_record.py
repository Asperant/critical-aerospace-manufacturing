"""AUD-N2 completeness and governance rules of the audit record (WP-OBS-004, TEST-OBS-004-001)."""

from __future__ import annotations

import re
from importlib.resources import files
from typing import Any

import pytest
from cap_audit import AuditRecordError, digest, problems, validate
from conftest import make


def test_complete_record_is_valid(record: dict[str, Any]) -> None:
    assert problems(record) == []
    assert validate(record) is record


@pytest.mark.parametrize(
    "field",
    ["actor", "plan", "approval", "policy", "effect", "world", "environment_id"],
)
def test_aud_n2_required_groups(record: dict[str, Any], field: str) -> None:
    del record[field]
    with pytest.raises(AuditRecordError, match=field):
        validate(record)


def test_plan_must_bind_exact_action_and_target(record: dict[str, Any]) -> None:
    del record["plan"]["target"]
    assert any(p.startswith("plan:") for p in problems(record))


def test_executed_action_needs_command_verification_and_times() -> None:
    record = make(command=None, verification=None)
    del record["timestamps"]["verified_at"]
    found = problems(record)
    assert any(p.startswith("command:") for p in found)
    assert any(p.startswith("verification:") for p in found)
    assert "timestamps.verified_at: required for an executed action" in found


def test_rejection_records_explicit_non_effect() -> None:
    record = make(
        approval={**make()["approval"], "decision": "REJECTED"},
        command=None,
        verification=None,
        effect={"status": "NOT_EXECUTED", "reason": "approval rejected"},
    )
    assert problems(record) == []


def test_rejected_or_denied_action_cannot_have_executed() -> None:
    rejected = make(approval={**make()["approval"], "decision": "REJECTED"})
    denied = make(policy={"policy_id": "AP-1", "result": "DENY"})
    assert any("rejected action" in p for p in problems(rejected))
    assert any("policy-denied" in p for p in problems(denied))


def test_not_executed_has_no_command(record: dict[str, Any]) -> None:
    record["effect"] = {"status": "NOT_EXECUTED"}
    assert "command: must be null when the effect is NOT_EXECUTED" in problems(record)


def test_self_approval_is_refused(record: dict[str, Any]) -> None:
    record["approval"]["approver_ids"] = ["svc-automation"]
    assert "approval.approver_ids: self-approval is not allowed" in problems(record)


def test_dual_approval_needs_distinct_identities(record: dict[str, Any]) -> None:
    record["approval"]["approver_ids"] = ["user-a", "user-a"]
    assert any("distinct" in p for p in problems(record))
    record["approval"]["approver_ids"] = ["user-a", "user-b"]
    assert problems(record) == []


def test_break_glass_is_human_time_bound_and_categorised() -> None:
    approval = {
        "decision": "BREAK_GLASS",
        "approver_ids": [],
        "reason": "core outage containment",
        "decided_at": "2026-12-11T08:00:00Z",
        "expires_at": "2026-12-11T09:00:00Z",
    }
    human = {"id": "user-oncall", "type": "HUMAN", "role": "PLATFORM_ADMIN"}
    assert problems(make(category="BREAK_GLASS", approval=approval, actor=human)) == []
    service = make(category="BREAK_GLASS", approval=approval)
    assert "actor.type: break-glass is privileged-human-only" in problems(service)
    unbounded = make(
        category="BREAK_GLASS",
        actor=human,
        approval={k: v for k, v in approval.items() if k != "expires_at"},
    )
    assert any("time-bound" in p for p in problems(unbounded))
    assert any(
        "BREAK_GLASS category" in p
        for p in problems(make(approval=approval, actor=human))
    )
    assert any(
        "BREAK_GLASS decision" in p for p in problems(make(category="BREAK_GLASS"))
    )


@pytest.mark.parametrize(
    "value", ["2026-12-11T08:00:00", "2026-12-11 08:00:00Z", "yesterday"]
)
def test_timestamps_are_explicit_utc(record: dict[str, Any], value: str) -> None:
    record["timestamps"]["executed_at"] = value
    assert any(p.startswith("timestamps.executed_at") for p in problems(record))


def test_unknown_fields_and_categories_are_refused(record: dict[str, Any]) -> None:
    record["log_line"] = "approved"
    record["category"] = "DEBUG"
    found = problems(record)
    assert "unknown fields: log_line" in found
    assert any(p.startswith("category:") for p in found)


def test_world_kind_is_bound(record: dict[str, Any]) -> None:
    record["world"]["kind"] = "SANDBOX"
    assert any(p.startswith("world.kind") for p in problems(record))


def test_digest_is_canonical(record: dict[str, Any]) -> None:
    reordered = dict(reversed(list(record.items())))
    assert digest(reordered) == digest(record)
    assert re.fullmatch(r"[0-9a-f]{64}", digest(record))


def test_audit_retention_is_independent_of_telemetry() -> None:
    """AUD-N5 / ARCH-INV-066: one fixed audit retention class, no expiry path."""
    source = files("cap_audit").joinpath("migrations/0001_audit.sql").read_text("utf-8")
    assert "CHECK (retention_class = 'AUDIT_PROTECTED')" in source
    assert not re.search(
        r"expire|ttl|retention_days|rotation", source.split("\n", 6)[-1], re.I
    )
    assert "BEFORE UPDATE OR DELETE ON audit.protected_action_record" in source
    assert "BEFORE TRUNCATE ON audit.protected_action_record" in source
