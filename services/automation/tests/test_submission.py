"""Guarded submission: snapshot, identity, rechecks and uncertain outcomes."""

from __future__ import annotations

import inspect
import re
from dataclasses import replace
from typing import Any

import pytest
from automation import (
    GuardedSubmitter,
    Reason,
    ReconciliationFact,
    Status,
    SubmitOutcome,
    SubmitStatus,
    capabilities,
)
from automation.command import command_digest
from doubles import NOW, ROOT, Case, binding_for, build

UNRESOLVED = SubmitOutcome(SubmitStatus.UNRESOLVED)


class Reconciler:
    def __init__(self, case: Case, **changes: Any) -> None:
        self.case = case
        self.changes = changes
        self.calls = 0
        self.result: Any = "fact"

    def lookup(self, binding: Any, command_id: str, idempotency_key: str) -> Any:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        if self.result is None:
            return None
        fact = ReconciliationFact(
            binding.world_id,
            command_id,
            idempotency_key,
            command_digest(self.case.command),
            "ACCEPTED",
            "out-9",
        )
        return replace(fact, **self.changes)


def unresolved(case: Case, reconciler: Reconciler | None = None) -> GuardedSubmitter:
    case.submitter.outcome = TimeoutError("no answer")
    guard = GuardedSubmitter(case.submitter, case.ports(), reconciler)
    first = guard.submit(case.binding, case.command, now=NOW)
    assert first.sent and first.outcome == UNRESOLVED
    return guard


@pytest.mark.parametrize(
    "failure", [TimeoutError("no answer"), ConnectionError("reset"), RuntimeError("x")]
)
def test_a_failed_send_is_unresolved_and_is_not_retried(failure: Exception) -> None:
    case = build()
    case.submitter.outcome = failure
    guard = case.guard()
    first = guard.submit(case.binding, case.command, now=NOW)
    assert first.outcome == UNRESOLVED and first.next_step == "LOOKUP_CANONICAL_EFFECT"
    again = guard.submit(case.binding, case.command, now=NOW)
    assert not again.sent and again.decision.reasons == (
        Reason.PRIOR_ATTEMPT_UNRESOLVED,
    )
    assert len(case.submitter.sent) == 1


def test_garbage_from_the_submitter_is_unresolved() -> None:
    case = build()
    case.submitter.outcome = "accepted"
    assert (
        case.guard().submit(case.binding, case.command, now=NOW).outcome == UNRESOLVED
    )


def test_a_caller_flag_cannot_unlock_an_uncertain_action() -> None:
    case = build()
    guard = unresolved(case)
    assert "acknowledge_unresolved" not in inspect.signature(guard.submit).parameters
    flags: dict[str, Any] = {"acknowledge_unresolved": True}
    with pytest.raises(TypeError):
        guard.submit(case.binding, case.command, now=NOW, **flags)
    assert len(case.submitter.sent) == 1


@pytest.mark.parametrize(
    ("setup", "reason", "status"),
    [
        ("none", Reason.PROVIDER_UNAVAILABLE, Status.UNAVAILABLE),
        ("missing", Reason.PROVIDER_UNAVAILABLE, Status.UNAVAILABLE),
        ("raises", Reason.PROVIDER_UNAVAILABLE, Status.UNAVAILABLE),
        ("malformed", Reason.PROVIDER_MALFORMED, Status.UNAVAILABLE),
        ("unresolved fact", Reason.PROVIDER_MALFORMED, Status.UNAVAILABLE),
        ("other command", Reason.RECONCILIATION_MISMATCH, Status.DENIED),
        ("other key", Reason.RECONCILIATION_MISMATCH, Status.DENIED),
        ("other digest", Reason.RECONCILIATION_MISMATCH, Status.DENIED),
        ("other world", Reason.RECONCILIATION_MISMATCH, Status.DENIED),
        ("unknown", Reason.RECONCILIATION_UNRESOLVED, Status.DENIED),
    ],
)
def test_no_wrong_or_incomplete_resolution_unlocks_a_send(
    setup: str, reason: Reason, status: Status
) -> None:
    case = build()
    changes: dict[str, Any] = {
        "other command": {"command_id": "66666666-6666-4666-8666-666666666666"},
        "other key": {"idempotency_key": "other-key"},
        "other digest": {"command_digest": "sha256:" + "c" * 64},
        "other world": {"world_id": "world-2"},
        "unknown": {"status": "UNKNOWN", "outcome_id": None},
        "malformed": {"status": "MAYBE"},
        "unresolved fact": {"status": "UNRESOLVED"},
    }.get(setup, {})
    reconciler = Reconciler(case, **changes)
    if setup == "none":
        guard = unresolved(case)
    else:
        guard = unresolved(case, reconciler)
        reconciler.result = {"missing": None, "raises": TimeoutError()}.get(
            setup, "fact"
        )
    result = guard.reconcile(case.binding, case.command, now=NOW)
    assert result.decision.status is status and reason in result.decision.reasons
    assert not result.sent and not result.duplicate
    again = guard.submit(case.binding, case.command, now=NOW)
    assert not again.sent and len(case.submitter.sent) == 1


@pytest.mark.parametrize("status", ["ACCEPTED", "REJECTED", "CONFLICT"])
def test_a_resolved_outcome_is_recorded_and_never_sent_again(status: str) -> None:
    case = build()
    reconciler = Reconciler(case, status=status)
    guard = unresolved(case, reconciler)
    case.moved_on()  # the canonical side has moved; fresh state would deny anyway
    done = guard.reconcile(case.binding, case.command, now=NOW)
    assert done.duplicate and not done.sent and not done.decision.allowed
    assert done.outcome == SubmitOutcome(SubmitStatus(status), "out-9")
    later = guard.submit(case.binding, case.command, now=NOW)
    assert later.duplicate and later.decision.reasons == (Reason.ALREADY_SUBMITTED,)
    assert len(case.submitter.sent) == 1
    repeat = guard.reconcile(case.binding, case.command, now=NOW)
    assert repeat.duplicate and repeat.outcome == done.outcome
    assert reconciler.calls == 1


def test_reconcile_does_not_look_up_while_a_send_is_in_flight() -> None:
    case = build()
    reconciler = Reconciler(case)
    guard = GuardedSubmitter(case.submitter, case.ports(), reconciler)
    seen: list[Any] = []
    case.submitter.before_return = lambda: seen.append(
        guard.reconcile(case.binding, case.command, now=NOW)
    )
    guard.submit(case.binding, case.command, now=NOW)
    assert seen[0].decision.reasons == (Reason.PRIOR_ATTEMPT_UNRESOLVED,)
    assert reconciler.calls == 0


def test_reconcile_needs_an_earlier_attempt_with_the_same_identity() -> None:
    case = build()
    reconciler = Reconciler(case)
    guard = GuardedSubmitter(case.submitter, case.ports(), reconciler)
    nothing = guard.reconcile(case.binding, case.command, now=NOW)
    assert nothing.decision.reasons == (Reason.NO_PRIOR_ATTEMPT,)
    other = unresolved(case, reconciler)
    changed = case.command | {"resource_id": "CNC-002"}
    result = other.reconcile(binding_for(changed), changed, now=NOW)
    assert result.decision.reasons == (Reason.IDENTITY_CONFLICT,)
    assert reconciler.calls == 0


def test_accepted_action_is_not_sent_twice_even_after_state_moved_on() -> None:
    case = build()
    guard = case.guard()
    first = guard.submit(case.binding, case.command, now=NOW)
    case.moved_on()  # Core's own acceptance moved the revision
    second = guard.submit(case.binding, case.command, now=NOW)
    assert first.sent and first.decision.allowed
    assert second.duplicate and not second.sent and not second.decision.allowed
    assert second.decision.reasons == (Reason.ALREADY_SUBMITTED,)
    assert second.outcome == first.outcome
    assert len(case.submitter.sent) == 1


def test_reused_identity_with_altered_content_is_rejected() -> None:
    case = build()
    guard = case.guard()
    guard.submit(case.binding, case.command, now=NOW)
    altered = case.command | {"resource_id": "CNC-002"}
    result = guard.submit(binding_for(altered), altered, now=NOW)
    assert result.decision.reasons == (Reason.IDENTITY_CONFLICT,) and not result.sent
    new_id = case.command | {"command_id": "44444444-4444-4444-8444-444444444444"}
    result = guard.submit(binding_for(new_id), new_id, now=NOW)
    assert result.decision.reasons == (Reason.IDENTITY_CONFLICT,) and not result.sent
    assert len(case.submitter.sent) == 1


def test_another_action_cannot_reuse_a_command_id_or_key() -> None:
    case = build()
    guard = case.guard()
    guard.submit(case.binding, case.command, now=NOW)
    case.change("approval", action_ids=("act-2",))
    result = guard.submit(
        binding_for(case.command, action_id="act-2"), case.command, now=NOW
    )
    assert result.decision.reasons == (Reason.IDENTITY_CONFLICT,) and not result.sent


def test_sequential_commands_are_each_revalidated() -> None:
    case = build()
    guard = case.guard()
    one = guard.submit(case.binding, case.command, now=NOW)
    second_command = case.command | {
        "command_id": "55555555-5555-4555-8555-555555555555",
        "idempotency_key": "dispatch-002",
    }
    second = binding_for(second_command, action_id="act-2")
    case.change("approval", action_ids=("act-1", "act-2"))
    case.moved_on()  # state moved after the first command
    two = guard.submit(second, second_command, now=NOW)
    assert one.sent and not two.sent
    assert Reason.STATE_STALE in two.decision.reasons
    case.change("policy", decision="DENY")  # a later policy change also blocks
    three = guard.submit(second, second_command, now=NOW)
    assert Reason.STATE_STALE in three.decision.reasons
    assert case.providers.calls["state"] == 3 and len(case.submitter.sent) == 1


def test_a_reentrant_attempt_while_sending_is_not_a_second_send() -> None:
    case = build()
    guard = case.guard()
    seen: list[Any] = []
    case.submitter.before_return = lambda: seen.append(
        guard.submit(case.binding, case.command, now=NOW)
    )
    guard.submit(case.binding, case.command, now=NOW)
    assert seen[0].decision.reasons == (Reason.PRIOR_ATTEMPT_UNRESOLVED,)
    assert len(case.submitter.sent) == 1


def mutate_top_level(case: Case) -> None:
    case.command["resource_id"] = "OTHER-RESOURCE"


def mutate_nested(case: Case) -> None:
    case.command["target"]["entity_id"] = "LOT-999"
    case.command["expected"]["expected_revision"] = "lot-r9"


@pytest.mark.parametrize("provider", ["state", "policy", "approval", "validation"])
@pytest.mark.parametrize("mutate", [mutate_top_level, mutate_nested])
def test_changing_the_callers_command_during_checks_cannot_change_what_is_sent(
    provider: str, mutate: Any
) -> None:
    case = build()
    original = {**case.command, "target": dict(case.command["target"])}
    original["expected"] = dict(case.command["expected"])
    case.providers.on_call = lambda name: mutate(case) if name == provider else None
    result = case.guard().submit(case.binding, case.command, now=NOW)
    assert result.sent and result.decision.allowed
    assert case.submitter.sent == [original]
    assert command_digest(case.submitter.sent[0]) == case.binding.command_digest


def test_what_the_submitter_changes_in_its_copy_does_not_reach_the_ledger() -> None:
    case = build()
    case.submitter.before_return = lambda: case.submitter.sent[0].update(
        resource_id="X"
    )
    guard = case.guard()
    guard.submit(case.binding, case.command, now=NOW)
    again = guard.submit(case.binding, case.command, now=NOW)
    assert again.decision.reasons == (Reason.ALREADY_SUBMITTED,)


def test_an_invalid_command_never_reaches_the_submitter() -> None:
    case = build()
    bads: list[Any] = [{"command_type": "DispatchLot"}, None, "x", {1, 2}]
    for bad in bads:
        result = case.guard().submit(case.binding, bad, now=NOW)
        assert result.decision.status is Status.DENIED and not result.sent
    assert case.submitter.sent == []


def test_submission_has_two_public_entry_points_and_no_send_bypass() -> None:
    public = [n for n in dir(GuardedSubmitter) if not n.startswith("_")]
    assert public == ["reconcile", "submit"]


def test_pending_bindings_match_the_canonical_edges() -> None:
    text = (ROOT / "docs" / "05_Dependency_Graph.md").read_text(encoding="utf-8")
    info = capabilities()
    assert not info.real_adapters and not info.ready_for_real_execution
    edges = {b.edge: b for b in info.pending_bindings.values() if b.edge}
    assert sorted(edges) == [f"DEP-{n:03d}" for n in range(96, 102)]
    for edge, binding in edges.items():
        block = re.search(rf"^{edge}:\n(?:  .*\n)+", text, re.MULTILINE)
        assert block is not None, edge
        body = block.group(0)
        assert f"predecessor: {{node: {binding.node}," in body
        assert "successor: {node: DN-AUTO-EXEC," in body
        assert "strength: HARD, blocking_stage: INTEGRATION" in body
        assert f"required_readiness: {binding.readiness}}}" in body
    validator = info.pending_bindings["independent plan validator"]
    assert validator.edge is None and validator.node == "DN-SCH-VALID"
    assert all(b.state == "NOT_BOUND" for b in info.pending_bindings.values())
