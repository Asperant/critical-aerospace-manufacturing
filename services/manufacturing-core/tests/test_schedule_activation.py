from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from manufacturing_core.schedule_activation import (
    ActivateScheduleRequest,
    BoundHumanApproval,
    CurrentScheduleSource,
    IndependentValidation,
    ScheduleActivationPolicyFact,
    ScheduleActivationRejected,
    TrustedScheduleActivationPrincipal,
    accept_schedule_activation,
    authorize_activation_facts,
)

NOW = datetime(2026, 12, 18, 12, tzinfo=UTC)
DIGEST = "sha256:" + "a" * 64


def facts():
    request = ActivateScheduleRequest(
        command_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        idempotency_key="idem-1",
        world_id="world-primary",
        proposal_id="proposal-1",
        schedule_id="schedule-1",
        schedule_revision="schedule-rev-4",
        run_id="run-1",
        branch_id="PRIMARY",
        validator_evidence_id="validation-1",
        validator_evidence_digest=DIGEST,
        approval_id="approval-1",
        policy_revision="policy-3",
        expires_at=NOW + timedelta(minutes=10),
    )
    source = CurrentScheduleSource(
        world_id="world-primary",
        world_kind="PRIMARY",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision="source-rev-7",
        source_digest=DIGEST,
    )
    validation = IndependentValidation(
        evidence_id="validation-1",
        evidence_digest=DIGEST,
        validator_id="schedule-validator",
        status="VALID",
        proposal_id="proposal-1",
        schedule_id="schedule-1",
        schedule_revision="schedule-rev-4",
        world_id="world-primary",
        run_id="run-1",
        branch_id="PRIMARY",
        source_revision="source-rev-7",
        source_digest=DIGEST,
        checked_at=NOW - timedelta(seconds=30),
    )
    approval = BoundHumanApproval(
        approval_id="approval-1",
        approver_id="human-1",
        proposer_id="human-2",
        authenticated=True,
        human=True,
        roles=frozenset({"MANUFACTURING_OPERATIONS"}),
        proposal_id="proposal-1",
        schedule_id="schedule-1",
        schedule_revision="schedule-rev-4",
        world_id="world-primary",
        policy_revision="policy-3",
        approved_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=10),
    )
    return request, source, validation, approval


def authorize(request=None, source=None, validation=None, approval=None, **kwargs):
    base = facts()
    request = base[0] if request is None else request
    source = base[1] if source is None else source
    validation = base[2] if validation is None else validation
    approval = base[3] if approval is None else approval
    return authorize_activation_facts(
        request,
        source=source,
        validation=validation,
        approval=approval,
        policy_action=kwargs.pop("policy_action", "ActivateSchedule"),
        policy_decision=kwargs.pop("policy_decision", "HUMAN_REQUIRED"),
        policy_revision=kwargs.pop("policy_revision", "policy-3"),
        human_approval_required=kwargs.pop("human_approval_required", True),
        authenticated_client_id=kwargs.pop(
            "authenticated_client_id", "cap-automation-schedule-activation"
        ),
        authenticated_scopes=kwargs.pop(
            "authenticated_scopes", frozenset({"core:schedule:activate"})
        ),
        now=kwargs.pop("now", NOW),
    )


def test_exact_current_activation_facts_produce_bound_active_schedule():
    active = authorize()
    assert active.schedule_id == "schedule-1"
    assert active.schedule_revision == "schedule-rev-4"
    assert active.approver_id == "human-1"
    assert active.source_digest == DIGEST


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"policy_decision": "ALLOW"}, "POLICY_BINDING_INVALID"),
        ({"policy_action": "DispatchLot"}, "POLICY_BINDING_INVALID"),
        ({"human_approval_required": False}, "POLICY_BINDING_INVALID"),
        ({"policy_revision": "policy-old"}, "POLICY_BINDING_INVALID"),
        ({"authenticated_client_id": "cap-ai"}, "SERVICE_IDENTITY_DENIED"),
        (
            {"authenticated_scopes": frozenset({"core:schedule:activate", "*"})},
            "SERVICE_IDENTITY_DENIED",
        ),
        ({"now": NOW.replace(tzinfo=None)}, "CLOCK_INVALID"),
    ],
)
def test_exact_policy_service_and_clock_are_required(changes, expected):
    with pytest.raises(ScheduleActivationRejected) as error:
        authorize(**changes)
    assert error.value.code == expected


@pytest.mark.parametrize(
    ("source_changes", "expected"),
    [
        ({"world_kind": "SECONDARY"}, "WORLD_NOT_PRIMARY"),
        ({"run_id": "other-run"}, "SOURCE_CONTEXT_MISMATCH"),
        ({"branch_id": "feature"}, "SOURCE_CONTEXT_MISMATCH"),
        ({"source_revision": "new-source"}, "VALIDATION_BINDING_MISMATCH"),
    ],
)
def test_world_and_source_binding_are_exact(source_changes, expected):
    request, source, validation, approval = facts()
    with pytest.raises(ScheduleActivationRejected) as error:
        authorize(
            request,
            replace(source, **source_changes),
            validation,
            approval,
        )
    assert error.value.code == expected


@pytest.mark.parametrize(
    ("validation_changes", "expected"),
    [
        ({"status": "INCOMPLETE"}, "VALIDATION_NOT_VALID"),
        ({"validator_id": "scheduler-service"}, "VALIDATOR_NOT_INDEPENDENT"),
        ({"schedule_revision": "schedule-rev-old"}, "VALIDATION_BINDING_MISMATCH"),
        ({"proposal_id": "proposal-other"}, "VALIDATION_BINDING_MISMATCH"),
        ({"checked_at": NOW + timedelta(seconds=1)}, "VALIDATION_STALE"),
    ],
)
def test_independent_fresh_validation_is_mandatory(validation_changes, expected):
    request, source, validation, approval = facts()
    with pytest.raises(ScheduleActivationRejected) as error:
        authorize(
            request,
            source,
            replace(validation, **validation_changes),
            approval,
        )
    assert error.value.code == expected


@pytest.mark.parametrize(
    ("approval_changes", "expected"),
    [
        ({"authenticated": False}, "APPROVAL_AUTHORITY_INVALID"),
        ({"human": False}, "APPROVAL_AUTHORITY_INVALID"),
        ({"roles": frozenset({"OPS_MANAGER"})}, "APPROVAL_AUTHORITY_INVALID"),
        ({"approver_id": "human-2"}, "SELF_APPROVAL"),
        ({"schedule_revision": "schedule-rev-old"}, "APPROVAL_BINDING_MISMATCH"),
        ({"world_id": "other-world"}, "APPROVAL_BINDING_MISMATCH"),
        ({"policy_revision": "policy-old"}, "APPROVAL_BINDING_MISMATCH"),
        ({"revoked": True}, "APPROVAL_AUTHORITY_INVALID"),
        ({"expires_at": NOW - timedelta(seconds=1)}, "APPROVAL_EXPIRY_MISMATCH"),
    ],
)
def test_exact_distinct_authenticated_human_approval_is_mandatory(
    approval_changes, expected
):
    request, source, validation, approval = facts()
    with pytest.raises(ScheduleActivationRejected) as error:
        authorize(request, source, validation, replace(approval, **approval_changes))
    assert error.value.code == expected


def test_expired_approval_is_denied_even_when_its_facts_match():
    request, source, validation, approval = facts()
    expired = replace(
        approval,
        expires_at=NOW + timedelta(seconds=1),
    )
    request = replace(request, expires_at=expired.expires_at)
    with pytest.raises(ScheduleActivationRejected) as error:
        authorize(request, source, validation, expired, now=NOW + timedelta(seconds=1))
    assert error.value.code == "APPROVAL_EXPIRED"


def test_acceptance_loads_trusted_facts_and_persists_through_writer():
    request, source, validation, approval = facts()

    class Facts:
        def current_source(self, world_id):
            assert world_id == request.world_id
            return source

        def validation(self, evidence_id):
            assert evidence_id == request.validator_evidence_id
            return validation

        def approval(self, approval_id):
            assert approval_id == request.approval_id
            return approval

        def policy(self, proposal_id):
            assert proposal_id == request.proposal_id
            return ScheduleActivationPolicyFact(
                action="ActivateSchedule",
                decision="HUMAN_REQUIRED",
                revision="policy-3",
                human_approval_required=True,
            )

    class Writer:
        activated = None

        def activate(
            self, activation_id, idempotency_key, fact, *, correlation_id, created_at
        ):
            self.activated = (
                activation_id,
                idempotency_key,
                fact,
                correlation_id,
                created_at,
            )
            return True

    writer = Writer()
    fact, accepted = accept_schedule_activation(
        request,
        principal=TrustedScheduleActivationPrincipal(
            client_id="cap-automation-schedule-activation",
            scopes=frozenset({"core:schedule:activate"}),
        ),
        facts=Facts(),
        writer=writer,
        correlation_id="activation-correlation-1",
        now=NOW,
    )
    assert accepted
    assert fact.schedule_revision == "schedule-rev-4"
    assert writer.activated is not None
    assert writer.activated[0].hex == "aaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa"
    assert writer.activated[1] == request.idempotency_key
