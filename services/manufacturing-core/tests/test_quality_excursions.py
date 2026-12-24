"""Contract and authorization checks for the CHG-157 Core producer boundary."""

import pytest
from pydantic import ValidationError

from manufacturing_core.authz import Decision, evaluate_core_command
from manufacturing_core.quality_excursions import (
    QualityExcursionComponentRefV1,
    QualityExcursionProducerEventV1,
    QualityExcursionRejected,
    QualityExcursionRejection,
    TrustedQualityExcursionProducer,
    bind_quality_excursion_producer_command_v1,
)


def event(**updates: object) -> QualityExcursionProducerEventV1:
    value: dict[str, object] = {
        "contract_version": "core.quality-excursion.v1",
        "incident_id": "INC-1",
        "source_event_id": "QUALITY-EVENT-1",
        "source_revision": "quality-r1",
        "idempotency_key": "idempotency-1",
        "world_id": "world-1",
        "simulation_run_id": "run-1",
        "branch_id": "branch-1",
        "base_revision": "core-context-r1",
        "affected_components": (
            {"component_id": "COMP-1", "expected_revision": "component-r1"},
        ),
    }
    value.update(updates)
    return QualityExcursionProducerEventV1.model_validate(value)


def test_event_is_strict_and_requires_exact_context() -> None:
    value = event()
    assert value.world_id == "world-1"
    assert value.base_revision == "core-context-r1"
    with pytest.raises(ValidationError):
        event(world_kind="COUNTERFACTUAL")
    with pytest.raises(ValidationError):
        event(branch_id=" ")


def test_duplicate_component_association_is_rejected() -> None:
    with pytest.raises(ValidationError, match="component identities must be unique"):
        event(
            affected_components=(
                {"component_id": "COMP-1", "expected_revision": "r1"},
                {"component_id": "COMP-1", "expected_revision": "r1"},
            )
        )


def test_exact_quality_command_permission_is_required() -> None:
    assert (
        evaluate_core_command(
            {"core.quality-excursion.record"}, "RecordQualityExcursion"
        )
        is Decision.ALLOW
    )
    for permissions in (
        set(),
        {"core.*"},
        {"core.quality-excursion.record.extra"},
    ):
        assert (
            evaluate_core_command(permissions, "RecordQualityExcursion")
            is Decision.DENY
        )


def test_trusted_principal_is_not_part_of_wire_event() -> None:
    event_value = event()
    principal = TrustedQualityExcursionProducer(
        producer_id="quality-decision-service",
        permissions=frozenset({"core.quality-excursion.record"}),
    )
    assert principal.producer_id not in event_value.model_dump()
    assert QualityExcursionComponentRefV1(
        component_id="COMP-1", expected_revision="component-r1"
    )


def test_command_binder_checks_exact_version_and_authenticated_permission() -> None:
    producer = TrustedQualityExcursionProducer(
        producer_id="quality-decision-service",
        permissions=frozenset({"core.quality-excursion.record"}),
    )
    bound = bind_quality_excursion_producer_command_v1(
        operation_id="core.quality-excursion",
        operation_version=1,
        event=event(),
        producer=producer,
    )
    assert bound.event == event()
    with pytest.raises(QualityExcursionRejected) as mismatch:
        bind_quality_excursion_producer_command_v1(
            operation_id="core.quality-excursion",
            operation_version=2,
            event=event(),
            producer=producer,
        )
    assert mismatch.value.code is QualityExcursionRejection.OPERATION_VERSION_MISMATCH
