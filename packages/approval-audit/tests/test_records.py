from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from cap_approval_audit import (
    ActionOutcome,
    ActorContext,
    ActorType,
    ApprovalDecision,
    ApprovalRecord,
    ApprovalRecordError,
    RevisionBindingSnapshot,
    SubjectReference,
)

PROPOSED = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
DECIDED = PROPOSED + timedelta(seconds=5)


def binding(**overrides: object) -> RevisionBindingSnapshot:
    values: dict[str, object] = {
        "action_proposal_id": "proposal-41",
        "proposal_revision": "rev-8",
        "recovery_plan_id": "plan-12",
        "content_digest": "sha256:" + "b" * 64,
        "schedule_candidate_id": "candidate-2",
        "world_id": "world-primary-1",
        "base_revision": "core-revision-33",
    }
    values.update(overrides)
    return RevisionBindingSnapshot.capture(values)


def record(**overrides: object) -> ApprovalRecord:
    values: dict[str, object] = {
        "approval_record_id": "approval-record-1",
        "approval_request_id": "approval-request-9",
        "action_class": "ScrapComponent",
        "subject": SubjectReference("SerializedComponent", "component-7"),
        "proposal_ref": "proposal-41",
        "plan_ref": "plan-12",
        "plan_sha256": "b" * 64,
        "decision": ApprovalDecision.APPROVED,
        "decision_reason": "Reviewed evidence and bound recovery context",
        "actor": ActorContext("keycloak:user-2", ActorType.HUMAN, "Quality", "L3"),
        "policy_ref": "authority-policy",
        "policy_version": "policy-4",
        "policy_result": "HUMAN_REQUIRED",
        "revision_binding": binding(),
        "world_id": "world-primary-1",
        "environment_id": "integration",
        "proposed_at": PROPOSED,
        "decided_at": DECIDED,
    }
    values.update(overrides)
    return ApprovalRecord(**values)  # type: ignore[arg-type]


def test_record_preserves_decision_subject_and_revision_binding() -> None:
    item = record()
    payload = item.payload()
    binding_payload = payload["revision_binding"]
    assert isinstance(binding_payload, dict)

    assert payload["decision"] == "APPROVED"
    assert payload["subject"] == {
        "kind": "SerializedComponent",
        "subject_id": "component-7",
    }
    assert binding_payload["sha256"] == item.revision_binding.sha256
    assert payload["world_id"] == "world-primary-1"
    assert item.sha256 == hashlib.sha256(item.canonical_json().encode()).hexdigest()


def test_binding_capture_is_stable_and_detached_from_caller_mapping() -> None:
    source: dict[str, object] = {"world_id": "world-primary-1", "base_revision": "r1"}
    captured = RevisionBindingSnapshot.capture(source)
    source["base_revision"] = "r2"

    assert captured.as_object()["base_revision"] == "r1"
    assert (
        captured.sha256
        == RevisionBindingSnapshot.capture(
            {"base_revision": "r1", "world_id": "world-primary-1"}
        ).sha256
    )


@pytest.mark.parametrize("value", [{}, {"x": object()}, {1: "not a string key"}])
def test_binding_rejects_empty_or_non_json_values(value: dict[object, object]) -> None:
    with pytest.raises(ApprovalRecordError):
        RevisionBindingSnapshot.capture(value)  # type: ignore[arg-type]


def test_record_rejects_world_mismatch_with_exact_binding() -> None:
    with pytest.raises(ApprovalRecordError, match="WorldID"):
        record(world_id="world-counterfactual-2")


@pytest.mark.parametrize(
    "revision_binding",
    [
        binding(proposal_id="proposal-other"),
        binding(recovery_plan_id="plan-other"),
        binding(content_digest="sha256:" + "c" * 64),
    ],
)
def test_record_rejects_references_that_differ_from_exact_binding(
    revision_binding: RevisionBindingSnapshot,
) -> None:
    with pytest.raises(ApprovalRecordError, match="differs from its exact"):
        record(revision_binding=revision_binding)


def test_record_rejects_naive_or_reversed_decision_timestamps() -> None:
    with pytest.raises(ApprovalRecordError, match="timezone"):
        record(decided_at=datetime(2026, 12, 8, 10, 0))
    with pytest.raises(ApprovalRecordError, match="precedes"):
        record(decided_at=PROPOSED - timedelta(seconds=1))


def test_rejected_decision_cannot_carry_execution_effects() -> None:
    with pytest.raises(ApprovalRecordError, match="non-approved"):
        record(
            decision=ApprovalDecision.REJECTED,
            action_outcome=ActionOutcome.COMMAND_ISSUED,
            command_ref="command-2",
            command_version="v1",
            command_sha256="c" * 64,
            executed_at=DECIDED + timedelta(seconds=1),
        )


def test_verified_effect_requires_command_effect_and_verification_bindings() -> None:
    item = record(
        action_outcome=ActionOutcome.EFFECT_VERIFIED,
        command_ref="command-2",
        command_version="command.v1",
        command_sha256="c" * 64,
        executed_at=DECIDED + timedelta(seconds=1),
        effect_ref="core-effect-5",
        effect_at=DECIDED + timedelta(seconds=2),
        verification_ref="effect-verification-1",
        verified_at=DECIDED + timedelta(seconds=3),
    )
    assert item.payload()["verification_ref"] == "effect-verification-1"

    with pytest.raises(ApprovalRecordError, match="verification"):
        record(
            action_outcome=ActionOutcome.EFFECT_VERIFIED,
            command_ref="command-2",
            command_version="command.v1",
            command_sha256="c" * 64,
            executed_at=DECIDED + timedelta(seconds=1),
            effect_ref="core-effect-5",
            effect_at=DECIDED + timedelta(seconds=2),
        )


def test_command_reference_requires_version_and_payload_digest() -> None:
    with pytest.raises(ApprovalRecordError, match="version"):
        record(
            action_outcome=ActionOutcome.COMMAND_ISSUED,
            command_ref="command-2",
            executed_at=DECIDED + timedelta(seconds=1),
        )


def test_plan_reference_requires_content_digest() -> None:
    with pytest.raises(ApprovalRecordError, match="plan reference"):
        record(plan_sha256=None)
