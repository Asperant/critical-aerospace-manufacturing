"""Trusted binding for the internal Core facility-state snapshot query.

Authentication middleware must construct ``TrustedFacilityQueryContextV1``
from verified service credentials and, when delegated, a validated session
actor. The binder never reads caller-supplied identity, actor or permission
headers and does not itself authenticate HTTP requests.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

CONTRACT_VERSION: Final = "core.facility-state-snapshot.v1"
OPERATION_ID: Final = "getCoreFacilityStateSnapshotV1"
OPERATION_VERSION: Final = 1
HTTP_METHOD: Final = "GET"
ROUTE_PATH: Final = "/internal/v1/facility-state-snapshots/{world_id}"
READ_SCOPE: Final = "core:facility-state:read"


class FacilityStateQueryError(ValueError):
    """Stable, non-echoing rejection code at the trusted HTTP binding."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class FacilityStateQueryRequestV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.facility-state-snapshot.v1"]
    world_id: str
    simulation_run_id: str | None
    branch_id: str | None
    as_of_mode: Literal["CURRENT", "AS_OF"]
    as_of: datetime | None

    @model_validator(mode="after")
    def explicit_as_of_semantics(self) -> Self:
        if not self.world_id.strip():
            raise ValueError("world_id must be nonblank")
        if self.simulation_run_id is not None and not self.simulation_run_id.strip():
            raise ValueError("simulation_run_id must be nonblank when present")
        if self.branch_id is not None and not self.branch_id.strip():
            raise ValueError("branch_id must be nonblank when present")
        if self.as_of_mode == "CURRENT" and self.as_of is not None:
            raise ValueError("CURRENT mode cannot carry an as_of instant")
        if self.as_of_mode == "AS_OF" and self.as_of is None:
            raise ValueError("AS_OF mode requires an as_of instant")
        if self.as_of is not None and (
            self.as_of.utcoffset() is None
            or self.as_of.utcoffset() != UTC.utcoffset(None)
        ):
            raise ValueError("as_of must be an aware UTC instant")
        return self


@dataclass(frozen=True)
class DelegatedFacilityActorV1:
    actor_id: str
    world_id: str
    derived_from: Literal["SESSION"]


@dataclass(frozen=True)
class TrustedFacilityQueryContextV1:
    """Values produced by server-side authentication and trace middleware."""

    service_identity: str
    authorized_scopes: frozenset[str]
    delegated_actor: DelegatedFacilityActorV1 | None
    world_id: str
    simulation_run_id: str | None
    branch_id: str | None
    as_of_mode: Literal["CURRENT", "AS_OF"]
    as_of: datetime | None
    correlation_id: str
    causation_id: str | None
    trace_id: str


@dataclass(frozen=True)
class BoundFacilityStateQueryV1:
    operation_id: str
    operation_version: int
    request: FacilityStateQueryRequestV1
    context: TrustedFacilityQueryContextV1


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def bind_core_facility_state_query_v1(
    request: FacilityStateQueryRequestV1,
    *,
    operation_id: str = OPERATION_ID,
    operation_version: int = OPERATION_VERSION,
    path_world_id: str | None,
    trusted_context: TrustedFacilityQueryContextV1,
) -> BoundFacilityStateQueryV1:
    """Bind exact operation, scope and trusted context before any source read."""
    if not isinstance(request, FacilityStateQueryRequestV1):
        raise FacilityStateQueryError("QUERY_REQUEST_REQUIRED")
    if not isinstance(trusted_context, TrustedFacilityQueryContextV1):
        raise FacilityStateQueryError("TRUSTED_CONTEXT_REQUIRED")
    if (
        operation_id != OPERATION_ID
        or type(operation_version) is not int
        or operation_version != OPERATION_VERSION
        or request.contract_version != CONTRACT_VERSION
    ):
        raise FacilityStateQueryError("OPERATION_VERSION_MISMATCH")
    if not _text(trusted_context.service_identity):
        raise FacilityStateQueryError("AUTHENTICATED_SERVICE_REQUIRED")
    if READ_SCOPE not in trusted_context.authorized_scopes:
        raise FacilityStateQueryError("READ_SCOPE_REQUIRED")
    if not _text(path_world_id) or path_world_id != request.world_id:
        raise FacilityStateQueryError("REQUEST_WORLD_SCOPE_MISMATCH")
    if (
        request.world_id != trusted_context.world_id
        or request.simulation_run_id != trusted_context.simulation_run_id
        or request.branch_id != trusted_context.branch_id
        or request.as_of_mode != trusted_context.as_of_mode
        or request.as_of != trusted_context.as_of
    ):
        raise FacilityStateQueryError("TRUSTED_CONTEXT_SCOPE_MISMATCH")
    actor = trusted_context.delegated_actor
    if actor is not None and (
        not _text(actor.actor_id)
        or actor.derived_from != "SESSION"
        or actor.world_id != trusted_context.world_id
    ):
        raise FacilityStateQueryError("DELEGATED_ACTOR_CONTEXT_INVALID")
    if not all(
        _text(value)
        for value in (trusted_context.correlation_id, trusted_context.trace_id)
    ):
        raise FacilityStateQueryError("TRACE_CONTEXT_REQUIRED")
    if trusted_context.causation_id is not None and not _text(
        trusted_context.causation_id
    ):
        raise FacilityStateQueryError("CAUSATION_CONTEXT_INVALID")
    return BoundFacilityStateQueryV1(
        operation_id=OPERATION_ID,
        operation_version=OPERATION_VERSION,
        request=request,
        context=trusted_context,
    )
