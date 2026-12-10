from __future__ import annotations

import copy
import uuid
from typing import Any

import pytest

BASE: dict[str, Any] = {
    "schema": "cap.protected-action-audit/v1",
    "record_id": "00000000-0000-4000-8000-000000000001",
    "category": "PROTECTED_COMMAND",
    "action_id": "ACT-hold-lot-0042",
    "actor": {"id": "svc-automation", "type": "SERVICE", "role": "AUTOMATION_EXECUTOR"},
    "proposal": {
        "proposal_id": "PROP-17",
        "source": "AI",
        "summary": "hold lot L-0042",
    },
    "plan": {
        "action": "PLACE_MATERIAL_HOLD",
        "target": "lot:L-0042",
        "payload_sha256": "a" * 64,
        "version": 3,
    },
    "approval": {
        "decision": "APPROVED",
        "approver_ids": ["user-quality-lead"],
        "reason": "excursion containment",
        "decided_at": "2026-12-11T08:00:00Z",
    },
    "policy": {"policy_id": "AP-HOLD-001", "result": "ALLOW", "authority_level": "L2"},
    "command": {"command_id": "CMD-9001", "type": "PlaceMaterialHold"},
    "effect": {"status": "VERIFIED", "observed": "lot L-0042 hold ACTIVE"},
    "verification": {"method": "core-readback", "evidence": "core:hold:H-77"},
    "timestamps": {
        "proposed_at": "2026-12-11T07:55:00Z",
        "approved_at": "2026-12-11T08:00:00Z",
        "executed_at": "2026-12-11T08:00:05Z",
        "verified_at": "2026-12-11T08:00:07.250Z",
    },
    "revisions": [],
    "world": {"world_id": "W-PRIMARY", "kind": "PRIMARY"},
    "environment_id": "integration-host",
    "correlation_id": "corr-7f3a",
}


def make(**changes: Any) -> dict[str, Any]:
    record = copy.deepcopy(BASE)
    record["record_id"] = str(uuid.uuid4())
    record.update(changes)
    return record


@pytest.fixture
def record() -> dict[str, Any]:
    return make()
