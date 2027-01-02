"""Outcomes and effect verification: ACK is not effect, uncertainty stays uncertain.

Every Core and Twin answer below is a test double; none of this is AV-SCEN-01,
RES-DUP-001, RES-WORKER-001 or BENCH-E2E-001 acceptance, and no real adapter exists.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any

import pytest
from automation import (
    AutomationOutcome,
    CoreEffectFact,
    EffectPorts,
    EffectRequest,
    OutcomeReason,
    OutcomeState,
    SubmitOutcome,
    SubmitStatus,
    TwinEffectFact,
    VerificationPolicy,
    classify,
    verify_effect,
)
from automation.model import MalformedRequest
from automation.outcome import (
    EXPECTED_EFFECTS,
    PENDING_BINDINGS,
    Attempt,
    OutcomeBindingError,
    conclude_attempt,
    verify_attempt,
)
from doubles import ROOT, Case, binding_for, build

S = OutcomeState
R = OutcomeReason
HOLD = "production.lot-held"
POLICY = VerificationPolicy(3, (1.0, 2.0))
ONCE = VerificationPolicy(1, ())


def found(request: EffectRequest, **changes: Any) -> CoreEffectFact:
    fact = CoreEffectFact(
        "FOUND",
        "evt-1",
        HOLD,
        2,
        request.world_id,
        request.command_id,
        "Lot",
        request.target_id,
        request.target_id,
        request.material_hold_id,
        request.hold_reason,
        command_id=request.command_id,
        idempotency_key=request.idempotency_key,
        command_digest=request.command_digest,
        command_type=request.command_type,
    )
    return replace(fact, **changes)


def twin_for(request: EffectRequest, status: str = "VERIFIED", **changes: Any):
    fact = TwinEffectFact("evt-1", request.command_id, request.world_id, status)
    return replace(fact, **changes)


class Script:
    """A port that answers from a script: a fact, None, or an exception to raise."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls = 0

    def _next(self) -> Any:
        self.calls += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def find(self, request: EffectRequest) -> Any:
        return self._next()

    def verify(self, request: EffectRequest, effect: Any) -> Any:
        return self._next()


class Sleeps:
    def __init__(self, fail: bool = False) -> None:
        self.seen: list[float] = []
        self.fail = fail

    def __call__(self, seconds: float) -> None:
        self.seen.append(seconds)
        if self.fail:
            raise RuntimeError("interrupted")


class Setup:
    def __init__(self, name: str = "place-hold", **command_changes: Any) -> None:
        self.case: Case = build(name, **command_changes)
        self.request = EffectRequest.from_command(self.case.binding, self.case.command)
        self.sleeps = Sleeps()

    def run(
        self,
        core: Any,
        twin: Any,
        prior: AutomationOutcome | None = None,
        policy: VerificationPolicy = POLICY,
    ) -> AutomationOutcome:
        start = prior or classify(self.request, SubmitOutcome(SubmitStatus.ACCEPTED))
        ports = EffectPorts(core, twin)
        return verify_effect(start, self.request, ports, policy, self.sleeps)


def test_acknowledgement_alone_is_never_verified() -> None:
    s = Setup()
    accepted = classify(s.request, SubmitOutcome(SubmitStatus.ACCEPTED, "out-1"))
    assert accepted.state is S.ACCEPTED and not accepted.terminal
    assert not accepted.effect_verified and accepted.core_outcome == "ACCEPTED"


@pytest.mark.parametrize(
    ("sent", "state", "reason"),
    [
        (SubmitOutcome(SubmitStatus.REJECTED), S.REJECTED, R.CORE_REJECTED),
        (
            SubmitOutcome(SubmitStatus.CONFLICT),
            S.FAILED_KNOWN,
            R.CORE_IDENTITY_CONFLICT,
        ),
        (
            SubmitOutcome(SubmitStatus.UNRESOLVED),
            S.UNKNOWN_VERIFY_REQUIRED,
            R.ACK_NOT_CONFIRMED,
        ),
        (None, S.UNKNOWN_VERIFY_REQUIRED, R.ACK_NOT_CONFIRMED),
        ("OK", S.UNKNOWN_VERIFY_REQUIRED, R.ACK_NOT_CONFIRMED),
    ],
)
def test_core_answers_classify_without_inventing_success(
    sent: Any, state: OutcomeState, reason: OutcomeReason
) -> None:
    outcome = classify(Setup().request, sent)
    assert (outcome.state, outcome.reasons) == (state, (reason,))
    assert not outcome.effect_verified and outcome.terminal


def test_core_event_and_twin_projection_verify_the_effect() -> None:
    s = Setup()
    core, twin = Script(found(s.request)), Script(twin_for(s.request))
    result = s.run(core, twin)
    assert result.state is S.VERIFIED_SUCCESS and result.effect_verified
    assert (result.core_event_id, result.twin_status, result.attempts) == (
        "evt-1",
        "VERIFIED",
        1,
    )
    assert result.reasons == () and s.sleeps.seen == []


def test_a_lost_ack_with_a_verified_effect_is_success_without_resending() -> None:
    s = Setup()
    lost = classify(s.request, None)
    result = s.run(Script(found(s.request)), Script(twin_for(s.request)), lost)
    assert result.state is S.VERIFIED_SUCCESS and result.core_outcome == "UNRESOLVED"


def test_a_lost_ack_with_no_effect_found_stays_unknown_never_failed() -> None:
    s = Setup()
    lost = classify(s.request, None)
    not_found = CoreEffectFact("NOT_FOUND")
    result = s.run(Script(not_found), Script(None), lost)
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED
    assert result.reasons == (R.CORE_EFFECT_NOT_FOUND,)
    assert result.attempts == 3 and s.sleeps.seen == [1.0, 2.0]


def test_late_publication_is_found_by_a_later_attempt() -> None:
    s = Setup()
    core = Script(CoreEffectFact("NOT_FOUND"), found(s.request), found(s.request))
    twin = Script(twin_for(s.request, "PENDING"), twin_for(s.request))
    result = s.run(core, twin)
    assert result.state is S.VERIFIED_SUCCESS and result.attempts == 3
    assert s.sleeps.seen == [1.0, 2.0]


@pytest.mark.parametrize("status", ["PENDING", "UNAVAILABLE"])
def test_a_twin_that_never_catches_up_is_unknown(status: str) -> None:
    s = Setup()
    result = s.run(Script(found(s.request)), Script(twin_for(s.request, status)))
    reason = R.TWIN_PENDING if status == "PENDING" else R.TWIN_UNAVAILABLE
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED and result.reasons == (reason,)
    assert result.core_event_id == "evt-1" and result.attempts == 3


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ("MISMATCH", R.TWIN_MISMATCH),
        ("SUPERSEDED", R.TWIN_SUPERSEDED),
        ("UNSUPPORTED", R.TWIN_UNSUPPORTED),
    ],
)
def test_a_contradicting_twin_stops_at_once_and_is_never_success(
    status: str, reason: OutcomeReason
) -> None:
    s = Setup()
    twin = Script(twin_for(s.request, status))
    result = s.run(Script(found(s.request)), twin)
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED and result.reasons == (reason,)
    assert result.twin_status == status and twin.calls == 1 and s.sleeps.seen == []


@pytest.mark.parametrize(
    "answer",
    [
        lambda r: twin_for(r, event_id="evt-other"),
        lambda r: twin_for(r, command_id="other-command"),
        lambda r: twin_for(r, world_id="other-world"),
        lambda r: twin_for(r, "DONE"),
        lambda r: twin_for(r, event_id=" "),
        lambda r: {"status": "VERIFIED"},
        lambda r: "VERIFIED",
    ],
)
def test_a_twin_fact_for_another_event_or_malformed_is_not_trusted(answer: Any) -> None:
    s = Setup()
    result = s.run(Script(found(s.request)), Script(answer(s.request)))
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED
    assert result.reasons == (R.TWIN_FACT_MALFORMED,) and result.attempts == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"event_type": "production.lot-dispatch-authorized"},
        {"schema_version": 3},
        {"aggregate_type": "Order"},
        {"world_id": "other-world"},
        {"causation_id": "another-command"},
        {"aggregate_id": "LOT-999"},
        {"lot_id": "LOT-999"},
        {"material_hold_id": "HOLD-OTHER"},
        {"reason": "another reason"},
        {"aggregate_type": "Machine", "aggregate_id": "m", "lot_id": "m"},
    ],
)
def test_an_event_not_bound_to_this_command_is_not_its_effect(
    changes: dict[str, Any],
) -> None:
    s = Setup()
    twin = Script(twin_for(s.request))
    result = s.run(Script(found(s.request, **changes)), twin)
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED
    assert result.reasons == (R.EFFECT_IDENTITY_MISMATCH,)
    assert twin.calls == 0 and result.attempts == 1


@pytest.mark.parametrize(
    "answer",
    [
        CoreEffectFact("FOUND"),
        CoreEffectFact("MAYBE"),
        CoreEffectFact("NOT_FOUND", event_id="evt-1"),
        CoreEffectFact("NOT_FOUND", reason="late"),
        CoreEffectFact("NOT_FOUND", lot_id="LOT-001"),
        CoreEffectFact("NOT_FOUND", material_hold_id="HOLD-001"),
        lambda r: found(r, status="MAYBE"),
        lambda r: found(r, schema_version=True),
        lambda r: found(r, material_hold_id=None),
        lambda r: found(r, lot_id=None),
        lambda r: found(r, reason=None),
        lambda r: found(r, reason=""),
        lambda r: found(r, reason=7),
        lambda r: found(r, event_id="has space"),
        {"status": "FOUND"},
        "FOUND",
    ],
)
def test_a_malformed_core_answer_fails_closed_without_retry(answer: Any) -> None:
    s = Setup()
    value = answer(s.request) if callable(answer) else answer
    result = s.run(Script(value), Script(twin_for(s.request)))
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED
    assert result.reasons == (R.CORE_EFFECT_MALFORMED,) and result.attempts == 1


def test_a_failing_port_is_retried_and_can_recover() -> None:
    s = Setup()
    core = Script(RuntimeError("boom"), None, found(s.request))
    result = s.run(core, Script(twin_for(s.request)))
    assert result.state is S.VERIFIED_SUCCESS and result.attempts == 3
    twin = Script(RuntimeError("boom"), None)
    down = s.run(Script(found(s.request)), twin)
    assert down.state is S.UNKNOWN_VERIFY_REQUIRED
    assert down.reasons == (R.TWIN_UNAVAILABLE,) and down.core_event_id == "evt-1"


def test_a_core_port_that_never_answers_is_unknown() -> None:
    s = Setup()
    result = s.run(Script(None), Script(None))
    assert result.reasons == (R.CORE_EFFECT_UNAVAILABLE,) and result.attempts == 3


@pytest.mark.parametrize("name", ["dispatch", "release-hold", "maintenance"])
def test_a_command_without_a_published_effect_contract_is_unverifiable(
    name: str,
) -> None:
    s = Setup(name)
    core, twin = Script(found(s.request)), Script(twin_for(s.request))
    result = s.run(core, twin)
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED
    assert result.reasons == (R.EFFECT_CONTRACT_UNAVAILABLE,) and result.attempts == 0
    assert core.calls == twin.calls == 0 and not result.effect_verified
    assert set(EXPECTED_EFFECTS) == {"PlaceLotOnHold"}


@pytest.mark.parametrize(
    "sent",
    [
        SubmitOutcome(SubmitStatus.REJECTED),
        SubmitOutcome(SubmitStatus.CONFLICT),
    ],
)
def test_a_final_outcome_is_never_reopened(sent: SubmitOutcome) -> None:
    s = Setup()
    final = classify(s.request, sent)
    core = Script(found(s.request))
    assert s.run(core, Script(twin_for(s.request)), final) is final
    assert core.calls == 0
    done = s.run(Script(found(s.request)), Script(twin_for(s.request)))
    contradicting = s.run(Script(None), Script(None), done)
    assert contradicting is done and done.state is S.VERIFIED_SUCCESS


def test_an_unknown_outcome_is_reconciled_by_a_later_verification() -> None:
    s = Setup()
    first = s.run(Script(CoreEffectFact("NOT_FOUND")), Script(None), policy=ONCE)
    assert first.state is S.UNKNOWN_VERIFY_REQUIRED and first.attempts == 1
    later = s.run(Script(found(s.request)), Script(twin_for(s.request)), first)
    assert later.state is S.VERIFIED_SUCCESS and later.core_outcome == "ACCEPTED"


def test_an_interrupted_backoff_leaves_the_outcome_unknown() -> None:
    s = Setup()
    s.sleeps = Sleeps(fail=True)
    result = s.run(Script(CoreEffectFact("NOT_FOUND")), Script(None))
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED
    assert result.reasons == (R.VERIFICATION_INTERRUPTED,) and result.attempts == 1


@pytest.mark.parametrize(
    "field",
    ["action_id", "world_id", "command_id", "idempotency_key", "command_digest"],
)
def test_an_outcome_of_another_request_is_refused(field: str) -> None:
    s = Setup()
    other = "sha256:" + "b" * 64 if field == "command_digest" else "another"
    foreign = replace(classify(s.request, None), **{field: other})
    core = Script(found(s.request))
    with pytest.raises(OutcomeBindingError):
        s.run(core, Script(twin_for(s.request)), foreign)
    assert core.calls == 0


def test_verification_is_read_only_and_never_resends_a_command() -> None:
    s = Setup()
    guard = s.case.guard()
    submission = guard.submit(s.case.binding, s.case.command, now=s.case.now)
    assert submission.sent and len(s.case.submitter.sent) == 1
    assert submission.outcome is not None
    accepted = classify(s.request, submission.outcome)
    result = s.run(Script(CoreEffectFact("NOT_FOUND")), Script(None), accepted)
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED
    assert len(s.case.submitter.sent) == 1 and not hasattr(guard, "verify")


def test_the_attempt_budget_is_exact() -> None:
    s = Setup()
    core = Script(CoreEffectFact("NOT_FOUND"))
    result = s.run(core, Script(None), policy=VerificationPolicy(5, (0, 0, 0.5, 300)))
    assert core.calls == result.attempts == 5 and s.sleeps.seen == [0, 0, 0.5, 300]
    single = Script(CoreEffectFact("NOT_FOUND"))
    one = s.run(single, Script(None), policy=ONCE)
    assert single.calls == one.attempts == 1 and s.sleeps.seen == [0, 0, 0.5, 300]


@pytest.mark.parametrize(
    ("attempts", "delays"),
    [
        (0, ()),
        (11, (1,) * 10),
        (True, ()),
        (2, ()),
        (2, (1, 2)),
        (2, (-1,)),
        (2, (301,)),
        (2, (float("nan"),)),
        (2, (True,)),
        (2, ("1",)),
    ],
)
def test_a_retry_policy_must_be_bounded_and_exact(attempts: Any, delays: Any) -> None:
    with pytest.raises(ValueError):
        VerificationPolicy(attempts, delays)


def test_the_policy_limits_are_inclusive() -> None:
    assert VerificationPolicy(10, (300,) * 9).max_attempts == 10
    assert VerificationPolicy(2, (0,)).delays_seconds == (0,)


def test_one_attempt_reads_core_then_the_twin_once() -> None:
    s = Setup()
    core, twin = Script(found(s.request)), Script(twin_for(s.request, "PENDING"))
    attempt = verify_attempt(s.request, EffectPorts(core, twin))
    assert (attempt.verified, attempt.retry) == (False, True)
    assert attempt.reasons == (R.TWIN_PENDING,) and core.calls == twin.calls == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"state": S.VERIFIED_SUCCESS, "reasons": ()},
        {
            "state": S.VERIFIED_SUCCESS,
            "reasons": (),
            "core_event_id": "evt-1",
            "twin_status": "PENDING",
        },
        {
            "state": S.VERIFIED_SUCCESS,
            "reasons": (),
            "core_event_id": " ",
            "twin_status": "VERIFIED",
        },
        {"state": S.VERIFIED_SUCCESS, "reasons": (), "core_event_id": "evt-1"},
        {"state": S.VERIFIED_SUCCESS, "reasons": (), "twin_status": "VERIFIED"},
        {
            "state": S.VERIFIED_SUCCESS,
            "core_event_id": "evt-1",
            "twin_status": "VERIFIED",
            "reasons": (R.TWIN_PENDING,),
        },
        {"state": S.FAILED_KNOWN, "reasons": ()},
        {"state": S.UNKNOWN_VERIFY_REQUIRED, "reasons": ()},
        {"state": S.CANCELED_BEFORE_EFFECT, "reasons": ()},
        {
            "state": S.REJECTED,
            "reasons": (R.CORE_REJECTED,),
            "core_outcome": "ACCEPTED",
        },
        {"state": S.ACCEPTED, "reasons": (R.TWIN_PENDING,), "core_outcome": "ACCEPTED"},
        {"state": S.ACCEPTED, "reasons": (), "core_outcome": None},
        {"attempts": -1},
        {"attempts": True},
        {"action_id": ""},
        {"command_digest": "sha256:xyz"},
    ],
)
def test_an_outcome_cannot_claim_what_its_evidence_does_not_support(
    changes: dict[str, Any],
) -> None:
    s = Setup()
    base = classify(s.request, None)
    with pytest.raises(ValueError):
        replace(base, **changes)


def test_the_record_is_json_safe_and_carries_no_payload() -> None:
    s = Setup()
    result = s.run(Script(found(s.request)), Script(twin_for(s.request)))
    record = result.record()
    assert json.loads(json.dumps(record)) == record
    assert record["state"] == "VERIFIED_SUCCESS" and record["effect_verified"] is True
    assert "NDT anomaly" not in json.dumps(record)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c.update(world_id="other"),
        lambda c: c.update(command_type="DispatchLot"),
        lambda c: c["target"].update(entity_id="LOT-9"),
        lambda c: c.update(hold_reason="changed"),
        lambda c: c.pop("command_id"),
        lambda c: c.update(idempotency_key=" "),
        lambda c: c.update(material_hold_id=""),
    ],
)
def test_the_request_must_match_the_approved_binding(mutate: Any) -> None:
    case = build("place-hold")
    command = json.loads(json.dumps(case.command))
    mutate(command)
    with pytest.raises(MalformedRequest):
        EffectRequest.from_command(case.binding, command)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c["target"].update(entity_type="Machine"),
        lambda c: c.pop("material_hold_id"),
        lambda c: c.update(material_hold_id=None),
        lambda c: c.pop("hold_reason"),
        lambda c: c.update(hold_reason=""),
        lambda c: c.update(hold_reason=5),
        lambda c: c.update(material_hold_id="has space"),
    ],
)
def test_a_supported_command_needs_its_lot_target_hold_id_and_reason(
    mutate: Any,
) -> None:
    case = build("place-hold")
    command = json.loads(json.dumps(case.command))
    mutate(command)
    with pytest.raises(MalformedRequest):
        EffectRequest.from_command(binding_for(command), command)


def valid_fields() -> dict[str, Any]:
    r = Setup().request
    return {f: getattr(r, f) for f in r.__dataclass_fields__}


@pytest.mark.parametrize(
    "changes",
    [
        {"target_type": "Machine"},
        {"material_hold_id": None},
        {"material_hold_id": " "},
        {"hold_reason": None},
        {"hold_reason": ""},
        {"hold_reason": 3},
        {"command_digest": "a" * 64},
        {"command_id": ""},
        {"world_id": " w"},
        {"target_id": ""},
        {"command_type": ""},
        {"action_id": 1},
    ],
)
def test_an_effect_request_cannot_be_built_invalid(changes: dict[str, Any]) -> None:
    EffectRequest(**valid_fields())
    with pytest.raises(MalformedRequest):
        EffectRequest(**(valid_fields() | changes))
    with pytest.raises(MalformedRequest):
        replace(Setup().request, **changes)


def test_the_reviewed_invalid_request_is_refused_at_construction() -> None:
    with pytest.raises(MalformedRequest):
        EffectRequest(
            "a",
            "w",
            "c",
            "i",
            "sha256:" + "a" * 64,
            "PlaceLotOnHold",
            "Machine",
            "m",
            None,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [("target_type", "Machine"), ("material_hold_id", None), ("hold_reason", None)],
)
def test_a_request_invalid_after_construction_never_verifies(
    field: str, value: Any
) -> None:
    s = Setup()
    object.__setattr__(s.request, field, value)
    machine = {
        "aggregate_type": "Machine",
        "aggregate_id": "LOT-001",
        "lot_id": "LOT-001",
    }
    fact = found(s.request, **(machine if field == "target_type" else {}))
    core, twin = Script(fact), Script(twin_for(s.request))
    attempt = verify_attempt(s.request, EffectPorts(core, twin))
    assert not attempt.verified and attempt.reasons == (R.REQUEST_INVALID,)
    result = s.run(core, twin)
    assert result.state is S.UNKNOWN_VERIFY_REQUIRED and result.attempts == 0
    assert result.reasons == (R.REQUEST_INVALID,) and core.calls == twin.calls == 0


def test_a_valid_supported_command_still_verifies_end_to_end() -> None:
    s = Setup()
    assert (s.request.target_type, s.request.hold_reason) == ("Lot", "NDT anomaly")
    result = s.run(Script(found(s.request)), Script(twin_for(s.request)))
    assert result.state is S.VERIFIED_SUCCESS


def test_the_request_takes_one_snapshot_of_the_command() -> None:
    case = build("place-hold")
    request = EffectRequest.from_command(case.binding, case.command)
    case.command["command_id"] = "changed-later"
    assert request.command_id != "changed-later"
    not_a_command: Any = {1, 2}
    with pytest.raises(MalformedRequest):
        EffectRequest.from_command(binding_for(case.command), not_a_command)


def test_pending_bindings_match_the_canonical_edges() -> None:
    text = (ROOT / "docs" / "05_Dependency_Graph.md").read_text(encoding="utf-8")
    edges = {b.edge: b for b in PENDING_BINDINGS.values() if b.edge}
    assert sorted(edges) == ["DEP-102", "DEP-103"]
    for edge, binding in edges.items():
        block = re.search(rf"^{edge}:\n(?:  .*\n)+", text, re.MULTILINE)
        assert block is not None, edge
        body = block.group(0)
        assert f"predecessor: {{node: {binding.node}," in body
        assert "successor: {node: DN-AUTO-VERIFY," in body
        assert "strength: HARD, blocking_stage: INTEGRATION" in body
        assert f"required_readiness: {binding.readiness}}}" in body
    assert all(b.state == "NOT_BOUND" for b in PENDING_BINDINGS.values())


VERIFIED = Attempt(True, False, (), "evt-1", "VERIFIED")


def test_conclude_attempt_refuses_another_actions_outcome() -> None:
    mine = Setup()
    other = Setup(command_id="cmd-other")
    foreign = classify(other.request, SubmitOutcome(SubmitStatus.ACCEPTED))
    with pytest.raises(OutcomeBindingError):
        conclude_attempt(foreign, mine.request, VERIFIED, 1)


@pytest.mark.parametrize(
    "sent", [SubmitStatus.REJECTED, SubmitStatus.CONFLICT], ids=["rejected", "conflict"]
)
def test_conclude_attempt_never_replaces_a_settled_outcome(sent: SubmitStatus) -> None:
    setup = Setup()
    settled = classify(setup.request, SubmitOutcome(sent))
    assert conclude_attempt(settled, setup.request, VERIFIED, 1) is settled
    accepted = classify(setup.request, SubmitOutcome(SubmitStatus.ACCEPTED))
    success = conclude_attempt(accepted, setup.request, VERIFIED, 1)
    assert success.state is S.VERIFIED_SUCCESS
    unknown = Attempt(False, False, (R.TWIN_MISMATCH,))
    assert conclude_attempt(success, setup.request, unknown, 2) is success


@pytest.mark.parametrize(
    "answer",
    [
        None,
        "VERIFIED",
        Attempt(1, False, (), "evt-1", "VERIFIED"),  # pyright: ignore
        Attempt(True, False, (R.TWIN_PENDING,), "evt-1", "VERIFIED"),
        Attempt(True, True, (), "evt-1", "VERIFIED"),
        Attempt(True, False, (), "evt-1", "MISMATCH"),
        Attempt(True, False, (), " ", "VERIFIED"),
        Attempt(False, False, ()),
        Attempt(False, False, ("TWIN_PENDING",)),  # pyright: ignore
        Attempt(False, False, [R.TWIN_PENDING]),  # pyright: ignore
    ],
)
def test_conclude_attempt_leaves_a_malformed_answer_unknown(answer: Any) -> None:
    setup = Setup()
    accepted = classify(setup.request, SubmitOutcome(SubmitStatus.ACCEPTED))
    outcome = conclude_attempt(accepted, setup.request, answer, 1)
    assert outcome.state is S.UNKNOWN_VERIFY_REQUIRED
    assert outcome.reasons == (R.VERIFICATION_INTERRUPTED,)


def test_conclude_attempt_has_no_success_without_an_effect_contract() -> None:
    setup = Setup("dispatch")
    accepted = classify(setup.request, SubmitOutcome(SubmitStatus.ACCEPTED))
    outcome = conclude_attempt(accepted, setup.request, VERIFIED, 1)
    assert outcome.state is S.UNKNOWN_VERIFY_REQUIRED
