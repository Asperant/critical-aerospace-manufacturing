"""IC-AUTO-001 ``automation.workflow-state.v1``: schema, fixtures and record rules.

Fixtures are model output over invented identifiers, never a live workflow status.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from automation import (
    AutomationOutcome,
    OutcomeReason,
    OutcomeState,
    WorkflowEndReason,
    WorkflowState,
)
from automation.temporal_workflow import STATE_TAIL
from automation.workflow import WaitReason
from automation.workflow_state import (
    STATES,
    WAIT_REASONS,
    WORKFLOW_STATE_CONTRACT,
    Observation,
    WorkflowStateError,
    WorkflowStateRecord,
)
from cap_contracts.boundary import BoundaryValidator, ContractViolation
from cap_contracts.registry import Registry
from doubles import ROOT

REGISTRY = Registry.load(ROOT / "packages" / "contracts" / "registry")
DECLARATION = REGISTRY.get(WORKFLOW_STATE_CONTRACT)
VALIDATOR = BoundaryValidator(DECLARATION, ROOT)
CONTRACTS = ROOT / "services" / "automation" / "contracts" / "v1"
WAITING = "WAITING:WAITING_FOR_APPROVAL"


def load(name: str) -> dict[str, Any]:
    return json.loads((CONTRACTS / name).read_text(encoding="utf-8"))


def violates(record: object) -> bool:
    try:
        VALIDATOR.validate(record, role="producer")
    except ContractViolation:
        return True
    return False


def fixtures() -> dict[str, dict[str, Any]]:
    return {
        f.path.rsplit("/", 1)[1]: json.loads((ROOT / f.path).read_text("utf-8"))
        for f in DECLARATION.fixtures
    }


def test_the_declaration_is_owned_verified_and_its_fixtures_validate() -> None:
    assert (DECLARATION.semantic_owner, DECLARATION.canonical_producer) == (
        "Batuhan Kaya",
        "automation-service",
    )
    REGISTRY.verify(ROOT)
    found = fixtures()
    assert {r["observation"] for r in found.values()} == {
        "CURRENT",
        "TERMINAL",
        "LAST_OBSERVED",
    }
    for name, record in found.items():
        assert not violates(record), name
        assert record["branch_id"] is None


def test_the_sets_are_canonical_and_the_outcome_is_exactly_ic_auto_004() -> None:
    schema = load("automation-workflow-state.v1.schema.json")
    assert schema["properties"]["state"]["enum"] == [*STATES, None]
    assert schema["properties"]["wait_reason"]["enum"] == [*WAIT_REASONS, None]
    assert {s.value for s in WorkflowState} < set(STATES)
    assert {r.value for r in WaitReason} < set(WAIT_REASONS)
    assert (len(STATES), len(WAIT_REASONS)) == (9, 5)
    assert schema["properties"]["lifecycle"]["maxItems"] == STATE_TAIL
    outcome = load("automation-outcome.v1.schema.json")
    for key in ("$schema", "$id", "title"):
        del outcome[key]
    assert schema["$defs"]["outcome"] == outcome


@pytest.mark.parametrize(
    ("fixture", "tamper"),
    [
        ("v1", {"branch_id": "main"}),
        ("v1", {"wait_reason": None}),
        ("v1", {"state": "RUNNING"}),
        ("v1", {"engine_status": "TERMINATED"}),
        ("v1", {"end_reason": "APPROVAL_WAIT_EXPIRED"}),
        ("v1", {"action_id": None}),
        ("v1", {"state": "DONE", "wait_reason": None}),
        ("v1", {"observation": "UNAVAILABLE"}),
        ("v1", {"lifecycle": [{"state": "RUNNING", "wait_reason": None}] * 65}),
        ("v1", {"command": {}}),
        ("completed", {"engine_status": "RUNNING"}),
        ("completed", {"state": "WAITING", "wait_reason": "WAITING_FOR_APPROVAL"}),
        ("v1", {"definition_version": 2}),
        ("v1", {"definition_id": "GS-01"}),
        ("v1", {"world_id": None}),
        ("completed", {"outcome": None}),
        ("completed", {"end_reason": "CANCEL_REQUESTED"}),
        ("completed", {"outcome": None, "end_reason": "CANCEL_REQUESTED"}),
        ("completed", {"state": "FAILED"}),
        ("completed", {"state": "CANCELLED"}),
        ("completed", {"state": "MANUAL_INTERVENTION_REQUIRED"}),
        ("last-observed", {"engine_status": "RUNNING"}),
        ("last-observed", {"outcome": {"state": "VERIFIED_SUCCESS"}}),
    ],
)
def test_a_record_that_claims_more_than_was_read_is_rejected(
    fixture: str, tamper: dict[str, Any]
) -> None:
    record = load(f"automation-workflow-state.{fixture}.json")
    assert not violates(record)
    assert violates(record | tamper)


def test_an_embedded_outcome_cannot_claim_success_without_its_evidence() -> None:
    record = load("automation-workflow-state.completed.json")
    record["outcome"] = record["outcome"] | {"core_event_id": None}
    assert violates(record)


def test_a_run_without_identity_carries_none_of_it() -> None:
    record = load("automation-workflow-state.completed.json")
    nobody = dict.fromkeys(("environment_id", "world_id", "action_id"))
    assert violates(record | nobody)  # the correlation is still there
    assert not violates(record | nobody | {"correlation_id": None})


def ended_without_outcome(state: str, reason: str) -> dict[str, Any]:
    record = load("automation-workflow-state.completed.json")
    return record | {"state": state, "outcome": None, "end_reason": reason}


@pytest.mark.parametrize(
    ("state", "reason", "valid"),
    [
        ("CANCELLED", "CANCEL_REQUESTED", True),
        ("CANCELLED", "APPROVAL_WAIT_EXPIRED", True),
        ("CANCELLED", "APPROVAL_NOT_SATISFIED", True),
        ("FAILED", "NOT_ALLOWED_TO_SEND", True),
        ("CANCELLED", "NOT_ALLOWED_TO_SEND", False),
        ("FAILED", "CANCEL_REQUESTED", False),
        ("FAILED", "APPROVAL_WAIT_EXPIRED", False),
        ("CANCELLED", "SOMETHING_ELSE", False),
    ],
)
def test_the_schema_pairs_each_reason_with_its_state(
    state: str, reason: str, valid: bool
) -> None:
    assert violates(ended_without_outcome(state, reason)) is not valid


def test_the_reasons_in_the_schema_are_exactly_the_workflow_s() -> None:
    schema = load("automation-workflow-state.v1.schema.json")
    assert schema["properties"]["end_reason"]["enum"] == [
        *(reason.value for reason in WorkflowEndReason),
        None,
    ]


def test_every_field_is_required() -> None:
    record = load("automation-workflow-state.v1.json")
    for name in record:
        assert violates({k: v for k, v in record.items() if k != name}), name


def test_a_terminal_record_without_a_lifecycle_is_refused() -> None:
    with pytest.raises(WorkflowStateError):
        WorkflowStateRecord(
            Observation.TERMINAL,
            "COMPLETED",
            datetime(2026, 12, 20, tzinfo=UTC),
            "wf-1",
            "run-1",
            end_reason="CANCEL_REQUESTED",
        )


def outcome(state: OutcomeState, action: str = "act-1") -> AutomationOutcome:
    verified = state is OutcomeState.VERIFIED_SUCCESS
    return AutomationOutcome(
        state,
        () if verified else (OutcomeReason.ACK_NOT_CONFIRMED,),
        action,
        "primary",
        "cmd-1",
        "key-1",
        "sha256:" + "c" * 64,
        core_event_id="evt-1" if verified else None,
        twin_status="VERIFIED" if verified else None,
    )


VERIFIED = outcome(OutcomeState.VERIFIED_SUCCESS)
UNKNOWN = outcome(OutcomeState.UNKNOWN_VERIFY_REQUIRED)


@pytest.mark.parametrize(
    ("state", "reason", "ended", "fits"),
    [
        ("COMPLETED", None, VERIFIED, True),
        ("MANUAL_INTERVENTION_REQUIRED", None, UNKNOWN, True),
        ("CANCELLED", "CANCEL_REQUESTED", None, True),
        ("CANCELLED", "APPROVAL_WAIT_EXPIRED", None, True),
        ("CANCELLED", "APPROVAL_NOT_SATISFIED", None, True),
        ("FAILED", "NOT_ALLOWED_TO_SEND", None, True),
        ("CANCELLED", "NOT_ALLOWED_TO_SEND", None, False),
        ("FAILED", "APPROVAL_WAIT_EXPIRED", None, False),
        ("CANCELLED", "SOMETHING_ELSE", None, False),
        ("COMPLETED", None, None, False),
        ("COMPLETED", "CANCEL_REQUESTED", None, False),
        ("COMPLETED", "CANCEL_REQUESTED", VERIFIED, False),
        ("FAILED", None, VERIFIED, False),
        ("COMPLETED", None, UNKNOWN, False),
        ("COMPLETED", None, outcome(OutcomeState.VERIFIED_SUCCESS, "act-2"), False),
        ("RUNNING", "CANCEL_REQUESTED", None, False),
    ],
)
def test_a_terminal_record_has_one_end_that_fits_its_state(
    state: str, reason: str | None, ended: AutomationOutcome | None, fits: bool
) -> None:
    def make() -> WorkflowStateRecord:
        return WorkflowStateRecord(
            Observation.TERMINAL,
            "COMPLETED",
            datetime(2026, 12, 20, tzinfo=UTC),
            "wf-1",
            "run-1",
            environment_id="env-int-1",
            world_id="primary",
            action_id="act-1",
            lifecycle=(state,),
            end_reason=reason,
            outcome=ended,
        )

    if fits:
        assert not violates(make().record())
        return
    with pytest.raises(WorkflowStateError):
        make()


@pytest.mark.parametrize(
    "changes",
    [
        {"engine_status": "TERMINATED"},
        {"action_id": None},
        {"observation": Observation.TERMINAL},
        {"observation": Observation.LAST_OBSERVED},
        {"observation": Observation.UNAVAILABLE},
        {"lifecycle": ()},
        {"lifecycle": ("WAITING",)},
        {"lifecycle": ("RUNNING:WAITING_FOR_APPROVAL",)},
        {"lifecycle": ("DONE",)},
        {"lifecycle": (WAITING,) * (STATE_TAIL + 1)},
        {"end_reason": "APPROVAL_WAIT_EXPIRED"},
        {"observed_at": datetime(2026, 12, 20)},
        {"world_id": None},
        {"definition_id": "SINGLE_PROTECTED_ACTION", "definition_version": 2},
    ],
)
def test_the_model_refuses_what_the_contract_refuses(changes: dict[str, Any]) -> None:
    fields: dict[str, Any] = {
        "observation": Observation.CURRENT,
        "engine_status": "RUNNING",
        "observed_at": datetime(2026, 12, 20, tzinfo=UTC),
        "workflow_id": "wf-1",
        "run_id": "run-1",
        "environment_id": "env-int-1",
        "world_id": "primary",
        "action_id": "act-1",
        "lifecycle": (WAITING,),
    }
    assert not violates(WorkflowStateRecord(**fields).record())
    with pytest.raises(WorkflowStateError):
        WorkflowStateRecord(**(fields | changes))
