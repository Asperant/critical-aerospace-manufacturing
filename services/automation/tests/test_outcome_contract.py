"""IC-AUTO-004 ``automation.outcome.v1``: the published schema, fixtures and the model.

The schema must accept exactly what ``AutomationOutcome`` can represent, so the
contract cannot claim a verified effect that the model refuses. Fixtures are examples
generated from the model with test doubles, never evidence of an executed effect.
"""

from __future__ import annotations

import itertools
import json
from typing import Any

import pytest
from automation import AutomationOutcome, OutcomeReason, OutcomeState
from automation.outcome import OUTCOME_CONTRACT
from cap_contracts.boundary import BoundaryValidator, ContractViolation
from cap_contracts.registry import Registry
from doubles import ROOT

DECLARATION = Registry.load(ROOT / "packages" / "contracts" / "registry").get(
    OUTCOME_CONTRACT
)
VALIDATOR = BoundaryValidator(DECLARATION, ROOT)
DIGEST = "sha256:" + "c" * 64


def violations(record: object, role: str = "producer") -> bool:
    try:
        VALIDATOR.validate(record, role=role)
    except ContractViolation:
        return True
    return False


def fixtures() -> dict[str, dict[str, Any]]:
    return {
        f.path.rsplit("/", 1)[1]: json.loads((ROOT / f.path).read_text("utf-8"))
        for f in DECLARATION.fixtures
    }


def test_the_declaration_is_registered_verified_and_owned() -> None:
    assert DECLARATION.contract_id == OUTCOME_CONTRACT == "automation.outcome.v1"
    assert (DECLARATION.semantic_owner, DECLARATION.canonical_producer) == (
        "Batuhan Kaya",
        "automation-service",
    )
    Registry.load(ROOT / "packages" / "contracts" / "registry").verify(ROOT)


def test_every_fixture_validates_and_covers_the_three_shapes() -> None:
    found = fixtures()
    assert {r["state"] for r in found.values()} == {
        "VERIFIED_SUCCESS",
        "ACCEPTED",
        "UNKNOWN_VERIFY_REQUIRED",
    }
    for name, record in found.items():
        assert not violations(record), name
    assert found["automation-outcome.accepted.json"]["effect_verified"] is False


def build(**changes: Any) -> AutomationOutcome:
    fields: dict[str, Any] = {
        "state": OutcomeState.UNKNOWN_VERIFY_REQUIRED,
        "reasons": (OutcomeReason.ACK_NOT_CONFIRMED,),
        "action_id": "act-1",
        "world_id": "primary",
        "command_id": "cmd-1",
        "idempotency_key": "key-1",
        "command_digest": DIGEST,
    }
    return AutomationOutcome(**(fields | changes))


def test_the_schema_accepts_exactly_what_the_model_can_represent() -> None:
    checked = 0
    for state, reasons, core, event, twin in itertools.product(
        OutcomeState,
        ((), (OutcomeReason.TWIN_PENDING,)),
        (None, "ACCEPTED", "REJECTED", "CONFLICT", "UNRESOLVED"),
        (None, "evt-1"),
        (None, "VERIFIED", "PENDING"),
    ):
        fields = {
            "state": state,
            "reasons": reasons,
            "core_outcome": core,
            "core_event_id": event,
            "twin_status": twin,
            "attempts": 1,
        }
        try:
            record = build(**fields).record()
        except ValueError:
            # The model refuses it: build the record by hand and the schema must too.
            base = build().record() | {
                "state": state.value,
                "terminal": state is not OutcomeState.ACCEPTED,
                "effect_verified": state is OutcomeState.VERIFIED_SUCCESS,
                "reasons": [r.value for r in reasons],
                "core_outcome": core,
                "core_event_id": event,
                "twin_status": twin,
                "attempts": 1,
            }
            assert violations(base), fields
        else:
            assert not violations(record), fields
        checked += 1
    assert checked == len(OutcomeState) * 2 * 5 * 2 * 3


@pytest.mark.parametrize(
    "tamper",
    [
        {"effect_verified": True},
        {"terminal": False},
        {"state": "VERIFIED_SUCCESS"},
        {"state": "SUCCESS"},
        {"state": "FAILED"},
        {"reasons": []},
        {"reasons": ["lower_case"]},
        {"reasons": ["A", "A"]},
        {"command_digest": "c" * 64},
        {"action_id": " "},
        {"core_outcome": "OK"},
        {"attempts": -1},
        {"attempts": 1.5},
        {"contract_version": "automation.outcome.v2"},
        {"extra": 1},
    ],
)
def test_a_tampered_record_is_rejected(tamper: dict[str, Any]) -> None:
    record = json.loads(json.dumps(build().record()))
    assert not violations(record)
    assert violations(record | tamper)


def test_every_field_is_required() -> None:
    record = build().record()
    assert len(record) == 14
    for name in record:
        assert violations({k: v for k, v in record.items() if k != name}), name


@pytest.mark.parametrize(
    "change",
    [
        {"core_event_id": None},
        {"twin_status": "PENDING"},
        {"twin_status": None},
        {"reasons": ["TWIN_PENDING"]},
        {"effect_verified": False},
        {"terminal": False},
    ],
)
def test_the_contract_cannot_claim_success_without_its_evidence(
    change: dict[str, Any],
) -> None:
    verified = fixtures()["automation-outcome.v1.json"]
    assert not violations(verified)
    assert violations(verified | change)


def test_acceptance_alone_is_never_a_verified_effect() -> None:
    accepted = fixtures()["automation-outcome.accepted.json"]
    assert violations(accepted | {"effect_verified": True})
    assert violations(accepted | {"state": "VERIFIED_SUCCESS", "terminal": True})
    assert violations(accepted | {"terminal": True})
    assert violations(accepted | {"core_outcome": "REJECTED"})


def test_the_fixtures_are_exactly_what_the_model_produces() -> None:
    found = fixtures()
    verified = found["automation-outcome.v1.json"]
    rebuilt = build(
        state=OutcomeState.VERIFIED_SUCCESS,
        reasons=(),
        action_id=verified["action_id"],
        world_id=verified["world_id"],
        command_id=verified["command_id"],
        idempotency_key=verified["idempotency_key"],
        command_digest=verified["command_digest"],
        core_outcome="ACCEPTED",
        core_event_id="evt-0001",
        twin_status="VERIFIED",
        attempts=1,
    )
    assert rebuilt.record() == verified
    for name in ("accepted", "unknown"):
        record = found[f"automation-outcome.{name}.json"]
        reasons = tuple(OutcomeReason(r) for r in record["reasons"])
        again = build(
            state=OutcomeState(record["state"]),
            reasons=reasons,
            command_id=record["command_id"],
            idempotency_key=record["idempotency_key"],
            command_digest=record["command_digest"],
            core_outcome=record["core_outcome"],
            attempts=record["attempts"],
        )
        assert again.record() == record


def test_every_reason_the_model_can_emit_is_a_valid_code() -> None:
    for reason in OutcomeReason:
        record = build(reasons=(reason,)).record()
        assert not violations(record), reason
