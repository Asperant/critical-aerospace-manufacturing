"""Fail-closed revalidation: every rejection leaves the submitter untouched.

Development fixtures only (see doubles.py); never REAL AV-SCEN-04 acceptance.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from automation import (
    ActionBinding,
    Reason,
    Status,
    revalidate,
    revalidation_activity,
)
from automation.command import command_digest
from doubles import NOW, PLAN_DIGEST, SCHEMA, Case, build, fixture, moment


def run(case: Case) -> Any:
    return case.guard().submit(case.binding, case.command, now=case.now)


def deny(
    case: Case,
    reason: Reason,
    status: Status = Status.DENIED,
) -> None:
    result = run(case)
    assert result.decision.status is status, result.decision.reasons
    assert reason in result.decision.reasons
    assert not result.sent
    assert case.submitter.sent == []


def test_allowed_sends_the_unchanged_command_once() -> None:
    case = build()
    original = dict(case.command)
    result = run(case)
    assert result.decision.status is Status.ALLOWED and result.sent
    assert case.submitter.sent == [original]
    assert "action_id" not in case.submitter.sent[0]
    assert result.effect_verification == "NOT_VERIFIED"
    assert result.next_step == "VERIFY_CANONICAL_EFFECT"


@pytest.mark.parametrize("name", ["place-hold", "release-hold", "maintenance"])
def test_every_published_command_type_validates(name: str) -> None:
    fresh = {"observed_at": "2026-12-07T11:59:30Z", "max_age_seconds": 300}
    case = build(name, **({"expected": fresh} if name == "maintenance" else {}))
    assert SCHEMA.violations(case.command) == ()
    assert run(case).decision.allowed


def with_command(case: Case, **changes: Any) -> Case:
    command = case.command | changes
    return Case(command, replace(case.binding), case.providers, case.submitter)


def stale_revision(case: Case) -> None:
    case.moved_on()


def other_world(case: Case) -> None:
    case.change("state", world_id="counterfactual-1")


STATE_REJECTIONS: list[tuple[str, Callable[[Case], None], Reason]] = [
    ("stale target", stale_revision, Reason.STATE_STALE),
    (
        "stale related entity",
        lambda c: c.revision("CNC-001", "res-r8"),
        Reason.STATE_STALE,
    ),
    ("other world", other_world, Reason.WORLD_MISMATCH),
    (
        "other environment",
        lambda c: c.change("state", environment_id="env-prod"),
        Reason.ENVIRONMENT_MISMATCH,
    ),
    (
        "counterfactual",
        lambda c: c.change("state", world_kind="COUNTERFACTUAL"),
        Reason.WORLD_NOT_PRIMARY,
    ),
    (
        "replay",
        lambda c: c.change("state", world_kind="REPLAY"),
        Reason.WORLD_NOT_PRIMARY,
    ),
]


@pytest.mark.parametrize(
    ("change", "reason"),
    [(c, r) for _, c, r in STATE_REJECTIONS],
    ids=[n for n, _, _ in STATE_REJECTIONS],
)
def test_state_rejections(change: Callable[[Case], None], reason: Reason) -> None:
    case = build()
    change(case)
    deny(case, reason)


def test_command_precondition_must_match_current_state() -> None:
    case = build()
    case.command = case.command | {"expected": {"expected_revision": "lot-r2"}}
    case.binding = replace(case.binding, command_digest=command_digest(case.command))
    deny(case, Reason.PRECONDITION_STALE)


@pytest.mark.parametrize(
    ("expected", "allowed", "reason"),
    [
        ({"observed_at": "2026-12-07T11:59:30Z", "max_age_seconds": 60}, True, None),
        (
            {"observed_at": "2026-12-07T11:57:00Z", "max_age_seconds": 60},
            False,
            Reason.PRECONDITION_STALE,
        ),
        (
            {"observed_at": "2026-12-07T12:05:00Z", "max_age_seconds": 60},
            False,
            Reason.PRECONDITION_STALE,
        ),
        (
            {"observed_at": "2026-12-07T11:59:30Z"},
            False,
            Reason.PRECONDITION_UNVERIFIABLE,
        ),
        (
            {"observed_at": "2026-12-07T14:59:30+03:00", "max_age_seconds": 60},
            False,
            Reason.PRECONDITION_UNVERIFIABLE,
        ),
    ],
    ids=["fresh", "expired", "future", "no window", "offset"],
)
def test_timestamp_freshness_has_no_invented_threshold(
    expected: dict[str, Any], allowed: bool, reason: Reason | None
) -> None:
    case = build(expected=expected)
    if reason is None:
        assert run(case).decision.allowed is allowed
    else:
        deny(case, reason)


PROVIDER_FAILURES = [
    ("state", None),
    ("state", TimeoutError("slow")),
    ("policy", None),
    ("policy", ConnectionError("down")),
    ("approval", RuntimeError("down")),
    ("validation", RuntimeError("down")),
]


@pytest.mark.parametrize(("name", "value"), PROVIDER_FAILURES)
def test_unavailable_provider_never_allows(name: str, value: Any) -> None:
    case = build()
    case.providers.facts[name] = value
    deny(case, Reason.PROVIDER_UNAVAILABLE, Status.UNAVAILABLE)


@pytest.mark.parametrize(
    ("name", "changes"),
    [
        ("policy", {"decision": "MAYBE"}),
        ("policy", {"human_approval_required": "yes"}),
        ("approval", {"approved_at": moment(-10).replace(tzinfo=None)}),
        (
            "approval",
            {
                "expires_at": moment(50).astimezone(
                    __import__("datetime").timezone(
                        __import__("datetime").timedelta(hours=3)
                    )
                )
            },
        ),
        ("approval", {"authenticated": 1}),
        ("validation", {"result": "OK"}),
        ("validation", {"state_basis": [1]}),
        ("state", {"revisions": [1]}),
    ],
    ids=[
        "policy decision",
        "policy flag",
        "naive approval time",
        "offset expiry",
        "int flag",
        "validation result",
        "validation basis",
        "state revisions",
    ],
)
def test_malformed_provider_fact_never_allows(
    name: str, changes: dict[str, Any]
) -> None:
    case = build()
    case.change(name, **changes)
    deny(case, Reason.PROVIDER_MALFORMED, Status.UNAVAILABLE)


@pytest.mark.parametrize("name", ["state", "policy", "approval", "validation"])
def test_a_provider_answer_of_the_wrong_type_never_allows(name: str) -> None:
    case = build()
    case.providers.facts[name] = "not a fact"
    deny(case, Reason.PROVIDER_MALFORMED, Status.UNAVAILABLE)


def test_policy_denial_and_optional_approval() -> None:
    case = build()
    case.change("policy", decision="DENY")
    deny(case, Reason.POLICY_DENIED)
    free = build()
    free.change("policy", human_approval_required=False)
    free.providers.facts["approval"] = None
    assert run(free).decision.allowed
    assert free.providers.calls["approval"] == 0


APPROVAL_REJECTIONS: list[tuple[str, dict[str, Any], Reason]] = [
    ("expired", {"expires_at": NOW}, Reason.APPROVAL_EXPIRED),
    ("future", {"approved_at": moment(1)}, Reason.APPROVAL_NOT_YET_VALID),
    (
        "other plan digest",
        {"plan_digest": "sha256:" + "b" * 64},
        Reason.APPROVAL_BINDING_MISMATCH,
    ),
    ("other plan", {"plan_id": "plan-2"}, Reason.APPROVAL_BINDING_MISMATCH),
    (
        "other proposal revision",
        {"proposal_revision": "rev-3"},
        Reason.APPROVAL_BINDING_MISMATCH,
    ),
    ("other proposal", {"proposal_id": "prop-2"}, Reason.APPROVAL_BINDING_MISMATCH),
    ("other world", {"world_id": "world-2"}, Reason.APPROVAL_BINDING_MISMATCH),
    ("other action", {"action_ids": ("act-9",)}, Reason.APPROVAL_BINDING_MISMATCH),
    ("automated", {"automated": True}, Reason.APPROVAL_INVALID),
    ("unauthenticated", {"authenticated": False}, Reason.APPROVAL_INVALID),
    ("revoked", {"revoked": True}, Reason.APPROVAL_INVALID),
    ("self approval", {"approver_id": "ai-triage"}, Reason.SELF_APPROVAL),
]


@pytest.mark.parametrize(
    ("changes", "reason"),
    [(c, r) for _, c, r in APPROVAL_REJECTIONS],
    ids=[n for n, _, _ in APPROVAL_REJECTIONS],
)
def test_approval_rejections(changes: dict[str, Any], reason: Reason) -> None:
    case = build()
    case.change("approval", **changes)
    deny(case, reason)


def test_missing_approval_and_expiry_is_not_freshness() -> None:
    missing = build()
    missing.providers.facts["approval"] = None
    deny(missing, Reason.APPROVAL_MISSING)
    stale = build()
    stale.moved_on()  # valid approval, state moved on
    deny(stale, Reason.STATE_STALE)


VALIDATION_REJECTIONS: list[tuple[str, dict[str, Any], Reason]] = [
    (
        "producer self report",
        {"origin": "PRODUCER_SELF_REPORT"},
        Reason.VALIDATION_NOT_INDEPENDENT,
    ),
    (
        "validator is producer",
        {"validator_id": "scheduler-1"},
        Reason.VALIDATION_NOT_INDEPENDENT,
    ),
    (
        "other producer",
        {"plan_producer_id": "scheduler-2"},
        Reason.VALIDATION_NOT_INDEPENDENT,
    ),
    ("invalid", {"result": "INVALID"}, Reason.VALIDATION_NOT_VALID),
    (
        "other plan digest",
        {"plan_digest": "sha256:" + "b" * 64},
        Reason.VALIDATION_BINDING_MISMATCH,
    ),
    ("other world", {"world_id": "world-2"}, Reason.VALIDATION_BINDING_MISMATCH),
    ("other plan", {"plan_id": "plan-2"}, Reason.VALIDATION_BINDING_MISMATCH),
    ("other basis", {"state_basis": ()}, Reason.VALIDATION_BINDING_MISMATCH),
]


@pytest.mark.parametrize(
    ("changes", "reason"),
    [(c, r) for _, c, r in VALIDATION_REJECTIONS],
    ids=[n for n, _, _ in VALIDATION_REJECTIONS],
)
def test_validation_rejections(changes: dict[str, Any], reason: Reason) -> None:
    case = build()
    case.change("validation", **changes)
    deny(case, reason)


def test_missing_validation_report() -> None:
    case = build()
    case.providers.facts["validation"] = None
    deny(case, Reason.VALIDATION_MISSING)


def test_command_must_be_the_approved_one() -> None:
    schema = build()
    schema.command = schema.command | {"action_id": "act-1"}
    deny(schema, Reason.COMMAND_SCHEMA_INVALID)

    altered = build()
    altered.command = altered.command | {"resource_id": "CNC-002"}
    deny(altered, Reason.PAYLOAD_MISMATCH)

    other_type = build("place-hold")
    other_type.binding = replace(other_type.binding, command_type="DispatchLot")
    deny(other_type, Reason.COMMAND_MISMATCH)

    target = build()
    target.binding = replace(target.binding, target_id="LOT-002")
    deny(target, Reason.COMMAND_MISMATCH)

    world = build()
    world.binding = replace(world.binding, world_id="world-2")
    deny(world, Reason.WORLD_MISMATCH)

    no_basis = build()
    no_basis.binding = replace(
        no_basis.binding, state_basis=no_basis.binding.state_basis[1:]
    )
    deny(no_basis, Reason.BASIS_MISSING_TARGET)


def test_clock_must_be_an_explicit_utc_instant() -> None:
    case = build()
    for bad in (
        NOW.replace(tzinfo=None),
        moment(0).astimezone(
            __import__("datetime").timezone(__import__("datetime").timedelta(hours=3))
        ),
    ):
        case.now = bad
        deny(case, Reason.CLOCK_INVALID)
    assert case.providers.calls == {}


def test_checks_stop_at_the_first_failing_group() -> None:
    case = build()
    stale_revision(case)
    deny(case, Reason.STATE_STALE)
    assert dict(case.providers.calls) == {"state": 1}


BAD_BINDINGS: list[tuple[str, Callable[[dict[str, Any]], None]]] = [
    ("digest type", lambda p: p.update(plan_digest=7)),
    ("short digest", lambda p: p.update(command_digest="sha256:abc")),
    ("empty id", lambda p: p.update(action_id="")),
    ("spaced id", lambda p: p.update(world_id="a b")),
    ("none revision", lambda p: p["state_basis"][0].update(revision=None)),
    ("bool version", lambda p: p.update(command_version=True)),
    ("other version", lambda p: p.update(command_version=2)),
    ("extra key", lambda p: p.update(extra="x")),
    ("missing key", lambda p: p.pop("plan_id")),
    ("empty basis", lambda p: p.update(state_basis=[])),
    ("duplicate basis", lambda p: p["state_basis"].append(dict(p["state_basis"][0]))),
    ("basis shape", lambda p: p.update(state_basis=["x"])),
]


@pytest.mark.parametrize(
    "mutate", [m for _, m in BAD_BINDINGS], ids=[n for n, _ in BAD_BINDINGS]
)
def test_malformed_activity_input_is_denied_without_provider_calls(
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    case = build()
    payload: dict[str, Any] = {
        "binding": _payload(case.binding),
        "command": case.command,
    }
    mutate(payload["binding"])
    record = revalidation_activity(payload, case.ports(), now=NOW)
    assert record["status"] == "DENIED"
    assert record["reasons"] == ["MALFORMED_REQUEST"]
    assert case.providers.calls == {}


def _payload(binding: ActionBinding) -> dict[str, Any]:
    keys = [k for k in binding.__dataclass_fields__ if k != "state_basis"]
    data: dict[str, Any] = {k: getattr(binding, k) for k in keys}
    data["state_basis"] = [
        {"entity_type": r.entity_type, "entity_id": r.entity_id, "revision": r.revision}
        for r in binding.state_basis
    ]
    return data


def test_activity_allows_exact_input_and_denies_a_non_mapping() -> None:
    case = build()
    payload = {"binding": _payload(case.binding), "command": case.command}
    record = revalidation_activity(payload, case.ports(), now=NOW)
    assert record["status"] == "ALLOWED" and record["policy_revision"] == "policy-r4"
    assert revalidation_activity("x", case.ports(), now=NOW)["reasons"] == [
        "MALFORMED_REQUEST"
    ]


def test_digest_is_independent_of_key_order() -> None:
    command = fixture()
    shuffled = dict(reversed(list(command.items())))
    assert command_digest(command) == command_digest(shuffled)
    assert command_digest(command) != command_digest(command | {"resource_id": "x"})


def test_decision_record_carries_identifiers_not_payload_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    case = build("place-hold")
    with caplog.at_level(logging.INFO):
        decision = revalidate(case.binding, case.command, case.ports(), now=NOW)
    assert decision.allowed
    text = caplog.text
    assert case.command["correlation_id"] in text
    assert case.command["hold_reason"] not in text
    assert PLAN_DIGEST not in text
    assert set(decision.record()) == {
        "status",
        "reasons",
        "action_id",
        "world_id",
        "command_id",
        "correlation_id",
        "checked_at",
        "policy_revision",
    }


def test_revalidate_reads_the_callers_command_once() -> None:
    case = build()
    case.command = case.command | {"expected": {"expected_revision": "lot-r2"}}
    case.binding = replace(case.binding, command_digest=command_digest(case.command))
    original = case.command

    def late_fix(name: str) -> None:
        if name == "state":  # a provider rewrites the caller's object mid-check
            original["expected"] = {"expected_revision": "lot-r3"}

    case.providers.on_call = late_fix
    decision = revalidate(case.binding, original, case.ports(), now=NOW)
    assert decision.reasons == (Reason.PRECONDITION_STALE,)
