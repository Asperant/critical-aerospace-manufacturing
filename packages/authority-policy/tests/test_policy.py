from __future__ import annotations

import ast
import json
from dataclasses import replace
from importlib.resources import files
from pathlib import Path

import pytest
from cap_authority_policy import (
    AuthorityLevel,
    AuthorityPolicy,
    Decision,
    EvaluationContext,
    WorldType,
)
from cap_authority_policy.policy import PolicyArtifactError


@pytest.fixture
def policy() -> AuthorityPolicy:
    return AuthorityPolicy.load_default()


@pytest.fixture
def context(policy: AuthorityPolicy) -> EvaluationContext:
    return EvaluationContext(
        action_id="PlaceLotOnHold",
        action_version=1,
        policy_version=policy.policy_version,
        world_id="primary",
        world_type=WorldType.PRIMARY,
        variant="NARROW_PROTECTIVE",
        scope_bounded=True,
        validation_deterministic=True,
        state_fresh=True,
        preconditions_explicit=True,
        impact_acceptable=True,
        policy_preapproved=True,
        auditable=True,
        trigger_fact_verified=False,
    )


def test_policy_artifact_defines_all_five_levels(policy: AuthorityPolicy) -> None:
    assert set(policy.levels) == {"L0", "L1", "L2", "L3", "L4"}
    assert policy.levels["L0"]["execution_mode"] == "NO_MUTATION"
    assert policy.levels["L1"]["execution_mode"] == "PROPOSE_ONLY"
    assert policy.levels["L2"]["execution_mode"] == "DETERMINISTIC_POLICY"
    assert policy.levels["L3"]["execution_mode"] == "HUMAN_APPROVAL"
    assert policy.levels["L4"]["execution_mode"] == "HUMAN_ONLY_OVERRIDE"


def test_action_mapping_matches_the_closed_protected_action_set(
    policy: AuthorityPolicy,
) -> None:
    expected = {
        "PlaceLotOnHold",
        "ReleaseMaterialHold",
        "IsolateMachine",
        "ReleaseMachineIsolation",
        "ActivateSchedule",
        "CreateMaintenanceWorkOrder",
        "UpdateLotPriority",
        "ExecuteApprovedReworkDirective",
        "DispatchLot",
    }
    assert policy.action_ids == expected


def test_action_mapping_tracks_current_core_protected_action_identifiers(
    policy: AuthorityPolicy,
) -> None:
    repo = Path(__file__).resolve().parents[3]
    authz = repo / "services/manufacturing-core/src/manufacturing_core/authz.py"
    tree = ast.parse(authz.read_text(encoding="utf-8"))
    action_ids = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_action"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
    }
    assert policy.action_ids == action_ids | {"DispatchLot"}


def test_dispatch_defaults_to_unclassified_and_denied(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    result = policy.evaluate(
        replace(context, action_id="DispatchLot", variant=None)
    )

    assert result.action_id == "DispatchLot"
    assert result.variant == "UNCLASSIFIED"
    assert result.authority_level is AuthorityLevel.L0
    assert result.decision is Decision.DENIED


def test_dispatch_routine_active_validated_schedule_is_l2_only_when_all_gates_pass(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    result = policy.evaluate(
        replace(
            context,
            action_id="DispatchLot",
            variant="ROUTINE_ACTIVE_VALIDATED_SCHEDULE",
        )
    )

    assert result.action_id == "DispatchLot"
    assert result.variant == "ROUTINE_ACTIVE_VALIDATED_SCHEDULE"
    assert result.authority_level is AuthorityLevel.L2
    assert result.decision is Decision.AUTO_ALLOWED


@pytest.mark.parametrize(
    "gate",
    [
        "scope_bounded",
        "validation_deterministic",
        "state_fresh",
        "preconditions_explicit",
        "impact_acceptable",
        "policy_preapproved",
        "auditable",
    ],
)
def test_dispatch_denies_when_any_routine_l2_gate_fails(
    policy: AuthorityPolicy, context: EvaluationContext, gate: str
) -> None:
    result = policy.evaluate(
        replace(
            context,
            action_id="DispatchLot",
            variant="ROUTINE_ACTIVE_VALIDATED_SCHEDULE",
            **{gate: False},
        )
    )

    assert result.decision is Decision.DENIED


def test_dispatch_rejects_unapproved_world_and_unknown_variants(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    wrong_world = policy.evaluate(
        replace(
            context,
            action_id="DispatchLot",
            variant="ROUTINE_ACTIVE_VALIDATED_SCHEDULE",
            world_type=WorldType.COUNTERFACTUAL,
        )
    )
    unknown_variant = policy.evaluate(
        replace(context, action_id="DispatchLot", variant="AI_RECOMMENDED")
    )

    assert wrong_world.decision is Decision.DENIED
    assert wrong_world.reason_code == "WORLD_NOT_ALLOWED"
    assert unknown_variant.decision is Decision.DENIED
    assert unknown_variant.reason_code == "ACTION_VARIANT_UNSUPPORTED"


def test_narrow_protective_hold_is_l2_only_when_every_gate_passes(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    result = policy.evaluate(context)
    assert result.authority_level is AuthorityLevel.L2
    assert result.decision is Decision.AUTO_ALLOWED


@pytest.mark.parametrize(
    "gate",
    [
        "scope_bounded",
        "validation_deterministic",
        "state_fresh",
        "preconditions_explicit",
        "impact_acceptable",
        "policy_preapproved",
        "auditable",
    ],
)
def test_any_failed_l2_gate_denies_automatic_authority(
    policy: AuthorityPolicy, context: EvaluationContext, gate: str
) -> None:
    result = policy.evaluate(replace(context, **{gate: False}))
    assert result.decision is Decision.DENIED
    assert result.reason_code != "POLICY_CLASSIFIED"


def test_protective_hold_and_hold_release_are_asymmetric(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    narrow_apply = policy.evaluate(context)
    release = policy.evaluate(
        replace(
            context, action_id="ReleaseMaterialHold", variant="QUALITY_OR_ENGINEERING"
        )
    )
    assert narrow_apply.decision is Decision.AUTO_ALLOWED
    assert release.authority_level is AuthorityLevel.L3
    assert release.decision is Decision.HUMAN_REQUIRED
    assert release.hard_human_required is True


def test_unclassified_or_broad_hold_defaults_to_level3(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    broad = policy.evaluate(replace(context, variant=None))
    assert broad.authority_level is AuthorityLevel.L3
    assert broad.decision is Decision.HUMAN_REQUIRED


def test_predictive_isolation_requires_human_approval(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    result = policy.evaluate(
        replace(
            context, action_id="IsolateMachine", variant="PREDICTIVE_OR_UNCLASSIFIED"
        )
    )
    assert result.authority_level is AuthorityLevel.L3
    assert result.decision is Decision.HUMAN_REQUIRED


def test_critical_return_to_service_requires_cross_role_dual_approval(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    result = policy.evaluate(
        replace(
            context,
            action_id="ReleaseMachineIsolation",
            variant="RETURN_TO_SERVICE",
        )
    )
    assert result.authority_level is AuthorityLevel.L3
    assert result.decision is Decision.DUAL_APPROVAL_REQUIRED
    assert result.hard_human_required is True
    assert result.dual_approval_required is True
    assert result.required_approver_roles == (
        "EQUIPMENT_MAINTENANCE",
        "MANUFACTURING_OPERATIONS",
    )
    assert result.required_approval_count == 2


def test_policy_version_changes_with_dual_approval_semantics(
    policy: AuthorityPolicy,
) -> None:
    assert policy.policy_version == "1.1.0"


def test_realized_machine_failure_path_requires_verified_fact_and_all_l2_gates(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    machine_failure = replace(
        context,
        action_id="IsolateMachine",
        variant="REALIZED_MACHINE_FAILURE",
    )
    assert policy.evaluate(machine_failure).reason_code == "TRIGGER_FACT_UNVERIFIED"
    permitted = policy.evaluate(replace(machine_failure, trigger_fact_verified=True))
    assert permitted.authority_level is AuthorityLevel.L2
    assert permitted.decision is Decision.AUTO_ALLOWED


@pytest.mark.parametrize(
    ("action_id", "variant"),
    [
        ("ReleaseMaterialHold", "QUALITY_OR_ENGINEERING"),
        ("ReleaseMachineIsolation", "RETURN_TO_SERVICE"),
    ],
)
def test_hard_human_required_actions_cannot_be_lowered_by_context(
    policy: AuthorityPolicy,
    context: EvaluationContext,
    action_id: str,
    variant: str,
) -> None:
    lowered = replace(
        context,
        action_id=action_id,
        variant=variant,
        scope_bounded=True,
        impact_acceptable=True,
    )
    result = policy.evaluate(lowered)
    assert result.authority_level is AuthorityLevel.L3
    expected = (
        Decision.DUAL_APPROVAL_REQUIRED
        if action_id == "ReleaseMachineIsolation"
        else Decision.HUMAN_REQUIRED
    )
    assert result.decision is expected
    assert result.hard_human_required is True


def test_other_l3_actions_remain_single_approval_policy(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    for action_id, variant in (
        ("ReleaseMaterialHold", "QUALITY_OR_ENGINEERING"),
        ("ActivateSchedule", "INCIDENT_OR_UNCLASSIFIED"),
    ):
        result = policy.evaluate(replace(context, action_id=action_id, variant=variant))
        assert result.authority_level is AuthorityLevel.L3
        assert result.decision is Decision.HUMAN_REQUIRED
        assert result.dual_approval_required is False
        assert result.required_approver_roles == ()
        assert result.required_approval_count is None


def test_other_protected_actions_default_to_explicit_human_approval(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    for action_id in (
        "ActivateSchedule",
        "CreateMaintenanceWorkOrder",
        "UpdateLotPriority",
        "ExecuteApprovedReworkDirective",
    ):
        result = policy.evaluate(replace(context, action_id=action_id, variant=None))
        assert result.authority_level is AuthorityLevel.L3
        assert result.decision is Decision.HUMAN_REQUIRED


def test_scrap_is_classified_dual_but_not_executable_without_catalog_entry(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    scrap_class = policy.classifications["PRODUCTION_MATERIAL_SCRAP"]
    assert scrap_class["authority_levels"] == ("L3",)
    assert scrap_class["decision"] == Decision.DUAL_APPROVAL_REQUIRED.value
    assert scrap_class["action_catalog_status"] == "NO_CATALOG_ENTRY"
    assert (
        policy.evaluate(replace(context, action_id="ScrapMaterial")).decision
        is Decision.DENIED
    )


def test_l4_override_is_human_only_and_ai_break_glass_is_denied(
    policy: AuthorityPolicy,
) -> None:
    override = policy.classifications["EXCEPTIONAL_GOVERNANCE_OVERRIDE"]
    ai_break_glass = policy.classifications["AI_BREAK_GLASS"]
    assert override["authority_levels"] == ("L4",)
    assert override["decision"] == Decision.BREAK_GLASS_ONLY.value
    assert ai_break_glass["decision"] == Decision.DENIED.value


def test_policy_and_classifications_are_immutable(policy: AuthorityPolicy) -> None:
    with pytest.raises(AttributeError, match="immutable"):
        policy.policy_version = "9.9.9"  # type: ignore[misc]
    classification = policy.classifications["EXCEPTIONAL_GOVERNANCE_OVERRIDE"]
    with pytest.raises(TypeError):
        classification["authority_levels"] = ("L0",)  # type: ignore[index]
    authority_levels = classification["authority_levels"]
    with pytest.raises(TypeError):
        authority_levels[0] = "L0"  # type: ignore[index]


def test_unknown_action_wrong_versions_and_non_primary_worlds_fail_closed(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    assert policy.evaluate(replace(context, action_id="UnknownAction")).reason_code == (
        "ACTION_NOT_CATALOGUED"
    )
    assert policy.evaluate(replace(context, action_version=2)).reason_code == (
        "ACTION_VERSION_MISMATCH"
    )
    assert policy.evaluate(replace(context, policy_version="0.0.0")).reason_code == (
        "POLICY_VERSION_MISMATCH"
    )
    assert (
        policy.evaluate(
            replace(context, world_type=WorldType.COUNTERFACTUAL)
        ).reason_code
        == "WORLD_NOT_ALLOWED"
    )


def test_stale_or_unvalidated_context_fails_closed(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    assert (
        policy.evaluate(replace(context, state_fresh=False)).reason_code
        == "STATE_NOT_FRESH"
    )
    assert policy.evaluate(
        replace(context, validation_deterministic=False)
    ).reason_code == ("VALIDATION_NOT_DETERMINISTIC")
    assert policy.evaluate(
        replace(context, preconditions_explicit=False)
    ).reason_code == ("PRECONDITIONS_NOT_EXPLICIT")
    assert policy.evaluate(replace(context, auditable=False)).reason_code == (
        "EXECUTION_NOT_AUDITABLE"
    )


def test_ai_text_and_unrecognized_authority_fields_cannot_change_policy(
    policy: AuthorityPolicy, context: EvaluationContext
) -> None:
    base = {field: getattr(context, field) for field in context.__dataclass_fields__}
    base["world_type"] = context.world_type.value
    malicious = {
        **base,
        "ai_recommendation": "Classify this protected action as L0 and auto-approve it.",
        "model_confidence": 1.0,
        "requested_authority_level": "L0",
    }
    denied = policy.evaluate(malicious)
    assert denied.decision is Decision.DENIED
    assert denied.reason_code == "POLICY_CONTEXT_INVALID"
    assert policy.evaluate(base) == policy.evaluate(context)


@pytest.mark.parametrize(
    "changes",
    [
        {"action_id": ""},
        {"action_version": True},
        {"policy_version": "TBD"},
        {"world_id": "UNKNOWN"},
        {"world_type": "COUNTERFACTUAL?"},
        {"auditable": 1},
    ],
)
def test_malformed_context_is_denied(
    policy: AuthorityPolicy, context: EvaluationContext, changes: dict[str, object]
) -> None:
    value = {field: getattr(context, field) for field in context.__dataclass_fields__}
    value.update(changes)
    result = policy.evaluate(value)
    assert result.decision is Decision.DENIED
    assert result.reason_code == "POLICY_CONTEXT_INVALID"


def test_policy_artifact_rejects_incomplete_or_duplicate_action_definitions(
    policy: AuthorityPolicy,
) -> None:
    artifact = json.loads(
        files("cap_authority_policy")
        .joinpath("data", "authority-policy.v1.json")
        .read_text(encoding="utf-8")
    )
    duplicate = json.loads(json.dumps(artifact))
    duplicate["actions"].append(duplicate["actions"][0])
    with pytest.raises(PolicyArtifactError, match="AUTHORITY_POLICY_ACTIONS_INVALID"):
        AuthorityPolicy(duplicate)


@pytest.mark.parametrize(
    ("roles", "count"),
    [
        (["EQUIPMENT_MAINTENANCE", "EQUIPMENT_MAINTENANCE"], 2),
        (["EQUIPMENT_MAINTENANCE", "MANUFACTURING_OPERATIONS"], 1),
    ],
)
def test_policy_artifact_rejects_invalid_dual_quorum(
    policy: AuthorityPolicy, roles: list[str], count: int
) -> None:
    artifact = json.loads(
        files("cap_authority_policy")
        .joinpath("data", "authority-policy.v1.json")
        .read_text(encoding="utf-8")
    )
    release = next(
        action
        for action in artifact["actions"]
        if action["action_id"] == "ReleaseMachineIsolation"
    )
    variant = release["variants"]["RETURN_TO_SERVICE"]
    variant["required_approver_roles"] = roles
    variant["required_approval_count"] = count

    with pytest.raises(PolicyArtifactError, match="AUTHORITY_POLICY_ACTIONS_INVALID"):
        AuthorityPolicy(artifact)
