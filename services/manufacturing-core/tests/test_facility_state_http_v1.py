from datetime import UTC, datetime

import pytest
from manufacturing_core.facility_state_http_v1 import (
    HTTP_METHOD,
    OPERATION_ID,
    OPERATION_VERSION,
    READ_SCOPE,
    ROUTE_PATH,
    DelegatedFacilityActorV1,
    FacilityStateQueryError,
    FacilityStateQueryRequestV1,
    TrustedFacilityQueryContextV1,
    bind_core_facility_state_query_v1,
)

AS_OF = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def request(**overrides: object) -> FacilityStateQueryRequestV1:
    values: dict[str, object] = {
        "contract_version": "core.facility-state-snapshot.v1",
        "world_id": "W-1",
        "simulation_run_id": "RUN-1",
        "branch_id": "PRIMARY",
        "as_of_mode": "AS_OF",
        "as_of": AS_OF,
    }
    values.update(overrides)
    return FacilityStateQueryRequestV1.model_validate(values)


def context(**overrides: object) -> TrustedFacilityQueryContextV1:
    values: dict[str, object] = {
        "service_identity": "operations-bff",
        "authorized_scopes": frozenset({READ_SCOPE}),
        "delegated_actor": DelegatedFacilityActorV1(
            actor_id="operator-1", world_id="W-1", derived_from="SESSION"
        ),
        "world_id": "W-1",
        "simulation_run_id": "RUN-1",
        "branch_id": "PRIMARY",
        "as_of_mode": "AS_OF",
        "as_of": AS_OF,
        "correlation_id": "corr-1",
        "causation_id": None,
        "trace_id": "trace-1",
    }
    values.update(overrides)
    return TrustedFacilityQueryContextV1(**values)  # type: ignore[arg-type]


def test_internal_query_binds_exact_version_and_trusted_world_context() -> None:
    bound = bind_core_facility_state_query_v1(
        request(), path_world_id="W-1", trusted_context=context()
    )

    assert (HTTP_METHOD, ROUTE_PATH) == (
        "GET",
        "/internal/v1/facility-state-snapshots/{world_id}",
    )
    assert bound.operation_id == OPERATION_ID == "getCoreFacilityStateSnapshotV1"
    assert bound.operation_version == OPERATION_VERSION == 1
    assert bound.context.service_identity == "operations-bff"
    assert bound.context.delegated_actor is not None


@pytest.mark.parametrize(
    ("query", "operation_id", "path_world_id", "trusted"),
    [
        ({}, "otherOperation", "W-1", {}),
        ({}, OPERATION_ID, "W-2", {}),
        ({"world_id": "W-2"}, OPERATION_ID, "W-2", {}),
        ({"simulation_run_id": "RUN-2"}, OPERATION_ID, "W-1", {}),
        ({"branch_id": "COUNTERFACTUAL"}, OPERATION_ID, "W-1", {}),
        ({"as_of": datetime(2026, 12, 10, 12, 1, tzinfo=UTC)}, OPERATION_ID, "W-1", {}),
        ({}, OPERATION_ID, "W-1", {"authorized_scopes": frozenset()}),
        ({}, OPERATION_ID, "W-1", {"service_identity": " "}),
        (
            {},
            OPERATION_ID,
            "W-1",
            {
                "delegated_actor": DelegatedFacilityActorV1(
                    actor_id="operator-1", world_id="W-2", derived_from="SESSION"
                )
            },
        ),
    ],
)
def test_query_binding_rejects_untrusted_or_mismatched_scope(
    query: dict[str, object],
    operation_id: str,
    path_world_id: str,
    trusted: dict[str, object],
) -> None:
    with pytest.raises((FacilityStateQueryError, ValueError)):
        bind_core_facility_state_query_v1(
            request(**query),
            operation_id=operation_id,
            path_world_id=path_world_id,
            trusted_context=context(**trusted),
        )


def test_query_requires_explicit_current_or_historical_as_of_mode() -> None:
    current = request(as_of_mode="CURRENT", as_of=None)
    assert current.as_of is None

    with pytest.raises(ValueError):
        request(as_of_mode="CURRENT", as_of=AS_OF)
    with pytest.raises(ValueError):
        request(as_of_mode="AS_OF", as_of=None)
