# pyright: reportMissingTypeStubs=false

"""WP-HITL-002: exact proposal, plan, material, world and authority binding."""

from dataclasses import replace

import pytest
from cap_approval_binding import (
    ApprovalAuthorityBinding,
    ApprovalBindingError,
    ApprovalQuorumStatus,
    ApprovalRequestBinding,
    BindingStatus,
    compare_approval_binding,
    evaluate_dual_approval_quorum,
)


def authority(**updates: object) -> ApprovalAuthorityBinding:
    value: dict[str, object] = {
        "risk_class": "DR-1",
        "policy_id": "CAP-AUTHORITY",
        "policy_version": "1.0.0",
        "action_id": "ActivateSchedule",
        "action_version": 1,
        "variant": "INCIDENT_OR_UNCLASSIFIED",
        "authority_level": "L3",
        "decision": "HUMAN_REQUIRED",
        "reason_code": "APPROVAL_REQUIRED",
        "hard_human_required": False,
        "dual_approval_required": False,
        "required_approver_roles": ("MANUFACTURING_OPERATIONS",),
        "required_approval_count": 1,
    }
    value.update(updates)
    return ApprovalAuthorityBinding(**value)  # type: ignore[arg-type]


def binding(**updates: object) -> ApprovalRequestBinding:
    value: dict[str, object] = {
        "action_proposal_id": "proposal-1",
        "proposal_revision": "proposal-r1",
        "recovery_plan_id": "plan-1",
        "recovery_plan_content_digest": "sha256:plan-r1",
        "schedule_candidate_id": "candidate-1",
        "target": "lot-17",
        "world_id": "world-primary",
        "base_revision": "state-r7",
        "decision_context_version": "decision-context-r1",
        "authority": authority(),
    }
    value.update(updates)
    return ApprovalRequestBinding(**value)  # type: ignore[arg-type]


def test_binding_round_trip_preserves_exact_context_and_authority() -> None:
    original = binding(
        action_proposal_id="proposal:Å-1",
        proposal_revision="rev/a",
        target="lot:00017",
        world_id="World-Primary",
        base_revision="state:0007",
        decision_context_version="ctx:sha256:abc",
    )

    decoded = ApprovalRequestBinding.from_mapping(original.to_mapping())

    assert decoded == original
    assert compare_approval_binding(original, decoded).status is BindingStatus.CURRENT


def test_plan_fields_are_explicitly_null_when_no_plan_is_involved() -> None:
    value = binding(
        recovery_plan_id=None,
        recovery_plan_content_digest=None,
        schedule_candidate_id=None,
    )

    assert ApprovalRequestBinding.from_mapping(value.to_mapping()) == value


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("action_proposal_id", ""),
        ("proposal_revision", "  "),
        ("target", "lot 17"),
        ("world_id", None),
        ("base_revision", "state r7"),
        ("decision_context_version", ""),
        ("recovery_plan_content_digest", None),
    ],
)
def test_malformed_or_partial_binding_fails_closed(field: str, value: object) -> None:
    with pytest.raises(ApprovalBindingError):
        binding(**{field: value})


def test_unknown_or_missing_binding_fields_fail_closed() -> None:
    mapping = binding().to_mapping()

    with pytest.raises(ApprovalBindingError):
        ApprovalRequestBinding.from_mapping({**mapping, "unused": "value"})
    with pytest.raises(ApprovalBindingError):
        ApprovalRequestBinding.from_mapping(
            {key: value for key, value in mapping.items() if key != "world_id"}
        )
    with pytest.raises(ApprovalBindingError):
        ApprovalRequestBinding.from_mapping({**mapping, "authority": "HUMAN_REQUIRED"})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("risk_class", "DR-2"),
        ("policy_id", "CAP-AUTHORITY-ALT"),
        ("policy_version", "2.0.0"),
        ("action_id", "ReleaseMaterialHold"),
        ("action_version", 2),
        ("variant", "QUALITY_OR_ENGINEERING"),
        ("authority_level", "L2"),
        ("reason_code", "HARD_HUMAN_REQUIRED"),
        ("hard_human_required", True),
        ("required_approver_roles", ("QUALITY",)),
        ("required_approval_count", 2),
    ],
)
def test_authority_change_supersedes_approval(field: str, value: object) -> None:
    approved = binding()
    current = replace(approved, authority=replace(approved.authority, **{field: value}))

    result = compare_approval_binding(approved, current)

    assert result.status is BindingStatus.SUPERSEDED
    assert result.requires_replacement_request
    assert result.mismatched_fields == (f"authority.{field}",)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("action_proposal_id", "proposal-2"),
        ("proposal_revision", "proposal-r2"),
        ("recovery_plan_id", "plan-2"),
        ("recovery_plan_content_digest", "sha256:plan-r2"),
        ("schedule_candidate_id", "candidate-2"),
        ("target", "lot-18"),
        ("world_id", "world-counterfactual"),
        ("base_revision", "state-r8"),
        ("decision_context_version", "decision-context-r2"),
    ],
)
def test_material_identity_or_revision_change_supersedes_approval(
    field: str, value: object
) -> None:
    approved = binding()
    current = replace(approved, **{field: value})

    result = compare_approval_binding(approved, current)

    assert result.status is BindingStatus.SUPERSEDED
    assert result.requires_replacement_request
    assert result.mismatched_fields == (field,)


def test_decision_context_version_invalidates_any_material_context_change() -> None:
    approved = binding()
    current = replace(approved, decision_context_version="material-context-r2")

    result = compare_approval_binding(approved, current)

    assert result.status is BindingStatus.SUPERSEDED
    assert result.mismatched_fields == ("decision_context_version",)


def test_dual_approval_requires_two_distinct_approval_slots() -> None:
    result = authority(
        decision="DUAL_APPROVAL_REQUIRED",
        hard_human_required=True,
        dual_approval_required=True,
        required_approver_roles=("QUALITY", "MANUFACTURING_OPERATIONS"),
        required_approval_count=2,
    )

    assert result.dual_approval_required
    assert result.required_approval_count == 2
    with pytest.raises(ApprovalBindingError, match="distinct hard-human role slots"):
        authority(
            decision="DUAL_APPROVAL_REQUIRED",
            dual_approval_required=True,
            required_approval_count=1,
        )
    with pytest.raises(ApprovalBindingError, match="distinct hard-human role slots"):
        authority(
            decision="DUAL_APPROVAL_REQUIRED",
            hard_human_required=False,
            dual_approval_required=True,
            required_approver_roles=("QUALITY", "MANUFACTURING_OPERATIONS"),
            required_approval_count=2,
        )


def test_changed_policy_decision_and_quorum_supersede_approval() -> None:
    approved = binding()
    current = replace(
        approved,
        authority=authority(
            decision="DUAL_APPROVAL_REQUIRED",
            hard_human_required=True,
            dual_approval_required=True,
            required_approver_roles=("QUALITY", "MANUFACTURING_OPERATIONS"),
            required_approval_count=2,
        ),
    )

    result = compare_approval_binding(approved, current)

    assert result.status is BindingStatus.SUPERSEDED
    assert result.mismatched_fields == (
        "authority.decision",
        "authority.hard_human_required",
        "authority.dual_approval_required",
        "authority.required_approver_roles",
        "authority.required_approval_count",
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("risk_class", ""),
        ("policy_version", "TBD"),
        ("action_version", True),
        ("authority_level", "L5"),
        ("decision", "AUTO_ALLOWED"),
        ("required_approver_roles", ()),
        ("required_approver_roles", ("QUALITY", "QUALITY")),
        ("required_approval_count", 0),
        ("dual_approval_required", "false"),
    ],
)
def test_invalid_authority_context_fails_closed(field: str, value: object) -> None:
    with pytest.raises(ApprovalBindingError):
        authority(**{field: value})


def test_authority_mapping_rejects_missing_and_unknown_fields() -> None:
    mapping = authority().to_mapping()

    with pytest.raises(ApprovalBindingError):
        ApprovalAuthorityBinding.from_mapping({**mapping, "untrusted": "value"})
    with pytest.raises(ApprovalBindingError):
        ApprovalAuthorityBinding.from_mapping(
            {key: value for key, value in mapping.items() if key != "policy_version"}
        )


def dual_binding() -> ApprovalRequestBinding:
    return binding(
        authority=authority(
            action_id="ReleaseMachineIsolation",
            policy_version="1.1.0",
            variant="RETURN_TO_SERVICE",
            decision="DUAL_APPROVAL_REQUIRED",
            hard_human_required=True,
            dual_approval_required=True,
            required_approver_roles=(
                "EQUIPMENT_MAINTENANCE",
                "MANUFACTURING_OPERATIONS",
            ),
            required_approval_count=2,
        )
    )


def approval_record(
    *,
    principal_id: str,
    role: str,
    actor_type: str = "HUMAN",
    approval_request_id: str = "request-1",
    decision: str = "APPROVED",
    binding_sha256: str = "a" * 64,
    session_id: str = "session-1",
) -> object:
    from types import SimpleNamespace

    actor = SimpleNamespace(
        principal_id=principal_id,
        actor_type=actor_type,
        role=role,
        session_id=session_id,
    )
    return SimpleNamespace(
        approval_request_id=approval_request_id,
        decision=decision,
        actor=actor,
        revision_binding=SimpleNamespace(sha256=binding_sha256),
    )


def evaluate_quorum(records: list[object]):
    return evaluate_dual_approval_quorum(
        binding=dual_binding(),
        approval_request_id="request-1",
        requester_principal_id="requester-1",
        request_binding_sha256="a" * 64,
        records=records,  # type: ignore[arg-type]
    )


def test_dual_quorum_requires_distinct_humans_in_both_configured_roles() -> None:
    result = evaluate_quorum(
        [
            approval_record(principal_id="approver-1", role="EQUIPMENT_MAINTENANCE"),
            approval_record(
                principal_id="approver-2",
                role="MANUFACTURING_OPERATIONS",
                session_id="session-2",
            ),
        ]
    )

    assert result.status is ApprovalQuorumStatus.APPROVED
    assert result.approved_count == 2
    assert result.satisfied_roles == (
        "EQUIPMENT_MAINTENANCE",
        "MANUFACTURING_OPERATIONS",
    )


def test_dual_quorum_is_pending_until_both_roles_approve() -> None:
    result = evaluate_quorum(
        [approval_record(principal_id="approver-1", role="EQUIPMENT_MAINTENANCE")]
    )

    assert result.status is ApprovalQuorumStatus.PENDING
    assert result.missing_roles == ("MANUFACTURING_OPERATIONS",)


def test_same_identity_cannot_fill_both_roles_across_sessions() -> None:
    result = evaluate_quorum(
        [
            approval_record(principal_id="approver-1", role="EQUIPMENT_MAINTENANCE"),
            approval_record(
                principal_id="approver-1",
                role="MANUFACTURING_OPERATIONS",
                session_id="different-session",
            ),
        ]
    )

    assert result.status is ApprovalQuorumStatus.INVALID
    assert "DUPLICATE_APPROVER_IDENTITY" in result.reason_codes


@pytest.mark.parametrize(
    ("record_kwargs", "reason"),
    [
        (
            {"principal_id": "requester-1", "role": "EQUIPMENT_MAINTENANCE"},
            "SELF_APPROVAL_FORBIDDEN",
        ),
        (
            {
                "principal_id": "service-1",
                "role": "EQUIPMENT_MAINTENANCE",
                "actor_type": "SERVICE",
            },
            "HUMAN_APPROVER_REQUIRED",
        ),
        (
            {"principal_id": "approver-1", "role": "QUALITY"},
            "APPROVER_ROLE_UNAUTHORIZED",
        ),
        (
            {
                "principal_id": "approver-1",
                "role": "EQUIPMENT_MAINTENANCE",
                "approval_request_id": "another-request",
            },
            "APPROVAL_REQUEST_MISMATCH",
        ),
        (
            {
                "principal_id": "approver-1",
                "role": "EQUIPMENT_MAINTENANCE",
                "binding_sha256": "b" * 64,
            },
            "APPROVAL_BINDING_MISMATCH",
        ),
        (
            {
                "principal_id": "approver-1",
                "role": "EQUIPMENT_MAINTENANCE",
                "decision": "REJECTED",
            },
            "APPROVAL_NOT_APPROVED",
        ),
    ],
)
def test_dual_quorum_rejects_invalid_or_unbound_approval_records(
    record_kwargs: dict[str, str], reason: str
) -> None:
    record = approval_record(**record_kwargs)

    result = evaluate_quorum([record])

    assert result.status is ApprovalQuorumStatus.INVALID
    assert reason in result.reason_codes
