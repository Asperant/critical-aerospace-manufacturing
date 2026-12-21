from datetime import UTC, datetime, timedelta, timezone
from typing import cast

import pytest
from cap_contracts.envelope import SimulationTime
from manufacturing_core.http_context import (
    CORE_ORDER_QUERY_CONTRACT,
    CORE_ORDER_QUERY_OPERATION,
    CORE_ORDER_QUERY_VERSION,
    CoreHttpContextError,
    TrustedCoreHttpContext,
    bind_core_order_query_v1,
    execute_core_order_query_v1,
)
from manufacturing_core.query_v1 import OrderQueryRequestV1


def context(*, world_id: str = "world-primary", time_context=None):
    return TrustedCoreHttpContext(
        world_id=world_id,
        correlation_id="corr-1",
        causation_id="cause-1",
        trace_id="trace-1",
        time_context=time_context or datetime(2026, 12, 7, tzinfo=UTC),
    )


def request() -> OrderQueryRequestV1:
    return OrderQueryRequestV1(
        contract_version=CORE_ORDER_QUERY_CONTRACT,
        order_id="order-1",
    )


def bind(
    *,
    operation_id: str = CORE_ORDER_QUERY_OPERATION,
    operation_version: int = CORE_ORDER_QUERY_VERSION,
    request_world_id: str | None = "world-primary",
    trusted_context: TrustedCoreHttpContext | None = None,
):
    return bind_core_order_query_v1(
        operation_id=operation_id,
        operation_version=operation_version,
        request=request(),
        request_world_id=request_world_id,
        trusted_context=trusted_context or context(),
    )


def test_query_operation_is_bound_to_exact_contract_version() -> None:
    result = bind()
    assert result.request.contract_version == "core.order-query.v1"
    assert CORE_ORDER_QUERY_OPERATION == "core.order-query"
    assert CORE_ORDER_QUERY_VERSION == 1


@pytest.mark.parametrize(
    ("operation_id", "operation_version"),
    [("core.order-query.v2", 1), (CORE_ORDER_QUERY_OPERATION, 2)],
)
def test_unknown_operation_or_version_fails_closed(
    operation_id: str, operation_version: int
) -> None:
    with pytest.raises(CoreHttpContextError) as failure:
        bind(operation_id=operation_id, operation_version=operation_version)
    assert failure.value.code == "OPERATION_VERSION_MISMATCH"


@pytest.mark.parametrize("request_world_id", [None, "", "   ", "world-other"])
def test_missing_or_mismatched_world_fails_closed(
    request_world_id: str | None,
) -> None:
    with pytest.raises(CoreHttpContextError) as failure:
        bind(request_world_id=request_world_id)
    assert failure.value.code in {"WORLD_ID_REQUIRED", "WORLD_SCOPE_MISMATCH"}


def test_context_values_are_preserved_without_normalization() -> None:
    simulation = SimulationTime(seconds=12.5, simulation_run_id="run-7")
    trusted = context(world_id="world-Primary", time_context=simulation)
    bound = bind(request_world_id="world-Primary", trusted_context=trusted)
    assert bound.context is trusted
    assert bound.context.correlation_id == "corr-1"
    assert bound.context.causation_id == "cause-1"
    assert bound.context.trace_id == "trace-1"
    assert bound.context.time_context is simulation


@pytest.mark.parametrize(
    "value",
    [datetime(2026, 12, 7), datetime(2026, 12, 7, tzinfo=timezone(timedelta(hours=3)))],
)
def test_utc_time_must_be_explicit_and_zero_offset(value: datetime) -> None:
    with pytest.raises(CoreHttpContextError, match="UTC_TIME_REQUIRED"):
        context(time_context=value)


def test_context_has_no_browser_authority_fields() -> None:
    assert set(TrustedCoreHttpContext.__dataclass_fields__) == {
        "world_id",
        "correlation_id",
        "causation_id",
        "trace_id",
        "time_context",
        "traceparent",
        "source_timestamp",
        "received_at",
    }


def test_missing_trusted_context_is_rejected() -> None:
    with pytest.raises(CoreHttpContextError, match="TRUSTED_CONTEXT_REQUIRED"):
        bind_core_order_query_v1(
            operation_id=CORE_ORDER_QUERY_OPERATION,
            operation_version=CORE_ORDER_QUERY_VERSION,
            request=request(),
            request_world_id="world-primary",
            trusted_context=cast(TrustedCoreHttpContext, None),
        )


def test_missing_typed_request_is_rejected() -> None:
    with pytest.raises(CoreHttpContextError, match="QUERY_REQUEST_REQUIRED"):
        bind_core_order_query_v1(
            operation_id=CORE_ORDER_QUERY_OPERATION,
            operation_version=CORE_ORDER_QUERY_VERSION,
            request=cast(OrderQueryRequestV1, None),
            request_world_id="world-primary",
            trusted_context=context(),
        )


def test_execution_invokes_existing_query_with_trusted_correlation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bound = bind()
    seen: dict[str, object] = {}
    expected = object()

    def query(repository, query_request, *, correlation_id=None):
        seen["repository"] = repository
        seen["request"] = query_request
        seen["correlation_id"] = correlation_id
        return expected

    monkeypatch.setattr("manufacturing_core.http_context.query_order_v1", query)
    repository = object()
    assert execute_core_order_query_v1(repository, bound) is expected  # type: ignore[arg-type]
    assert seen == {
        "repository": repository,
        "request": bound.request,
        "correlation_id": "corr-1",
    }
