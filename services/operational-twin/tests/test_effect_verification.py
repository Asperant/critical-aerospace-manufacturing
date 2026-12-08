from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from operational_twin import (
    EFFECT_VERIFICATION_READ,
    ConvergenceAssertionError,
    EffectStatus,
    EffectVerificationAPI,
    EffectVerificationError,
    ProjectionEvent,
    ProjectionState,
    Projector,
    ReadScopeDenied,
    TwinEffectProjection,
    TwinReadContext,
    assert_run_converged,
)


def held_event(
    *, event_id: str = "CORE-EVENT-1", version: int = 1, schema_version: int = 2
) -> dict[str, Any]:
    reason = "NDT anomaly" if schema_version == 2 else "quality"
    return {
        "event_id": event_id,
        "event_type": "production.lot-held",
        "producer": "manufacturing-core",
        "causation_id": f"CMD-HOLD-{version}",
        "world_id": "PRIMARY",
        "schema_version": schema_version,
        "payload": {
            "event_type": "production.lot-held",
            "schema_version": schema_version,
            "aggregate_type": "Lot",
            "aggregate_id": "LOT-1",
            "aggregate_version": version,
            "lot_id": "LOT-1",
            "lot_revision": f"REV-{version}",
            "material_hold_id": f"H-{version}",
            "reason": reason,
        },
    }


def dispatch_event() -> dict[str, Any]:
    return {
        "event_id": "CORE-DISPATCH-1",
        "event_type": "production.lot-dispatch-authorized",
        "producer": "manufacturing-core",
        "causation_id": "CMD-DISPATCH-1",
        "world_id": "PRIMARY",
        "schema_version": 1,
        "payload": {
            "event_type": "production.lot-dispatch-authorized",
            "schema_version": 1,
            "aggregate_type": "Lot",
            "aggregate_id": "LOT-1",
            "aggregate_version": 1,
            "lot_id": "LOT-1",
            "lot_revision": "REV-DISPATCH-1",
            "dispatch_id": "CMD-DISPATCH-1",
        },
    }


def projected(
    effect: Mapping[str, Any], *, freshness: str = "FRESH"
) -> TwinEffectProjection:
    payload = effect["payload"]
    projector = Projector(ProjectionState("PRIMARY", "PRIMARY"))
    target_version = payload["aggregate_version"]
    for prior_version in range(1, target_version):
        prior_payload = dict(payload)
        prior_payload["aggregate_version"] = prior_version
        prior_payload["lot_revision"] = f"REV-{prior_version}"
        if "material_hold_id" in prior_payload:
            prior_payload["material_hold_id"] = f"H-{prior_version}"
        projector.apply(
            ProjectionEvent(
                event_id=f"PRIOR-EVENT-{prior_version}",
                event_type=effect["event_type"],
                world_id=effect["world_id"],
                aggregate_type=payload["aggregate_type"],
                aggregate_id=payload["aggregate_id"],
                aggregate_version=prior_version,
                payload=prior_payload,
            )
        )
    projector.apply(
        ProjectionEvent(
            event_id=effect["event_id"],
            event_type=effect["event_type"],
            world_id=effect["world_id"],
            aggregate_type=payload["aggregate_type"],
            aggregate_id=payload["aggregate_id"],
            aggregate_version=payload["aggregate_version"],
            payload=payload,
        )
    )
    entity = projector.query(payload["aggregate_type"], payload["aggregate_id"])
    assert entity is not None
    return TwinEffectProjection(
        world_id="PRIMARY",
        branch_id="PRIMARY",
        freshness=freshness,
        entity=entity,
        applied_event=effect["event_id"] in projector.state.applied_events,
    )


def api_for(
    projection: TwinEffectProjection | None,
    *,
    provider: Any = None,
) -> EffectVerificationAPI:
    return EffectVerificationAPI(
        provider or (lambda *_args: projection),
        {"automation-service": frozenset({EFFECT_VERIFICATION_READ})},
    )


def context(*, scopes: frozenset[str] | None = None) -> TwinReadContext:
    return TwinReadContext(
        "automation-service",
        scopes if scopes is not None else frozenset({EFFECT_VERIFICATION_READ}),
    )


def test_lot_held_v1_and_v2_are_verified_against_exact_projection() -> None:
    for effect in (held_event(schema_version=1), held_event(schema_version=2)):
        result = api_for(projected(effect)).verify_effect(
            context(), effect, branch_id="PRIMARY"
        )
        assert result.status is EffectStatus.VERIFIED
        assert result.reason_code == "TWIN_EFFECT_MATCHED"
        assert result.command_id == effect["causation_id"]


def test_dispatch_authorization_predicate_checks_dispatch_identity() -> None:
    effect = dispatch_event()
    result = api_for(projected(effect)).verify_effect(
        context(), effect, branch_id="PRIMARY"
    )
    assert result.status is EffectStatus.VERIFIED
    assert result.reason_code == "TWIN_EFFECT_MATCHED"
    assert result.command_id == "CMD-DISPATCH-1"


def test_dispatch_effect_requires_exact_command_causation_binding() -> None:
    effect = dispatch_event()
    effect["causation_id"] = "ANOTHER-COMMAND"
    with pytest.raises(EffectVerificationError, match="causation"):
        api_for(None).verify_effect(context(), effect, branch_id="PRIMARY")

    held = held_event()
    del held["causation_id"]
    with pytest.raises(EffectVerificationError, match="required fields"):
        api_for(None).verify_effect(context(), held, branch_id="PRIMARY")


@pytest.mark.parametrize("freshness", ["STALE", "DEGRADED"])
def test_stale_or_degraded_projection_never_verifies(freshness: str) -> None:
    effect = held_event()
    result = api_for(projected(effect, freshness=freshness)).verify_effect(
        context(), effect, branch_id="PRIMARY"
    )
    assert result.status is EffectStatus.UNAVAILABLE
    assert result.reason_code == "TWIN_PROJECTION_NOT_FRESH"


def test_missing_projection_is_pending_and_does_not_claim_success() -> None:
    effect = held_event()
    result = api_for(None).verify_effect(context(), effect, branch_id="PRIMARY")
    assert result.status is EffectStatus.PENDING
    assert result.reason_code == "TWIN_EFFECT_NOT_PROJECTED"


def test_projection_behind_expected_core_revision_is_pending() -> None:
    previous = held_event(event_id="CORE-EVENT-1", version=1, schema_version=1)
    newer = held_event(event_id="CORE-EVENT-2", version=2, schema_version=2)
    result = api_for(projected(previous)).verify_effect(
        context(), newer, branch_id="PRIMARY"
    )
    assert result.status is EffectStatus.PENDING
    assert result.reason_code == "TWIN_REVISION_BEHIND"


def test_applied_event_may_be_verified_after_advance_if_effect_is_retained() -> None:
    effect = held_event(version=1, schema_version=1)
    projector = Projector(ProjectionState("PRIMARY", "PRIMARY"))
    payload = effect["payload"]
    projector.apply(
        ProjectionEvent(
            effect["event_id"],
            effect["event_type"],
            effect["world_id"],
            payload["aggregate_type"],
            payload["aggregate_id"],
            1,
            payload,
        )
    )
    projector.apply(
        ProjectionEvent(
            "CORE-EVENT-2",
            "production.lot-updated",
            "PRIMARY",
            "Lot",
            "LOT-1",
            2,
            {"event_type": "production.lot-updated", "observation": "UPDATED"},
        )
    )
    result = api_for(
        TwinEffectProjection(
            "PRIMARY",
            "PRIMARY",
            projector.state.status,
            projector.query("Lot", "LOT-1"),
            effect["event_id"] in projector.state.applied_events,
        )
    ).verify_effect(context(), effect, branch_id="PRIMARY")
    assert result.status is EffectStatus.VERIFIED
    assert result.reason_code == "TWIN_EFFECT_RETAINED_AFTER_ADVANCE"


def test_advanced_projection_that_no_longer_represents_effect_is_superseded() -> None:
    effect = held_event(version=1, schema_version=1)
    later = held_event(event_id="CORE-EVENT-2", version=2, schema_version=2)
    later_projection = projected(later)
    result = api_for(
        TwinEffectProjection(
            later_projection.world_id,
            later_projection.branch_id,
            later_projection.freshness,
            later_projection.entity,
            applied_event=True,
        )
    ).verify_effect(context(), effect, branch_id="PRIMARY")
    assert result.status is EffectStatus.SUPERSEDED
    assert result.reason_code == "TWIN_EFFECT_FIELD_MISMATCH"


def test_equal_revision_requires_exact_event_and_source_revision() -> None:
    effect = held_event()
    view = projected(effect)
    assert view.entity is not None
    mismatched = dict(view.entity)
    mismatched["source_event_id"] = "ANOTHER-EVENT"
    result = api_for(
        TwinEffectProjection("PRIMARY", "PRIMARY", "FRESH", mismatched, True)
    ).verify_effect(context(), effect, branch_id="PRIMARY")
    assert result.status is EffectStatus.MISMATCH
    assert result.reason_code == "TWIN_SOURCE_EVENT_MISMATCH"


def test_same_revision_semantic_field_mismatch_fails() -> None:
    effect = held_event()
    view = projected(effect)
    assert view.entity is not None
    mismatched = dict(view.entity)
    mismatched["hold_id"] = "H-WRONG"
    result = api_for(
        TwinEffectProjection("PRIMARY", "PRIMARY", "FRESH", mismatched, True)
    ).verify_effect(context(), effect, branch_id="PRIMARY")
    assert result.status is EffectStatus.MISMATCH
    assert result.reason_code == "TWIN_EFFECT_FIELD_MISMATCH"


def test_projection_scope_mismatch_and_missing_event_ledger_fail_closed() -> None:
    effect = held_event()
    view = projected(effect)
    wrong_scope = TwinEffectProjection("OTHER", "PRIMARY", "FRESH", view.entity, True)
    result = api_for(wrong_scope).verify_effect(context(), effect, branch_id="PRIMARY")
    assert result.status is EffectStatus.MISMATCH
    assert result.reason_code == "TWIN_SCOPE_MISMATCH"

    missing_ledger = TwinEffectProjection(
        "PRIMARY", "PRIMARY", "FRESH", view.entity, False
    )
    result = api_for(missing_ledger).verify_effect(
        context(), effect, branch_id="PRIMARY"
    )
    assert result.status is EffectStatus.MISMATCH
    assert result.reason_code == "TWIN_EVENT_NOT_IN_APPLIED_LEDGER"


def test_unsupported_or_malformed_core_effect_never_queries_twin() -> None:
    effect = held_event()
    effect["event_type"] = "production.lot-released"
    effect["payload"]["event_type"] = "production.lot-released"
    calls = 0

    def provider(*_args: Any) -> TwinEffectProjection | None:
        nonlocal calls
        calls += 1
        return None

    result = api_for(None, provider=provider).verify_effect(
        context(), effect, branch_id="PRIMARY"
    )
    assert result.status is EffectStatus.UNSUPPORTED
    assert result.reason_code == "UNSUPPORTED_CORE_EFFECT"
    assert calls == 0

    invalid = held_event()
    invalid["payload"]["aggregate_id"] = "OTHER-LOT"
    with pytest.raises(EffectVerificationError, match="aggregate identity"):
        api_for(None, provider=provider).verify_effect(
            context(), invalid, branch_id="PRIMARY"
        )
    assert calls == 0


def test_provider_failure_is_unavailable_and_scope_is_checked_before_query() -> None:
    effect = held_event()

    def broken_provider(*_args: Any) -> TwinEffectProjection | None:
        raise OSError("private database detail")

    result = api_for(None, provider=broken_provider).verify_effect(
        context(), effect, branch_id="PRIMARY"
    )
    assert result.status is EffectStatus.UNAVAILABLE
    assert result.reason_code == "TWIN_QUERY_UNAVAILABLE"

    calls = 0

    def counted_provider(*_args: Any) -> TwinEffectProjection | None:
        nonlocal calls
        calls += 1
        return None

    with pytest.raises(ReadScopeDenied):
        api_for(None, provider=counted_provider).verify_effect(
            context(scopes=frozenset()), effect, branch_id="PRIMARY"
        )
    assert calls == 0


def test_run_assertion_requires_all_expected_effects_to_be_verified() -> None:
    held = held_event()
    dispatched = dispatch_event()
    result = api_for(projected(held)).verify_run(context(), [held], branch_id="PRIMARY")
    assert result.converged
    assert result.unresolved_count == 0
    assert_run_converged(result)

    pending = api_for(None).verify_run(context(), [dispatched], branch_id="PRIMARY")
    assert not pending.converged
    assert pending.unresolved_count == 1
    with pytest.raises(ConvergenceAssertionError, match="1 effect"):
        assert_run_converged(pending)


def test_run_rejects_empty_or_duplicate_event_evidence() -> None:
    api = api_for(None)
    with pytest.raises(EffectVerificationError, match="at least one"):
        api.verify_run(context(), [], branch_id="PRIMARY")
    held = held_event()
    with pytest.raises(EffectVerificationError, match="duplicate event"):
        api.verify_run(context(), [held, held], branch_id="PRIMARY")


def test_verification_query_has_no_command_or_mutation_surface() -> None:
    query = api_for(None)
    assert not hasattr(query, "mutate")
    assert not hasattr(query, "execute_command")
