"""WP-HITL-002: exact proposal, plan, world and operational revision binding."""

from dataclasses import replace

import pytest
from cap_approval_binding import (
    ApprovalBindingError,
    ApprovalRequestBinding,
    BindingStatus,
    compare_approval_binding,
)


def binding(**updates: object) -> ApprovalRequestBinding:
    value: dict[str, object] = {
        "action_proposal_id": "proposal-1",
        "proposal_revision": "proposal-r1",
        "recovery_plan_id": "plan-1",
        "recovery_plan_content_digest": "sha256:plan-r1",
        "schedule_candidate_id": "candidate-1",
        "world_id": "world-primary",
        "base_revision": "state-r7",
    }
    value.update(updates)
    return ApprovalRequestBinding(**value)  # type: ignore[arg-type]


def test_binding_round_trip_preserves_opaque_values() -> None:
    original = binding(
        action_proposal_id="proposal:Å-1",
        proposal_revision="rev/a",
        world_id="World-Primary",
        base_revision="state:0007",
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
        ("world_id", None),
        ("base_revision", "state r7"),
        ("recovery_plan_content_digest", None),
    ],
)
def test_malformed_or_partial_binding_fails_closed(field: str, value: object) -> None:
    with pytest.raises(ApprovalBindingError):
        binding(**{field: value})


def test_unknown_or_missing_mapping_fields_fail_closed() -> None:
    mapping = binding().to_mapping()

    with pytest.raises(ApprovalBindingError):
        ApprovalRequestBinding.from_mapping({**mapping, "unused": "value"})
    with pytest.raises(ApprovalBindingError):
        ApprovalRequestBinding.from_mapping(
            {key: value for key, value in mapping.items() if key != "world_id"}
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("action_proposal_id", "proposal-2"),
        ("proposal_revision", "proposal-r2"),
        ("recovery_plan_id", "plan-2"),
        ("recovery_plan_content_digest", "sha256:plan-r2"),
        ("schedule_candidate_id", "candidate-2"),
        ("world_id", "world-counterfactual"),
        ("base_revision", "state-r8"),
    ],
)
def test_revision_world_or_state_change_supersedes_approval(
    field: str, value: object
) -> None:
    approved = binding()
    current = replace(approved, **{field: value})

    result = compare_approval_binding(approved, current)

    assert result.status is BindingStatus.SUPERSEDED
    assert result.requires_replacement_request
    assert result.mismatched_fields == (field,)


def test_proposal_identity_change_requires_replacement_request() -> None:
    result = compare_approval_binding(
        binding(), binding(action_proposal_id="proposal-2")
    )

    assert result.status is BindingStatus.SUPERSEDED
    assert result.mismatched_fields == ("action_proposal_id",)
