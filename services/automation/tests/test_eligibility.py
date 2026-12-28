"""Execution eligibility gate (FR-SCH-006, FR-SCH-014; TEST-SCH-VALIDATOR, TEST-AUTH-NEG).

The plan is the published recovery-plan fixture (changed to ``GENERATOR_OUTPUT``), judged
against the published schema. The validator's report is a test double standing behind the
provider port. Development evidence only: nothing here is AV-SCEN-01 acceptance or a real
validator or producer binding.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from automation import (
    Eligibility,
    EligibilityReason,
    PlanValidationFact,
    RecoveryPlanSchema,
    decide_eligibility,
)
from doubles import ROOT, binding_for, fixture

SCHEMA = RecoveryPlanSchema.from_repo(ROOT)
PLANS = ROOT / "services" / "scheduler-service" / "contracts" / "v1"
NOW = datetime(2026, 10, 27, 8, 2, tzinfo=UTC)
CHECKED = datetime(2026, 10, 27, 8, 1, 30, tzinfo=UTC)
Json = dict[str, Any]
Change = Callable[[Json], None]
R = EligibilityReason


def stand_in_digest(plan: Json) -> str:
    """A TEST-ONLY digest rule. The producer's real rule is unpublished and unknown here."""
    body = {k: v for k, v in plan.items() if k != "content_digest"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class Integrity:
    """Stands in for a supported content check; ``answer`` can be forced for fault cases."""

    def __init__(self, answer: Any = None) -> None:
        self.answer = answer
        self.calls = 0

    def verifies(self, plan: Json) -> Any:
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is not None:
            return self.answer
        return stand_in_digest(plan) == plan["content_digest"]


def load(name: str = "recovery-plan.v1.json") -> Json:
    plan: Json = json.loads((PLANS / name).read_text(encoding="utf-8"))
    plan["generation"]["kind"] = "GENERATOR_OUTPUT"
    plan["generation"]["generator_id"] = "scheduler-1"
    plan["content_digest"] = stand_in_digest(plan)
    return plan


BASE = load()


def make_fact(**changes: Any) -> PlanValidationFact:
    fields: dict[str, Any] = {
        "status": "VALID",
        "origin": "INDEPENDENT_VALIDATOR",
        "validator_id": "schedule-validator",
        "validator_version": "1",
        "world_id": BASE["world_id"],
        "snapshot_revision": BASE["source_snapshot"]["snapshot_revision"],
        "plan_id": BASE["recovery_plan_id"],
        "plan_content_digest": BASE["content_digest"],
        "recommended_candidate_id": BASE["recommended_candidate_id"],
        "checked_at": CHECKED,
        "unverified": (),
    }
    return PlanValidationFact(**(fields | changes))


class Validations:
    """The provider port: one fact, ``None`` (absent) or an Exception (it raises)."""

    def __init__(self, value: Any = None) -> None:
        self.value = make_fact() if value is None else value
        self.asked: list[tuple[str, str]] = []

    def validation(self, plan_id: str, content_digest: str) -> Any:
        self.asked.append((plan_id, content_digest))
        if isinstance(self.value, Exception):
            raise self.value
        return None if self.value == "ABSENT" else self.value


def decide(
    plan: object = BASE,
    validations: Validations | None = None,
    now: Any = NOW,
    integrity: Any = None,
) -> Any:
    return decide_eligibility(
        plan, SCHEMA, integrity or Integrity(), validations or Validations(), now=now
    )


def plan_with(change: Change, redigest: bool = False) -> Json:
    """A changed copy of the plan; ``redigest`` models an honest producer re-issuing it."""
    plan = copy.deepcopy(BASE)
    change(plan)
    if redigest:
        plan["content_digest"] = stand_in_digest(plan)
    return plan


# ---- eligible only through a trusted independent VALID bound to this exact plan


def test_an_independent_valid_bound_report_makes_the_plan_eligible() -> None:
    validations = Validations()
    decision = decide(BASE, validations)
    assert decision.status is Eligibility.ELIGIBLE and decision.eligible
    assert decision.reasons == ()
    assert validations.asked == [(BASE["recovery_plan_id"], BASE["content_digest"])]
    assert decision.record()["plan_id"] == BASE["recovery_plan_id"]
    assert decision.valid_until == datetime(2026, 10, 27, 8, 5, tzinfo=UTC)


def test_the_published_plan_is_valid_against_its_contract() -> None:
    assert SCHEMA.violations(BASE) == ()
    assert SCHEMA.violations({**BASE, "origin": "AI"}) != ()


FACT_NEGATIVES: list[tuple[str, Any, R]] = [
    ("absent", "ABSENT", R.VALIDATION_MISSING),
    ("provider raises", RuntimeError("down"), R.VALIDATION_UNAVAILABLE),
    ("not a fact", {"status": "VALID"}, R.VALIDATION_MALFORMED),
    ("unknown status", make_fact(status="OK"), R.VALIDATION_MALFORMED),
    ("unknown origin", make_fact(origin="TRUSTED"), R.VALIDATION_MALFORMED),
    ("empty id", make_fact(validator_id=""), R.VALIDATION_MALFORMED),
    ("padded id", make_fact(plan_id=" x"), R.VALIDATION_MALFORMED),
    (
        "naive time",
        make_fact(checked_at=datetime(2026, 10, 27, 8, 1)),
        R.VALIDATION_MALFORMED,
    ),
    ("list of gaps", make_fact(unverified=["ACTIVE_HOLDS"]), R.VALIDATION_MALFORMED),
    ("INVALID", make_fact(status="INVALID"), R.VALIDATION_NOT_VALID),
    ("INCOMPLETE", make_fact(status="INCOMPLETE"), R.VALIDATION_INCOMPLETE),
    (
        "VALID with unverified constraints",
        make_fact(unverified=("ACTIVE_HOLDS",)),
        R.VALIDATION_INCOMPLETE,
    ),
    (
        "producer self-report",
        make_fact(origin="PRODUCER_SELF_REPORT"),
        R.VALIDATION_NOT_INDEPENDENT,
    ),
    (
        "planner is the validator",
        make_fact(validator_id="scheduler-1"),
        R.VALIDATION_NOT_INDEPENDENT,
    ),
    ("other world", make_fact(world_id="OTHER"), R.VALIDATION_BINDING_MISMATCH),
    ("other plan", make_fact(plan_id="other-plan"), R.VALIDATION_BINDING_MISMATCH),
    (
        "other digest",
        make_fact(plan_content_digest="sha256:" + "0" * 64),
        R.VALIDATION_BINDING_MISMATCH,
    ),
    (
        "other revision",
        make_fact(snapshot_revision="other-rev"),
        R.VALIDATION_BINDING_MISMATCH,
    ),
    (
        "other candidate",
        make_fact(recommended_candidate_id="FIXTURE-CAND-B"),
        R.VALIDATION_BINDING_MISMATCH,
    ),
    (
        "validated in the future",
        make_fact(checked_at=NOW + timedelta(seconds=1)),
        R.VALIDATION_TIME_INVALID,
    ),
    (
        "validated before the plan existed",
        make_fact(checked_at=datetime(2026, 10, 27, 8, 0, 59, tzinfo=UTC)),
        R.VALIDATION_TIME_INVALID,
    ),
]


@pytest.mark.parametrize(
    ("value", "reason"),
    [case[1:] for case in FACT_NEGATIVES],
    ids=[case[0] for case in FACT_NEGATIVES],
)
def test_anything_but_a_trusted_exact_independent_valid_report_is_not_eligible(
    value: Any, reason: R
) -> None:
    decision = decide(BASE, Validations(value))
    assert decision.status is Eligibility.NOT_ELIGIBLE and not decision.eligible
    assert reason in decision.reasons
    assert decision.valid_until is None


def test_incomplete_never_becomes_eligible_through_any_other_field() -> None:
    """The VALID-001 validator's best verdict today: INCOMPLETE with open constraints."""
    gaps = ("ACTIVE_HOLDS", "MACHINE_CAPACITY", "PLAN_DIGEST_INTEGRITY")
    decision = decide(
        BASE, Validations(make_fact(status="INCOMPLETE", unverified=gaps))
    )
    assert not decision.eligible and R.VALIDATION_INCOMPLETE in decision.reasons


# ---- the plan itself


def _bad_kind(plan: Json) -> None:
    plan["generation"]["kind"] = "DEVELOPMENT_FIXTURE"


PLAN_NEGATIVES: list[tuple[str, Callable[[], Any], Any, R]] = [
    ("fixture plan", lambda: plan_with(_bad_kind), NOW, R.PLAN_NOT_GENERATOR_OUTPUT),
    ("expired", lambda: BASE, datetime(2026, 10, 27, 8, 5, tzinfo=UTC), R.PLAN_EXPIRED),
    (
        "not yet valid",
        lambda: BASE,
        datetime(2026, 10, 27, 8, 0, 30, tzinfo=UTC),
        R.PLAN_NOT_YET_VALID,
    ),
    (
        "unknown recommendation",
        lambda: plan_with(lambda p: p.update(recommended_candidate_id="NOPE")),
        NOW,
        R.PLAN_MALFORMED,
    ),
    (
        "extra origin field",
        lambda: plan_with(lambda p: p.update(origin="HUMAN_APPROVED")),
        NOW,
        R.PLAN_MALFORMED,
    ),
    (
        "eligibility field set by the producer",
        lambda: plan_with(lambda p: p.update(execution_eligible=True)),
        NOW,
        R.PLAN_MALFORMED,
    ),
    (
        "missing key",
        lambda: {k: v for k, v in BASE.items() if k != "world_id"},
        NOW,
        R.PLAN_MALFORMED,
    ),
    (
        "bad digest",
        lambda: plan_with(lambda p: p.update(content_digest="sha256:abc")),
        NOW,
        R.PLAN_MALFORMED,
    ),
    (
        "naive time",
        lambda: plan_with(lambda p: p.update(valid_until="2026-10-27T08:05:00")),
        NOW,
        R.PLAN_MALFORMED,
    ),
    (
        "ends before it starts",
        lambda: plan_with(lambda p: p.update(valid_until="2026-10-27T08:00:00Z")),
        NOW,
        R.PLAN_MALFORMED,
    ),
    ("None", lambda: None, NOW, R.PLAN_MALFORMED),
    ("a list", lambda: [], NOW, R.PLAN_MALFORMED),
    ("text", lambda: "plan", NOW, R.PLAN_MALFORMED),
    ("not JSON data", lambda: {"world_id": {1, 2}}, NOW, R.PLAN_MALFORMED),
    (
        "an AI proposal reference instead of a plan",
        lambda: {
            "proposal_id": "p-1",
            "proposal_revision": "r1",
            "world_id": "PRIMARY",
            "base_revision": "twin-rev-184202",
            "evidence_refs": ["e-1"],
        },
        NOW,
        R.PLAN_MALFORMED,
    ),
]


@pytest.mark.parametrize(
    ("build", "now", "reason"),
    [case[1:] for case in PLAN_NEGATIVES],
    ids=[case[0] for case in PLAN_NEGATIVES],
)
def test_a_plan_that_is_not_current_generated_and_contract_valid_is_not_eligible(
    build: Callable[[], Any], now: Any, reason: R
) -> None:
    validations = Validations()
    decision = decide(build(), validations, now)
    assert not decision.eligible and reason in decision.reasons
    assert validations.asked == []  # no provider is asked about a plan that fails first


class Permissive:
    """A faulty schema port that accepts anything; the gate must still not trust it."""

    def violations(self, plan: object) -> tuple[str, ...]:
        return ()


@pytest.mark.parametrize(
    "plan",
    [
        {},
        {"recovery_plan_id": 5},
        {k: v for k, v in BASE.items() if k != "generation"},
        plan_with(lambda p: p.update(candidate_schedules=[1])),
        plan_with(lambda p: p["generation"].update(generator_id="")),
    ],
    ids=[
        "empty",
        "id not text",
        "no generation",
        "candidate not an object",
        "empty generator",
    ],
)
def test_a_faulty_schema_port_cannot_make_a_junk_plan_eligible_or_crash_the_gate(
    plan: Any,
) -> None:
    validations = Validations()
    decision = decide_eligibility(plan, Permissive(), Integrity(), validations, now=NOW)
    assert decision.reasons == (R.PLAN_MALFORMED,) and validations.asked == []


@pytest.mark.parametrize(
    "now",
    [
        None,
        "2026-10-27T08:02:00Z",
        datetime(2026, 10, 27, 8, 2),
        datetime(2026, 10, 27, 11, 2, tzinfo=timezone(timedelta(hours=3))),
    ],
)
def test_a_missing_naive_or_non_utc_clock_is_never_eligible(now: Any) -> None:
    validations = Validations()
    decision = decide(BASE, validations, now)
    assert decision.reasons == (R.CLOCK_INVALID,) and validations.asked == []


# ---- AI-originated plans take the same route; nothing is waived


def test_an_ai_originated_plan_with_self_reported_validity_is_not_eligible() -> None:
    reported = load("recovery-plan.self-reported-valid.json")
    reported["generation"]["generator_id"] = "ai-intelligence"
    for absent in ("ABSENT", RuntimeError("down")):
        assert not decide(reported, Validations(absent)).eligible
    forged = make_fact(
        origin="PRODUCER_SELF_REPORT", validator_id="FIXTURE-NOT-A-VALIDATOR"
    )
    assert not decide(reported, Validations(forged)).eligible
    assert not decide(
        reported, Validations(make_fact(validator_id="ai-intelligence"))
    ).eligible


def test_there_is_no_origin_or_waiver_input_and_the_same_rule_binds_every_origin() -> (
    None
):
    names = list(inspect.signature(decide_eligibility).parameters)
    assert names == ["plan", "schema", "integrity", "validations", "now"]
    for generator in (
        "scheduler-1",
        "ai-intelligence",
        "human-edit",
        "fallback-planner",
    ):
        plan = plan_with(
            lambda p, g=generator: p["generation"].update(generator_id=g), redigest=True
        )
        assert decide(plan, Validations("ABSENT")).reasons == (R.VALIDATION_MISSING,)
        trusted = make_fact(plan_content_digest=plan["content_digest"])
        assert decide(plan, Validations(trusted)).eligible


# ---- the decision is exact-bound, current and not a token


def test_a_decision_permits_only_the_action_of_its_own_plan_while_it_is_current() -> (
    None
):
    decision = decide()
    command = fixture("dispatch")
    own = {
        "world_id": BASE["world_id"],
        "plan_id": BASE["recovery_plan_id"],
        "plan_digest": BASE["content_digest"],
    }
    binding = binding_for(command, **own)
    assert decision.permits(binding, now=NOW)
    for changes in (
        {"world_id": "OTHER"},
        {"plan_id": "other-plan"},
        {"plan_digest": "sha256:" + "0" * 64},
    ):
        assert not decision.permits(binding_for(command, **(own | changes)), now=NOW)
    assert not decision.permits(binding, now=datetime(2026, 10, 27, 8, 5, tzinfo=UTC))
    assert not decision.permits(binding, now=datetime(2026, 10, 27, 8, 2))
    refused = decide(BASE, Validations(make_fact(status="INVALID")))
    assert not refused.permits(binding, now=NOW)


def test_the_decision_is_deterministic_and_the_plan_is_read_once() -> None:
    plan = copy.deepcopy(BASE)
    validations = Validations()
    first = decide(plan, validations)
    assert first == decide(copy.deepcopy(BASE), Validations())
    plan["world_id"] = "CHANGED-AFTER"
    assert first.world_id == BASE["world_id"] and first.eligible


def test_the_log_record_carries_identifiers_and_codes_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="automation.eligibility"):
        decide(BASE, Validations(make_fact(status="INCOMPLETE")))
    record = json.loads(caplog.records[-1].getMessage())
    assert record["status"] == "NOT_ELIGIBLE"
    assert record["reasons"] == ["VALIDATION_INCOMPLETE"]
    assert set(record) == {
        "status",
        "reasons",
        "plan_id",
        "world_id",
        "content_digest",
        "recommended_candidate_id",
        "valid_until",
        "checked_at",
        "evaluated_fingerprint",
    }


# ---- R1: a matching declared digest is not proof of the content in front of the gate


def _first(plan: Json) -> Json:
    return plan["candidate_schedules"][0]["assignments"][0]


TAMPERS: list[tuple[str, Change]] = [
    ("resource", lambda p: _first(p).update(equipment_id="DIFFERENT-EQUIPMENT")),
    ("start time", lambda p: _first(p).update(start_at="2026-10-27T08:06:00Z")),
    ("end time", lambda p: _first(p).update(end_at="2026-10-27T23:00:00Z")),
    ("lot", lambda p: _first(p).update(lot_id="LOT-999")),
    ("batch", lambda p: _first(p).update(batch_id="B-9")),
    ("assignment removed", lambda p: p["candidate_schedules"][0]["assignments"].pop()),
    (
        "candidate algorithm",
        lambda p: p["candidate_schedules"][0]["algorithm"].update(algorithm_id="other"),
    ),
    (
        "candidate horizon",
        lambda p: p["candidate_schedules"][0]["horizon"].update(
            end_at="2026-10-28T20:05:00Z"
        ),
    ),
    ("another candidate", lambda p: p["candidate_schedules"][1]["assignments"].clear()),
    (
        "assumption text",
        lambda p: p["assumptions"].append(
            {"assumption_id": "X", "statement": "changed"}
        ),
    ),
    (
        "objective weight",
        lambda p: p["objective_profile"]["terms"][0].update(weight=99),
    ),
]


@pytest.mark.parametrize(
    "tamper", [case[1] for case in TAMPERS], ids=[case[0] for case in TAMPERS]
)
def test_changed_content_with_the_original_digest_and_report_is_not_eligible(
    tamper: Change,
) -> None:
    plan = plan_with(tamper)
    assert SCHEMA.violations(plan) == ()  # contract-valid, header and digest untouched
    assert plan["content_digest"] == BASE["content_digest"]
    validations = Validations()  # the original independent VALID fact, unchanged
    decision = decide(plan, validations)
    assert not decision.eligible
    assert decision.reasons == (R.PLAN_INTEGRITY_UNVERIFIED,)
    assert (
        validations.asked == []
    )  # the provider is not asked about unverifiable content


@pytest.mark.parametrize(
    "answer",
    [False, "yes", 1, [], None, RuntimeError("down")],
    ids=["False", "text", "one", "list", "None", "raises"],
)
def test_only_an_explicit_true_from_the_integrity_check_counts(answer: Any) -> None:
    class Check:
        def verifies(self, plan: Json) -> Any:
            if isinstance(answer, Exception):
                raise answer
            return answer

    decision = decide(BASE, Validations(), integrity=Check())
    assert not decision.eligible and decision.reasons == (R.PLAN_INTEGRITY_UNVERIFIED,)
    assert decide(BASE, Validations(), integrity=Integrity(True)).eligible


def test_the_integrity_port_sees_a_copy_and_cannot_change_what_was_judged() -> None:
    class Meddler:
        def verifies(self, plan: Json) -> bool:
            plan["world_id"] = "CHANGED-BY-THE-CHECK"
            plan["candidate_schedules"].clear()
            return True

    decision = decide(BASE, integrity=Meddler())
    assert decision.eligible and decision.world_id == BASE["world_id"]
    assert decision.covers(BASE)


def test_the_decision_names_the_exact_content_it_judged_and_keeps_the_producer_digest_apart() -> (
    None
):
    decision = decide()
    assert decision.content_digest == BASE["content_digest"]
    assert decision.evaluated_fingerprint is not None
    assert decision.evaluated_fingerprint != decision.content_digest
    assert decision.covers(copy.deepcopy(BASE))
    assert not decision.covers(plan_with(lambda p: _first(p).update(equipment_id="X")))
    assert not decision.covers(None) and not decision.covers({"a": float("nan")})
    refused = decide(BASE, Validations(make_fact(status="INVALID")))
    assert not refused.covers(BASE)


def test_a_plan_changed_during_the_provider_call_does_not_change_the_decision() -> None:
    plan = copy.deepcopy(BASE)

    class Mutating(Validations):
        def validation(self, plan_id: str, content_digest: str) -> Any:
            plan["candidate_schedules"][0]["assignments"][0]["equipment_id"] = "SWAPPED"
            return super().validation(plan_id, content_digest)

    decision = decide(plan, Mutating())
    assert decision.eligible  # judged on the content copied at entry
    assert decision.covers(BASE) and not decision.covers(plan)  # the consumer can tell


# ---- R2: a faulty or erroneously permissive port never escapes the gate


class Raising:
    def violations(self, plan: object) -> tuple[str, ...]:
        raise RuntimeError("secret internal detail")


class Answering:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def violations(self, plan: object) -> Any:
        return self.answer


@pytest.mark.parametrize(
    "schema",
    [Raising(), Answering(None), Answering("fine"), Answering(7), Answering((1,))],
    ids=["raises", "None", "text", "number", "non-text item"],
)
def test_a_faulty_schema_port_is_not_eligible_and_leaks_nothing(
    schema: Any, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="automation.eligibility"):
        validations = Validations()
        decision = decide_eligibility(BASE, schema, Integrity(), validations, now=NOW)
    assert decision.reasons == (R.PLAN_SCHEMA_UNAVAILABLE,) and not decision.eligible
    assert validations.asked == []
    assert "secret internal detail" not in caplog.text


def test_a_schema_port_that_edits_its_argument_cannot_change_what_was_judged() -> None:
    class Editing:
        def violations(self, plan: Any) -> tuple[str, ...]:
            plan["world_id"] = "CHANGED-BY-THE-SCHEMA"
            plan["candidate_schedules"].clear()
            return ()

    decision = decide_eligibility(BASE, Editing(), Integrity(), Validations(), now=NOW)
    assert decision.eligible and decision.world_id == BASE["world_id"]
    assert decision.covers(BASE)


@pytest.mark.parametrize(
    "key",
    [
        "recovery_plan_id",
        "world_id",
        "content_digest",
        "recommended_candidate_id",
        "generated_at",
        "valid_until",
        "generation",
        "source_snapshot",
        "candidate_schedules",
    ],
)
def test_a_permissive_schema_cannot_hide_a_missing_consumed_field(key: str) -> None:
    plan = {k: v for k, v in BASE.items() if k != key}
    validations = Validations()
    decision = decide_eligibility(
        plan, Permissive(), Integrity(True), validations, now=NOW
    )
    assert decision.reasons == (R.PLAN_MALFORMED,) and validations.asked == []


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p.update(generated_at=5),
        lambda p: p.update(valid_until=None),
        lambda p: p.update(valid_until="not a time"),
        lambda p: p["generation"].update(kind=3),
        lambda p: p["source_snapshot"].update(snapshot_revision=""),
        lambda p: p.update(candidate_schedules={"a": 1}),
    ],
)
def test_a_permissive_schema_cannot_hide_a_mistyped_consumed_field(
    change: Change,
) -> None:
    decision = decide_eligibility(
        plan_with(change), Permissive(), Integrity(True), Validations(), now=NOW
    )
    assert decision.reasons == (R.PLAN_MALFORMED,) and not decision.eligible


def test_a_plan_with_a_non_finite_number_is_malformed() -> None:
    plan = plan_with(lambda p: p.update(unexpected=float("nan")))
    assert decide(plan).reasons == (R.PLAN_MALFORMED,)
    assert decide_eligibility(
        plan, Permissive(), Integrity(True), Validations(), now=NOW
    ).reasons == (R.PLAN_MALFORMED,)


def test_a_malformed_or_raising_fact_still_fails_closed_with_integrity_proven() -> None:
    for value in (
        RuntimeError("down"),
        {"status": "VALID"},
        make_fact(unverified=["x"]),
    ):
        assert not decide(BASE, Validations(value)).eligible
