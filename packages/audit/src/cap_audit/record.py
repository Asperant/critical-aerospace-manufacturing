"""Protected-action audit record ``cap.protected-action-audit/v1`` (WP-OBS-004).

The field groups follow 02 "What a Protected Audit Record Must Preserve":
actor, proposal, plan, approval, policy, command, effect, verification,
timestamps, revisions and the WorldID/EnvironmentID context. AUD-N2 makes a
record without actor, bound plan, approval decision and approver identity,
policy result, effect and world/environment context non-compliant: such a
record is refused, never stored partially.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast

SCHEMA_ID = "cap.protected-action-audit/v1"

CATEGORIES = frozenset(
    {
        "ROLE_POLICY_CHANGE",
        "APPROVAL",
        "PROTECTED_COMMAND",
        "BREAK_GLASS",
        "DEPLOYMENT",
        "PRIVILEGED_CONFIG_CHANGE",
        "SECURITY_SETTINGS_CHANGE",
        "MODEL_PROMOTION",
        "SUPPLY_CHAIN_GATE",
    }
)
ACTOR_TYPES = frozenset({"HUMAN", "SERVICE", "AI"})
DECISIONS = frozenset({"APPROVED", "REJECTED", "BREAK_GLASS"})
POLICY_RESULTS = frozenset({"ALLOW", "DENY"})
OUTCOMES = frozenset({"VERIFIED", "MISMATCH", "NOT_EXECUTED"})
WORLD_KINDS = frozenset({"PRIMARY", "WHAT_IF", "COUNTERFACTUAL"})
TIMESTAMPS = ("proposed_at", "approved_at", "executed_at", "verified_at")
FIELDS = frozenset(
    {
        "schema",
        "record_id",
        "category",
        "action_id",
        "actor",
        "proposal",
        "plan",
        "approval",
        "policy",
        "command",
        "effect",
        "verification",
        "timestamps",
        "revisions",
        "world",
        "environment_id",
        "correlation_id",
    }
)
_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")


class AuditRecordError(ValueError):
    """The record is not a complete, valid protected-action audit record."""


def _text(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 200 and value.strip() == value


def _object(record: Mapping[str, Any], key: str, problems: list[str]) -> dict[str, Any]:
    value = record.get(key)
    if not isinstance(value, dict) or not value:
        problems.append(f"{key}: required non-empty object")
        return {}
    return cast(dict[str, Any], value)


def _utc(value: object) -> bool:
    if not isinstance(value, str) or not _UTC.match(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def problems(record: object) -> list[str]:
    """Every reason ``record`` is not a compliant audit record (empty when valid)."""
    if not isinstance(record, dict):
        return ["record: must be an object"]
    data = cast(dict[str, Any], record)
    found: list[str] = []
    unknown = sorted(set(data) - FIELDS)
    if unknown:
        found.append(f"unknown fields: {', '.join(unknown)}")
    if data.get("schema") != SCHEMA_ID:
        found.append(f"schema: must be {SCHEMA_ID}")
    try:
        uuid.UUID(str(data.get("record_id")))
    except ValueError:
        found.append("record_id: must be a UUID")
    category = data.get("category")
    if category not in CATEGORIES:
        found.append("category: unknown protected-action category")
    if not _text(data.get("action_id")):
        found.append("action_id: required")
    if not _text(data.get("environment_id")):
        found.append("environment_id: required")
    correlation = data.get("correlation_id")
    if correlation is not None and not _text(correlation):
        found.append("correlation_id: must be a non-empty string when present")

    actor = _object(data, "actor", found)
    if actor:
        if not _text(actor.get("id")):
            found.append("actor.id: required")
        if actor.get("type") not in ACTOR_TYPES:
            found.append("actor.type: must be HUMAN, SERVICE or AI")
        if not _text(actor.get("role")):
            found.append("actor.role: authority role at the time of action required")
    proposal = data.get("proposal")
    if proposal is not None and not isinstance(proposal, dict):
        found.append("proposal: must be an object or null")
    plan = _object(data, "plan", found)
    if plan and not (_text(plan.get("action")) and _text(plan.get("target"))):
        found.append("plan: exact action and target required")
    world = _object(data, "world", found)
    if world:
        if not _text(world.get("world_id")):
            found.append("world.world_id: required")
        if world.get("kind") not in WORLD_KINDS:
            found.append("world.kind: must be PRIMARY, WHAT_IF or COUNTERFACTUAL")

    policy = _object(data, "policy", found)
    if policy:
        if policy.get("result") not in POLICY_RESULTS:
            found.append("policy.result: must be ALLOW or DENY")
        if not _text(policy.get("policy_id")):
            found.append("policy.policy_id: required")

    approval = _object(data, "approval", found)
    decision = approval.get("decision")
    if approval:
        found.extend(_approval_problems(approval, actor, category))

    effect = _object(data, "effect", found)
    outcome = effect.get("status")
    if effect and outcome not in OUTCOMES:
        found.append("effect.status: must be VERIFIED, MISMATCH or NOT_EXECUTED")
    command = data.get("command")
    verification = data.get("verification")
    timestamps = data.get("timestamps")
    stamps = cast(dict[str, Any], timestamps) if isinstance(timestamps, dict) else {}
    if not isinstance(timestamps, dict):
        found.append("timestamps: required object")
    for key, value in stamps.items():
        if key not in TIMESTAMPS:
            found.append(f"timestamps.{key}: unknown timestamp")
        elif value is not None and not _utc(value):
            found.append(f"timestamps.{key}: must be a UTC timestamp ending in Z")
    if outcome == "NOT_EXECUTED":
        if command is not None:
            found.append("command: must be null when the effect is NOT_EXECUTED")
    elif outcome in OUTCOMES:
        if not isinstance(command, dict) or not _text(
            cast(dict[str, Any], command).get("command_id")
        ):
            found.append(
                "command: executed actions need the exact command with command_id"
            )
        if not isinstance(verification, dict) or not verification:
            found.append("verification: an executed effect must carry its verification")
        for key in ("executed_at", "verified_at"):
            if not stamps.get(key):
                found.append(f"timestamps.{key}: required for an executed action")
        if decision == "REJECTED":
            found.append("command: a rejected action cannot have been executed")
        if policy.get("result") == "DENY":
            found.append("command: a policy-denied action cannot have been executed")
    if verification is not None and not isinstance(verification, dict):
        found.append("verification: must be an object or null")
    revisions = data.get("revisions")
    if not isinstance(revisions, list) or not all(
        isinstance(item, dict) for item in cast(list[object], revisions)
    ):
        found.append("revisions: must be a list of objects (may be empty)")
    return found


def _approval_problems(
    approval: Mapping[str, Any], actor: Mapping[str, Any], category: object
) -> list[str]:
    found: list[str] = []
    decision = approval.get("decision")
    approvers = approval.get("approver_ids")
    if decision not in DECISIONS:
        return ["approval.decision: must be APPROVED, REJECTED or BREAK_GLASS"]
    if not _text(approval.get("reason")):
        found.append("approval.reason: required")
    if not _utc(approval.get("decided_at")):
        found.append("approval.decided_at: UTC timestamp required")
    if not isinstance(approvers, list):
        return [*found, "approval.approver_ids: required list"]
    ids = cast(list[object], approvers)
    if not all(_text(item) for item in ids) or len(set(map(str, ids))) != len(ids):
        found.append("approval.approver_ids: distinct non-empty identities required")
    if decision == "BREAK_GLASS":
        # SEC-INV-23/24: privileged-human-only, time-bound, always audited.
        if category != "BREAK_GLASS":
            found.append(
                "approval: BREAK_GLASS decision requires the BREAK_GLASS category"
            )
        if actor.get("type") != "HUMAN":
            found.append("actor.type: break-glass is privileged-human-only")
        if ids:
            found.append("approval.approver_ids: break-glass has no approvers")
        if not _utc(approval.get("expires_at")):
            found.append("approval.expires_at: break-glass must be time-bound")
    else:
        if category == "BREAK_GLASS":
            found.append(
                "approval: BREAK_GLASS category requires a BREAK_GLASS decision"
            )
        if not ids:
            found.append("approval.approver_ids: approver identity required")
        if actor.get("id") in ids:
            found.append("approval.approver_ids: self-approval is not allowed")
    return found


def validate(record: object) -> dict[str, Any]:
    """Return ``record`` when compliant, else raise with every problem found."""
    found = problems(record)
    if found:
        raise AuditRecordError("; ".join(found))
    return cast(dict[str, Any], record)


def canonical_bytes(record: Mapping[str, Any]) -> bytes:
    return json.dumps(
        record, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def digest(record: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_bytes(record)).hexdigest()
