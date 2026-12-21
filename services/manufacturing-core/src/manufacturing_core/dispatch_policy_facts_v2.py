"""Core-owned facts for trusted DispatchLot policy composition (CHG-109)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from manufacturing_core.domain import Identity, Revision

CONTRACT_VERSION = "core.dispatch-policy-facts.v2"
READ_SCOPE = "core:dispatch-policy-facts:read"
READER_CLIENT_ID = "cap-automation-policy-reader"
ROUTE_PATH = "/internal/v2/worlds/{world_id}/dispatch-policy-facts"
OPERATION_ID = "coreDispatchPolicyFactsV2"

Digest = Annotated[
    str, StringConstraints(strict=True, pattern=r"^sha256:[0-9a-f]{64}$")
]


class DispatchPolicyQueryBindingV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: Identity
    environment_id: Identity
    proposal_id: Identity
    proposal_revision: Revision
    plan_id: Identity
    plan_digest: Digest
    lot_id: Identity


class DispatchPolicyFactsRequestV2(DispatchPolicyQueryBindingV2):
    """Exact selectors sent by the authenticated GET consumer."""


class CoreDispatchFactsV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: Identity
    environment_id: Identity
    world_kind: Literal["PRIMARY"]
    run_id: Identity
    branch_id: Identity
    lot_id: Identity
    lot_revision: Revision
    lifecycle_state: Literal[
        "CREATED", "RELEASED", "IN_PRODUCTION", "COMPLETED", "SCRAPPED", "CANCELLED"
    ]
    execution_state: Literal[
        "READY", "QUEUED", "RESERVED", "DISPATCHED", "PROCESSING", "STEP_COMPLETED"
    ]
    route_id: Identity
    route_revision: Revision
    held: bool
    captured_at: datetime
    active_schedule_status: Literal["ACTIVE", "INVALIDATED", "SUPERSEDED"]
    active_schedule_id: Identity
    active_schedule_proposal_id: Identity
    active_schedule_revision: Revision
    active_schedule_source_revision: Revision
    active_schedule_policy_revision: Revision

    @model_validator(mode="after")
    def captured_at_is_utc(self) -> Self:
        if self.captured_at.utcoffset() != UTC.utcoffset(self.captured_at):
            raise ValueError("captured_at must be UTC")
        if self.world_id == "" or self.branch_id == "":
            raise ValueError("world and branch bindings are required")
        return self


class DispatchPolicyFactsResponseV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["core.dispatch-policy-facts.v2"]
    query_binding: DispatchPolicyQueryBindingV2
    facts: CoreDispatchFactsV2


class DispatchPolicyFactsUnavailable(RuntimeError):
    """Core could not return a complete canonical fact cut."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class ReadResult(Protocol):
    def fetchone(self) -> Any: ...


class ReadConnection(Protocol):
    def execute(
        self, query: str, params: tuple[str, ...] | None = None
    ) -> ReadResult: ...


def query_core_dispatch_policy_facts_v2(
    connection: ReadConnection,
    request: DispatchPolicyFactsRequestV2,
    *,
    deployment_environment_id: str,
    now: datetime | None = None,
) -> DispatchPolicyFactsResponseV2:
    """Read one repeatable Core lot/schedule cut; never return operation facts.

    Run and branch come only from Core's persisted activation. `PRIMARY` is safe
    to report because the only writer accepts an activation after independently
    checking the trusted source's PRIMARY world kind. Scheduler/Simulator remain
    owners of operation identity and revision.
    """
    if request.environment_id != deployment_environment_id:
        raise DispatchPolicyFactsUnavailable("ENVIRONMENT_BINDING_MISMATCH")
    if (
        not isinstance(now or datetime.now(UTC), datetime)
        or (now or datetime.now(UTC)).tzinfo is None
        or (now or datetime.now(UTC)).utcoffset() != UTC.utcoffset(None)
    ):
        raise DispatchPolicyFactsUnavailable("UTC_CLOCK_REQUIRED")
    captured = (now or datetime.now(UTC)).astimezone(UTC)
    try:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        lot = connection.execute(
            "SELECT l.revision AS lot_revision, s.revision AS state_revision, "
            "s.lifecycle_state, s.execution_state, o.route_id, r.revision AS route_revision, "
            "EXISTS (SELECT 1 FROM core.material_hold h WHERE h.lot_id=l.id "
            "AND h.status='ACTIVE') AS held "
            "FROM core.lot l JOIN core.lot_state s ON s.id=l.id "
            "JOIN core.production_order o ON o.id=l.order_id "
            "JOIN core.manufacturing_route r ON r.id=o.route_id WHERE l.id=%s",
            (request.lot_id,),
        ).fetchone()
        active = connection.execute(
            "SELECT world_id, schedule_id, proposal_id, schedule_revision, run_id, "
            "branch_id, source_revision, policy_revision, status "
            "FROM core.active_schedule_current WHERE world_id=%s",
            (request.world_id,),
        ).fetchone()
    except Exception as exc:
        raise DispatchPolicyFactsUnavailable("CORE_READ_FAILED") from exc
    if lot is None:
        raise DispatchPolicyFactsUnavailable("LOT_FACTS_UNAVAILABLE")
    if active is None:
        raise DispatchPolicyFactsUnavailable("ACTIVE_SCHEDULE_FACTS_UNAVAILABLE")
    if lot["lot_revision"] != lot["state_revision"]:
        raise DispatchPolicyFactsUnavailable("LOT_REVISION_CONTRADICTION")
    try:
        facts = CoreDispatchFactsV2(
            world_id=active["world_id"],
            environment_id=deployment_environment_id,
            world_kind="PRIMARY",
            run_id=active["run_id"],
            branch_id=active["branch_id"],
            lot_id=request.lot_id,
            lot_revision=lot["state_revision"],
            lifecycle_state=lot["lifecycle_state"],
            execution_state=lot["execution_state"],
            route_id=lot["route_id"],
            route_revision=lot["route_revision"],
            held=lot["held"],
            captured_at=captured,
            active_schedule_status=active["status"],
            active_schedule_id=active["schedule_id"],
            active_schedule_proposal_id=active["proposal_id"],
            active_schedule_revision=active["schedule_revision"],
            active_schedule_source_revision=active["source_revision"],
            active_schedule_policy_revision=active["policy_revision"],
        )
        if facts.world_id != request.world_id:
            raise DispatchPolicyFactsUnavailable("WORLD_BINDING_MISMATCH")
        if facts.active_schedule_proposal_id != request.proposal_id:
            raise DispatchPolicyFactsUnavailable("ACTIVE_PROPOSAL_MISMATCH")
    except DispatchPolicyFactsUnavailable:
        raise
    except Exception as exc:
        raise DispatchPolicyFactsUnavailable("CORE_FACTS_INCOMPLETE") from exc
    return DispatchPolicyFactsResponseV2(
        contract_version=CONTRACT_VERSION,
        query_binding=DispatchPolicyQueryBindingV2(
            world_id=request.world_id,
            environment_id=request.environment_id,
            proposal_id=request.proposal_id,
            proposal_revision=request.proposal_revision,
            plan_id=request.plan_id,
            plan_digest=request.plan_digest,
            lot_id=request.lot_id,
        ),
        facts=facts,
    )
