# pyright: reportMissingTypeStubs=false

"""WP-HITL-002: exact proposal, plan, material, world and authority binding."""

from dataclasses import replace

import pytest
from cap_approval_binding import (
    ApprovalAuthorityBinding,
    ApprovalBindingError,
    ApprovalRequestBinding,
    BindingStatus,
    compare_approval_binding,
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
        dual_approval_required=True,
        required_approver_roles=("QUALITY", "MANUFACTURING_OPERATIONS"),
        required_approval_count=2,
    )

    assert result.dual_approval_required
    assert result.required_approval_count == 2
    with pytest.raises(ApprovalBindingError, match="two distinct approvals"):
        authority(
            decision="DUAL_APPROVAL_REQUIRED",
            dual_approval_required=True,
            required_approval_count=1,
        )


def test_changed_policy_decision_and_quorum_supersede_approval() -> None:
    approved = binding()
    current = replace(
        approved,
        authority=authority(
            decision="DUAL_APPROVAL_REQUIRED",
            dual_approval_required=True,
            required_approver_roles=("QUALITY", "MANUFACTURING_OPERATIONS"),
            required_approval_count=2,
        ),
    )

    result = compare_approval_binding(approved, current)

    assert result.status is BindingStatus.SUPERSEDED
    assert result.mismatched_fields == (
        "authority.decision",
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
