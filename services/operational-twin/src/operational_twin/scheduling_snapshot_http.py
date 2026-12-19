"""Trusted binding for the versioned Twin SchedulingSnapshot read operation.

Authentication middleware must construct ``TrustedTwinQueryContextV1`` from
verified service credentials. Caller supplied headers are never an identity or
scope source. This module binds the transport request to the existing
SchedulingSnapshot v1 and read-only query API; it does not authenticate HTTP.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from .scheduling_snapshot import TwinQueryAPI, TwinReadContext

CONTRACT_VERSION: Final = "core.scheduling-snapshot.v1"
OPERATION_ID: Final = "getTwinSchedulingSnapshotV1"
OPERATION_VERSION: Final = 1
HTTP_METHOD: Final = "GET"
ROUTE_PATH: Final = "/internal/v1/scheduling-snapshots/{world_id}"


class TwinQueryBindingError(ValueError):
    """Stable, non-echoing rejection code at the trusted HTTP binding."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class TwinSchedulingSnapshotQueryRequestV1:
    contract_version: Literal["core.scheduling-snapshot.v1"]
    world_id: str


@dataclass(frozen=True)
class TrustedTwinQueryContextV1:
    """Values produced by verified service-identity and trace middleware."""

    service_identity: str
    authorized_scopes: frozenset[str]
    world_id: str
    correlation_id: str
    trace_id: str


@dataclass(frozen=True)
class BoundTwinSchedulingSnapshotQueryV1:
    operation_id: str
    operation_version: int
    request: TwinSchedulingSnapshotQueryRequestV1
    context: TrustedTwinQueryContextV1


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def bind_twin_scheduling_snapshot_query_v1(
    request: TwinSchedulingSnapshotQueryRequestV1,
    *,
    operation_id: str = OPERATION_ID,
    operation_version: int = OPERATION_VERSION,
    path_world_id: str | None,
    trusted_context: TrustedTwinQueryContextV1,
) -> BoundTwinSchedulingSnapshotQueryV1:
    """Bind exact operation, world and server-authenticated caller before read."""
    if not isinstance(request, TwinSchedulingSnapshotQueryRequestV1):
        raise TwinQueryBindingError("QUERY_REQUEST_REQUIRED")
    if not isinstance(trusted_context, TrustedTwinQueryContextV1):
        raise TwinQueryBindingError("TRUSTED_CONTEXT_REQUIRED")
    if (
        operation_id != OPERATION_ID
        or type(operation_version) is not int
        or operation_version != OPERATION_VERSION
        or request.contract_version != CONTRACT_VERSION
    ):
        raise TwinQueryBindingError("OPERATION_VERSION_MISMATCH")
    if not _text(trusted_context.service_identity):
        raise TwinQueryBindingError("AUTHENTICATED_SERVICE_REQUIRED")
    if not _text(path_world_id) or path_world_id != request.world_id:
        raise TwinQueryBindingError("REQUEST_WORLD_SCOPE_MISMATCH")
    if request.world_id != trusted_context.world_id:
        raise TwinQueryBindingError("TRUSTED_CONTEXT_SCOPE_MISMATCH")
    if not all(
        _text(value)
        for value in (
            trusted_context.correlation_id,
            trusted_context.trace_id,
        )
    ):
        raise TwinQueryBindingError("TRACE_CONTEXT_REQUIRED")
    return BoundTwinSchedulingSnapshotQueryV1(
        operation_id=OPERATION_ID,
        operation_version=OPERATION_VERSION,
        request=request,
        context=trusted_context,
    )


def execute_twin_scheduling_snapshot_query_v1(
    api: TwinQueryAPI,
    bound: BoundTwinSchedulingSnapshotQueryV1,
) -> dict[str, object]:
    """Execute only the already bound read against Twin's existing query API."""
    if not isinstance(bound, BoundTwinSchedulingSnapshotQueryV1):
        raise TwinQueryBindingError("BOUND_QUERY_REQUIRED")
    return api.get_scheduling_snapshot_v1(
        TwinReadContext(
            consumer_id=bound.context.service_identity,
            scopes=bound.context.authorized_scopes,
        ),
        world_id=bound.request.world_id,
    )
