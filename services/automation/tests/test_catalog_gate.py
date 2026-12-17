"""ActionCatalog and authorization gate (FR-AUTO-012, FR-AUTO-013).

Development test doubles stand behind the context, approval and validator ports.
The policy is the real ``HITL-AUTHORITY`` artifact except where a stub is named, so
nothing here is AV-SCEN-04 acceptance or a real producer binding.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, cast

import pytest
from automation import (
    DEFAULT_CATALOG,
    ActionBinding,
    ActionCatalog,
    ActionGate,
    CatalogEntry,
    GatePolicyPort,
    GateReason,
    GateStatus,
    GuardedSubmitter,
    PolicyContext,
    Ports,
    Reason,
    capabilities,
)
from automation.model import MalformedRequest
from cap_authority_policy import (
    AuthorityPolicy,
    Decision,
    EvaluationContext,
    PolicyResult,
)
from doubles import CONTRACTS, SCHEMA, Case, binding_for, build, moment

POLICY = AuthorityPolicy.load_default()
VERSION = POLICY.policy_version
GATES = (
    "scope_bounded",
    "validation_deterministic",
    "state_fresh",
    "preconditions_explicit",
    "impact_acceptable",
    "policy_preapproved",
    "auditable",
    "trigger_fact_verified",
)
NARROW = "NARROW_PROTECTIVE"


def context(**changes: Any) -> PolicyContext:
    base: dict[str, Any] = {
        "policy_version": VERSION,
        "world_type": "PRIMARY",
        "variant": None,
    } | dict.fromkeys(GATES, True)
    return PolicyContext(**(base | changes))


def gate_for(name: str, ctx: PolicyContext, gate: ActionGate | None = None) -> Any:
    case = build(name)
    return (gate or ActionGate(POLICY)).decide(case.binding, ctx)


class Contexts:
    def __init__(self, value: Any) -> None:
        self.value = value
        self.calls = 0

    def context(self, binding: ActionBinding) -> Any:
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


@dataclass
class StubPolicy:
    result: Any

    def evaluate(self, context: EvaluationContext | Mapping[str, object]) -> Any:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def result(decision: Decision, **changes: Any) -> PolicyResult:
    base: dict[str, Any] = {
        "action_id": "PlaceLotOnHold",
        "policy_id": POLICY.policy_id,
        "policy_version": VERSION,
        "authority_level": None,
        "decision": decision,
        "reason_code": "POLICY_CLASSIFIED",
    }
    return PolicyResult(**(base | changes))


def entry(**fields: Any) -> CatalogEntry:
    base: dict[str, Any] = {
        "action_id": "A",
        "action_version": 1,
        "command_type": "A",
        "command_version": 1,
    }
    return CatalogEntry(**(base | fields))


def guarded(case: Case, contexts: Contexts, policy: Any = POLICY) -> GuardedSubmitter:
    port = GatePolicyPort(ActionGate(policy), contexts)
    ports = Ports(SCHEMA, case.providers, port, case.providers, case.providers)
    return GuardedSubmitter(case.submitter, ports)


# ---- catalog: closed, immutable, and tied to published facts


def test_the_catalog_is_exactly_the_actions_with_a_policy_and_a_core_command() -> None:
    commands = {
        (c["command_type"], c["command_version"])
        for path in CONTRACTS.glob("operational-command.*.json")
        if "schema" not in path.name
        for c in [json.loads(path.read_text(encoding="utf-8"))]
    }
    both = {
        action
        for action in POLICY.action_ids
        if (action, 1) in commands  # the Core v1 command carries the action's name
    }
    assert (
        DEFAULT_CATALOG.action_ids
        == both
        == {
            "PlaceLotOnHold",
            "ReleaseMaterialHold",
            "CreateMaintenanceWorkOrder",
            "DispatchLot",
        }
    )
    for entry in DEFAULT_CATALOG.entries.values():
        assert (entry.command_type, entry.command_version) in commands
    assert ("DispatchLot", 1) in commands and "DispatchLot" in POLICY.action_ids
    assert POLICY.action_ids - DEFAULT_CATALOG.action_ids == {
        "IsolateMachine",
        "ReleaseMachineIsolation",
        "ActivateSchedule",
        "UpdateLotPriority",
        "ExecuteApprovedReworkDirective",
    }


def test_the_catalog_cannot_change_after_construction() -> None:
    with pytest.raises(AttributeError):
        DEFAULT_CATALOG.__setattr__("entries", {})
    with pytest.raises(AttributeError):
        DEFAULT_CATALOG.__setattr__("_by_action", {})
    with pytest.raises(TypeError):
        cast("Any", DEFAULT_CATALOG.entries)["Evil"] = entry(action_id="Evil")
    public = [name for name in dir(DEFAULT_CATALOG) if not name.startswith("_")]
    assert sorted(public) == ["action_ids", "entries", "entry", "for_command"]


@pytest.mark.parametrize(
    "entries",
    [
        (),
        (entry(), entry(command_type="B")),
        (entry(), entry(action_id="B")),
        (entry(action_id=" A"),),
        (entry(action_version=0),),
        (entry(action_version=True),),
        (entry(command_version=1.0),),
        ({"action_id": "A"},),
    ],
)
def test_malformed_or_duplicate_entries_are_rejected(entries: Any) -> None:
    with pytest.raises(ValueError, match="ACTION_CATALOG"):
        ActionCatalog(entries)


@pytest.mark.parametrize(
    ("command_type", "version"),
    [("PlaceLotOnHold", "1"), ("PlaceLotOnHold", True), ("PlaceLotOnHold", 1.0)]
    + [("placelotonhold", 1), (b"PlaceLotOnHold", 1), (None, 1)]
    + [("PlaceLotOnHold", 2)],
)
def test_a_command_is_found_only_by_its_exact_type_and_integer_version(
    command_type: Any, version: Any
) -> None:
    assert DEFAULT_CATALOG.for_command(command_type, version) is None
    assert DEFAULT_CATALOG.entry(command_type) is None or command_type in (
        DEFAULT_CATALOG.action_ids
    )


# ---- gate: the policy decides, the gate never grants an approval


@pytest.mark.parametrize(
    ("name", "variant", "status", "decision", "level"),
    [
        ("place-hold", None, GateStatus.APPROVAL_REQUIRED, "HUMAN_REQUIRED", "L3"),
        ("place-hold", NARROW, GateStatus.PERMITTED, "AUTO_ALLOWED", "L2"),
        ("release-hold", None, GateStatus.APPROVAL_REQUIRED, "HUMAN_REQUIRED", "L3"),
        (
            "release-hold",
            "QUALITY_OR_ENGINEERING",
            GateStatus.APPROVAL_REQUIRED,
            "HUMAN_REQUIRED",
            "L3",
        ),
        ("maintenance", None, GateStatus.APPROVAL_REQUIRED, "HUMAN_REQUIRED", "L3"),
    ],
)
def test_the_outcome_is_the_policys_outcome(
    name: str, variant: str | None, status: GateStatus, decision: str, level: str
) -> None:
    out = gate_for(name, context(variant=variant))
    assert (out.status, out.decision, out.authority_level) == (status, decision, level)
    assert out.policy_version == VERSION and not out.dual_approval_required


@pytest.mark.parametrize(
    ("gate", "reason"),
    [
        ("policy_preapproved", "POLICY_NOT_PREAPPROVED"),
        ("state_fresh", "STATE_NOT_FRESH"),
        ("validation_deterministic", "VALIDATION_NOT_DETERMINISTIC"),
        ("preconditions_explicit", "PRECONDITIONS_NOT_EXPLICIT"),
        ("auditable", "EXECUTION_NOT_AUDITABLE"),
        ("scope_bounded", "LEVEL2_ELIGIBILITY_FAILED"),
        ("impact_acceptable", "LEVEL2_ELIGIBILITY_FAILED"),
    ],
)
def test_one_failed_gate_denies_automatic_action_and_stale_state_even_with_approval(
    gate: str, reason: str
) -> None:
    for variant in (NARROW, None):  # a required human approval cannot repair these
        out = gate_for("place-hold", context(variant=variant, **{gate: False}))
        denied = out.status is GateStatus.DENIED
        if variant is None and reason == "LEVEL2_ELIGIBILITY_FAILED":
            assert not denied  # the broad variant never relied on the Level 2 gates
        else:
            assert denied and out.reason == reason


def test_the_unverified_trigger_fact_matters_only_where_the_policy_says_so() -> None:
    out = gate_for("place-hold", context(variant=NARROW, trigger_fact_verified=False))
    assert out.status is GateStatus.PERMITTED


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"world_type": "COUNTERFACTUAL"}, "WORLD_NOT_ALLOWED"),
        ({"world_type": "SYNTHETIC"}, "WORLD_NOT_ALLOWED"),
        ({"world_type": "PRODUCTION"}, "POLICY_CONTEXT_INVALID"),
        ({"policy_version": "9.9.9"}, "POLICY_VERSION_MISMATCH"),
        ({"variant": "SELF_CHOSEN"}, "ACTION_VARIANT_UNSUPPORTED"),
        ({"world_type": ""}, GateReason.CONTEXT_MALFORMED),
        ({"policy_version": " 1.0.0"}, GateReason.CONTEXT_MALFORMED),
        ({"state_fresh": 1}, GateReason.CONTEXT_MALFORMED),
        ({"variant": ""}, GateReason.CONTEXT_MALFORMED),
    ],
)
def test_a_wrong_world_policy_version_variant_or_context_is_denied(
    changes: dict[str, Any], reason: str
) -> None:
    out = gate_for("place-hold", context(**changes))
    assert out.status is GateStatus.DENIED and out.reason == reason


def test_dispatch_is_denied_by_default_and_only_the_approved_variant_is_l2() -> None:
    default = gate_for("dispatch", context())
    assert default.status is GateStatus.DENIED

    routine = gate_for("dispatch", context(variant="ROUTINE_ACTIVE_VALIDATED_SCHEDULE"))
    assert (routine.status, routine.decision, routine.authority_level) == (
        GateStatus.PERMITTED,
        "AUTO_ALLOWED",
        "L2",
    )

    unsupported = gate_for("dispatch", context(variant="NARROW_PROTECTIVE"))
    assert unsupported.status is GateStatus.DENIED
    assert unsupported.reason == "ACTION_VARIANT_UNSUPPORTED"


def test_every_dispatch_l2_gate_must_be_true() -> None:
    for gate in GATES[:-1]:
        denied = gate_for(
            "dispatch",
            context(variant="ROUTINE_ACTIVE_VALIDATED_SCHEDULE", **{gate: False}),
        )
        assert denied.status is GateStatus.DENIED, gate
        assert denied.reason, gate


def test_an_action_the_catalog_does_not_carry_is_not_supported() -> None:
    everything_true = context(variant=NARROW)
    place = build("place-hold").binding
    other_version = replace(place, command_version=2)
    assert ActionGate(POLICY).decide(other_version, everything_true).reason == (
        GateReason.NOT_SUPPORTED
    )


def test_a_catalog_entry_at_another_action_version_is_denied_by_the_policy() -> None:
    catalog = ActionCatalog((CatalogEntry("PlaceLotOnHold", 2, "PlaceLotOnHold", 1),))
    out = gate_for("place-hold", context(), ActionGate(POLICY, catalog))
    assert out.reason == "ACTION_VERSION_MISMATCH"


@pytest.mark.parametrize(
    ("policy_result", "status", "reason"),
    [
        (
            result(Decision.DENIED, reason_code="X_DENIED"),
            GateStatus.DENIED,
            "X_DENIED",
        ),
        (
            result(Decision.BREAK_GLASS_ONLY),
            GateStatus.DENIED,
            GateReason.BREAK_GLASS_NOT_AUTOMATABLE,
        ),
        (
            result(Decision.AUTO_ALLOWED, hard_human_required=True),
            GateStatus.DENIED,
            GateReason.POLICY_INCONSISTENT,
        ),
        (
            result(Decision.AUTO_ALLOWED, dual_approval_required=True),
            GateStatus.DENIED,
            GateReason.POLICY_INCONSISTENT,
        ),
        (
            result(Decision.HUMAN_REQUIRED, dual_approval_required=True),
            GateStatus.DENIED,
            GateReason.POLICY_INCONSISTENT,
        ),
        (
            result(Decision.DUAL_APPROVAL_REQUIRED),
            GateStatus.DENIED,
            GateReason.POLICY_INCONSISTENT,
        ),
        (
            result(Decision.HUMAN_REQUIRED, action_id="IsolateMachine"),
            GateStatus.DENIED,
            GateReason.POLICY_INCONSISTENT,
        ),
        (
            result(Decision.HUMAN_REQUIRED, policy_version="0.0.1"),
            GateStatus.DENIED,
            GateReason.POLICY_INCONSISTENT,
        ),
        ("AUTO_ALLOWED", GateStatus.DENIED, GateReason.POLICY_MALFORMED),
        (None, GateStatus.DENIED, GateReason.POLICY_MALFORMED),
        (RuntimeError("down"), GateStatus.DENIED, GateReason.POLICY_UNAVAILABLE),
    ],
)
def test_a_faulty_or_contradictory_policy_answer_never_allows(
    policy_result: Any, status: GateStatus, reason: str
) -> None:
    gate = ActionGate(StubPolicy(policy_result))
    out = gate_for("place-hold", context(), gate)
    assert (out.status, out.reason) == (status, reason)


# ---- in the execution path: the gate feeds the guard, and automation cannot self-authorize


def test_a_required_approval_is_still_required_by_the_guard() -> None:
    case = build("place-hold")
    contexts = Contexts(context())
    ok = guarded(case, contexts).submit(case.binding, case.command, now=case.now)
    assert ok.sent and ok.decision.allowed
    assert case.providers.calls["approval"] == 1

    for reason, changes in (
        (Reason.APPROVAL_MISSING, None),
        (Reason.APPROVAL_INVALID, {"automated": True}),
        (Reason.APPROVAL_INVALID, {"authenticated": False}),
        (Reason.SELF_APPROVAL, {"approver_id": "ai-triage"}),
        (Reason.APPROVAL_EXPIRED, {"expires_at": moment(-1)}),
    ):
        refused = build("place-hold")
        if changes is None:
            refused.providers.facts["approval"] = None
        else:
            refused.change("approval", **changes)
        out = guarded(refused, Contexts(context())).submit(
            refused.binding, refused.command, now=refused.now
        )
        assert not out.sent and reason in out.decision.reasons, reason
        assert not refused.submitter.sent


def test_an_automatic_action_needs_no_approval_but_every_policy_gate() -> None:
    case = build("place-hold")
    out = guarded(case, Contexts(context(variant=NARROW))).submit(
        case.binding, case.command, now=case.now
    )
    assert out.sent and case.providers.calls["approval"] == 0
    stale = build("place-hold")
    refused = guarded(
        stale, Contexts(context(variant=NARROW, state_fresh=False))
    ).submit(stale.binding, stale.command, now=stale.now)
    assert not refused.sent and Reason.POLICY_DENIED in refused.decision.reasons


@pytest.mark.parametrize(
    "ctx",
    [
        context(world_type="COUNTERFACTUAL"),
        context(policy_version="9.9.9"),
        context(variant="SELF_CHOSEN"),
        context(state_fresh=1),
    ],
)
def test_a_denying_context_stops_the_send(ctx: Any) -> None:
    case = build("place-hold")
    out = guarded(case, Contexts(ctx)).submit(case.binding, case.command, now=case.now)
    assert not out.sent and not case.submitter.sent and not out.decision.allowed


def test_an_action_outside_the_catalog_is_denied_before_any_send() -> None:
    case = build("dispatch")
    out = guarded(case, Contexts(context(variant=NARROW))).submit(
        case.binding, case.command, now=case.now
    )
    assert not out.sent and Reason.POLICY_DENIED in out.decision.reasons


def test_dual_approval_is_denied_because_the_guard_holds_one_approval() -> None:
    case = build("place-hold")
    dual = result(Decision.DUAL_APPROVAL_REQUIRED, dual_approval_required=True)
    out = guarded(case, Contexts(context()), StubPolicy(dual)).submit(
        case.binding, case.command, now=case.now
    )
    assert not out.sent and Reason.POLICY_DENIED in out.decision.reasons
    assert case.providers.calls["approval"] == 0


@pytest.mark.parametrize("value", [None, RuntimeError("down")])
def test_an_unavailable_context_never_allows(value: Any) -> None:
    case = build("place-hold")
    out = guarded(case, Contexts(value)).submit(
        case.binding, case.command, now=case.now
    )
    assert not out.sent and out.decision.reasons == (Reason.PROVIDER_UNAVAILABLE,)


def test_the_requester_cannot_carry_an_authority_claim() -> None:
    case = build("place-hold")
    contexts = Contexts(context())
    forged = case.command | {"authority_level": "L2", "approved_by": "automation"}
    out = guarded(case, contexts).submit(case.binding, forged, now=case.now)
    assert not out.sent and Reason.COMMAND_SCHEMA_INVALID in out.decision.reasons
    assert contexts.calls == 0  # refused before any policy question
    payload = {"variant": NARROW}  # nor can a binding choose its own variant
    with pytest.raises(MalformedRequest):
        binding_for(case.command, **payload)
    assert "variant" not in ActionBinding.__dataclass_fields__


def test_the_gate_leaves_a_safe_record_and_the_pending_list_names_the_provider(
    caplog: pytest.LogCaptureFixture,
) -> None:
    case = build("place-hold")
    with caplog.at_level("INFO", logger="automation.gate"):
        guarded(case, Contexts(context())).submit(
            case.binding, case.command, now=case.now
        )
    record = json.loads(caplog.records[-1].getMessage())
    assert record["status"] == "APPROVAL_REQUIRED" and record["catalog_action"] == (
        "PlaceLotOnHold"
    )
    assert "hold_reason" not in json.dumps(record)  # identifiers and codes only
    pending = capabilities().pending_bindings
    assert "trusted policy-context provider" in pending
    assert not any("ActionCatalog" in name for name in pending)
