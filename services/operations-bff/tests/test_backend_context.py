from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import pytest
from cap_contracts.envelope import SimulationTime
from operations_bff.actor import ActorContext
from operations_bff.backend_context import (
    BackendContextError,
    CoreRequestContextV1,
    TrustedBackendContextV1,
    bind_core_order_query_v1,
)

TRACE_ID = "0123456789abcdef0123456789abcdef"
TRACEPARENT = f"00-{TRACE_ID}-0123456789abcdef-01"


@dataclass(frozen=True)
class CoreRequest:
    contract_version: str = "core.order-query.v1"
    order_id: str = "ORDER-1"


def context(
    *,
    world_id: str = "WORLD-1",
    time_context: datetime | SimulationTime | str | None = None,
    derived_from: str = "SESSION",
) -> TrustedBackendContextV1:
    actor = ActorContext(
        actor_id="USER-1",
        roles=("planner",),
        environment_id="ENV-1",
        world_id=world_id,
        derived_from=derived_from,
    )
    metadata = CoreRequestContextV1(
        world_id=world_id,
        correlation_id="CORR-1",
        causation_id=None,
        trace_id=TRACE_ID,
        time_context=time_context or datetime(2026, 12, 7, tzinfo=UTC),  # type: ignore[arg-type]
        traceparent=TRACEPARENT,
    )
    return TrustedBackendContextV1(actor=actor, metadata=metadata)


def test_binds_exact_core_operation_and_preserves_context() -> None:
    request = CoreRequest()
    now = datetime(2026, 12, 7, 12, 30, tzinfo=UTC)
    trusted = context(time_context=now)

    bound = bind_core_order_query_v1(
        request, request_world_id="WORLD-1", trusted_context=trusted
    )

    assert bound.operation_id == "core.order-query"
    assert bound.operation_version == 1
    assert bound.request is request
    assert bound.context is trusted
    assert bound.context.actor.actor_id == "USER-1"
    assert bound.context.metadata.world_id == "WORLD-1"
    assert bound.context.metadata.time_context is now
    assert bound.context.metadata.causation_id is None


def test_preserves_causation_and_trace_values_without_normalization() -> None:
    metadata = CoreRequestContextV1(
        world_id=" WORLD-1 ",
        correlation_id="CORR:1",
        causation_id="CAUSE:1",
        trace_id="TRACE:opaque",
        time_context=datetime(2026, 12, 7, tzinfo=UTC),
    )

    assert metadata.world_id == " WORLD-1 "
    assert metadata.correlation_id == "CORR:1"
    assert metadata.causation_id == "CAUSE:1"
    assert metadata.trace_id == "TRACE:opaque"


def test_preserves_typed_simulation_time_without_utc_conversion() -> None:
    simulation_time = SimulationTime(seconds=12.5, simulation_run_id="RUN-1")
    trusted = context(time_context=simulation_time)

    bound = bind_core_order_query_v1(
        CoreRequest(), request_world_id="WORLD-1", trusted_context=trusted
    )

    assert bound.context.metadata.time_context is simulation_time


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"operation_id": "core.command"}, "OPERATION_VERSION_MISMATCH"),
        ({"operation_version": True}, "OPERATION_VERSION_MISMATCH"),
    ],
)
def test_rejects_wrong_operation_or_version(
    overrides: dict[str, object], code: str
) -> None:
    with pytest.raises(BackendContextError) as raised:
        bind_core_order_query_v1(
            CoreRequest(),
            request_world_id="WORLD-1",
            trusted_context=context(),
            **overrides,  # type: ignore[arg-type]
        )
    assert raised.value.code == code


def test_rejects_wrong_contract_version() -> None:
    with pytest.raises(BackendContextError, match="OPERATION_VERSION_MISMATCH"):
        bind_core_order_query_v1(
            CoreRequest(contract_version="core.order-query.v2"),
            request_world_id="WORLD-1",
            trusted_context=context(),
        )


def test_rejects_request_without_core_contract_identity() -> None:
    with pytest.raises(BackendContextError, match="QUERY_REQUEST_REQUIRED"):
        bind_core_order_query_v1(
            object(),  # type: ignore[arg-type]
            request_world_id="WORLD-1",
            trusted_context=context(),
        )


def test_rejects_missing_or_mismatched_request_world() -> None:
    trusted = context()
    for request_world_id, expected in (
        (None, "WORLD_ID_REQUIRED"),
        ("WORLD-2", "WORLD_SCOPE_MISMATCH"),
    ):
        with pytest.raises(BackendContextError) as raised:
            bind_core_order_query_v1(
                CoreRequest(),
                request_world_id=request_world_id,
                trusted_context=trusted,
            )
        assert raised.value.code == expected


def test_rejects_actor_that_does_not_match_trusted_world() -> None:
    actor = ActorContext("USER-1", (), "ENV-1", "WORLD-2")
    with pytest.raises(BackendContextError, match="ACTOR_WORLD_SCOPE_MISMATCH"):
        TrustedBackendContextV1(
            actor=actor,
            metadata=CoreRequestContextV1(
                world_id="WORLD-1",
                correlation_id="CORR-1",
                causation_id=None,
                trace_id="TRACE-1",
                time_context=datetime(2026, 12, 7, tzinfo=UTC),
            ),
        )


def test_rejects_actor_not_derived_from_authenticated_session() -> None:
    actor = ActorContext("USER-1", (), "ENV-1", "WORLD-1", derived_from="REQUEST")
    with pytest.raises(BackendContextError, match="SESSION_ACTOR_REQUIRED"):
        TrustedBackendContextV1(actor=actor, metadata=context().metadata)


def test_rejects_naive_or_non_utc_time_without_echoing_value() -> None:
    for value in (
        datetime(2026, 12, 7),
        datetime(2026, 12, 7, tzinfo=timezone(timedelta(hours=3))),
    ):
        with pytest.raises(BackendContextError, match="UTC_TIME_REQUIRED"):
            CoreRequestContextV1("WORLD-1", "CORR-1", None, "TRACE-1", value)


def test_rejects_untyped_or_missing_context_metadata() -> None:
    with pytest.raises(BackendContextError, match="EXPLICIT_TIME_CONTEXT_REQUIRED"):
        CoreRequestContextV1("WORLD-1", "CORR-1", None, "TRACE-1", "12:30")  # type: ignore[arg-type]
    with pytest.raises(BackendContextError, match="CORRELATION_ID_REQUIRED"):
        CoreRequestContextV1(
            "WORLD-1", " ", None, "TRACE-1", datetime(2026, 12, 7, tzinfo=UTC)
        )
