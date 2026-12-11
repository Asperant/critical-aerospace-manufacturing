"""Internal append-only rework history values (WP-CORE-004, FR-CORE-009).

These values record execution facts supplied by Core; they do not execute a
directive, authorize a protected command, dispatch work, or change route state.
Approval/policy states and counts are provenance, not an authorization decision.
No numeric policy limits or public command contract are defined here.
"""

import hashlib
import json
from typing import Annotated, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from manufacturing_core.domain import Entity, Identity, ManufacturingRoute, Revision


class ProcessExecutionRecord(Entity):
    """A separate historical visit, including a repeat of the same route step."""

    component_id: Identity
    lot_id: Identity
    route_visit_id: Identity
    equipment_id: Identity
    started_at: AwareDatetime
    ended_at: AwareDatetime

    @model_validator(mode="after")
    def valid_interval(self) -> Self:
        if self.ended_at < self.started_at:
            raise ValueError("execution end precedes start")
        return self


class ExecutionSegment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    route: ManufacturingRoute
    executions: Annotated[tuple[ProcessExecutionRecord, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def valid_visits(self) -> Self:
        visits = {visit.id for visit in self.route.visits}
        if any(record.route_visit_id not in visits for record in self.executions):
            raise ValueError("execution references an unknown route visit")
        if len({record.id for record in self.executions}) != len(self.executions):
            raise ValueError("duplicate execution identity")
        return self


class ReworkDirective(Entity):
    """Component-scoped directive snapshot, not a protected-action payload.

    The origin execution identifies the prior step and its exact route snapshot.
    The return visit belongs to the original route. Revisions remain opaque.
    """

    component_id: Identity
    reason: Identity
    originating_inspection_id: Identity
    origin_execution_id: Identity
    return_visit_id: Identity
    rework_route_id: Identity
    rework_route_revision: Revision
    related_defect_id: Identity | None = None
    related_incident_id: Identity | None = None
    current_rework_count: Annotated[int, Field(strict=True, ge=0)]
    approval_state: Identity
    policy_state: Identity


class ReworkExecutionSegment(ExecutionSegment):
    directive: ReworkDirective

    @model_validator(mode="after")
    def matches_directive(self) -> Self:
        if (self.route.id, self.route.revision) != (
            self.directive.rework_route_id,
            self.directive.rework_route_revision,
        ):
            raise ValueError("rework route does not match directive revision")
        if any(
            record.component_id != self.directive.component_id
            for record in self.executions
        ):
            raise ValueError("rework execution targets a different component")
        return self


class ReworkCommandRecord(BaseModel):
    """Append-only Core acceptance genealogy; never a physical execution fact."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    command_id: UUID
    idempotency_key: Identity
    approval_request_id: Identity
    approval_binding: dict[str, object]
    approval_record_ids: Annotated[tuple[Identity, ...], Field(min_length=1)]
    approver_ids: Annotated[tuple[Identity, ...], Field(min_length=1)]
    authenticated_consumer_id: Identity
    binding_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    consumption_id: Identity
    directive_id: Identity
    directive_revision: Revision
    proposal_id: Identity
    proposal_revision: Revision
    component_id: Identity
    lot_id: Identity
    target_revision: Revision
    world_id: Identity
    policy_version: Identity
    expires_at: AwareDatetime
    route_id: Identity
    route_revision: Revision
    route_visit_id: Identity
    operation_id: Identity
    requested_by: Identity
    consumed_at: AwareDatetime
    accepted_at: AwareDatetime

    @model_validator(mode="after")
    def valid_approval_provenance(self) -> Self:
        canonical_binding = json.dumps(
            self.approval_binding,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        if hashlib.sha256(canonical_binding).hexdigest() != self.binding_sha256:
            raise ValueError("approval binding does not match its recorded digest")
        scope = self.approval_binding.get("target_scope")
        authority = self.approval_binding.get("authority")
        if not isinstance(scope, dict) or not isinstance(authority, dict):
            raise ValueError("approval binding is missing target or authority scope")
        if (
            self.approval_binding.get("directive_id") != self.directive_id
            or self.approval_binding.get("directive_revision")
            != self.directive_revision
            or self.approval_binding.get("action_proposal_id") != self.proposal_id
            or self.approval_binding.get("proposal_revision") != self.proposal_revision
            or self.approval_binding.get("expected_revision") != self.target_revision
            or self.approval_binding.get("world_id") != self.world_id
            or self.approval_binding.get("policy_version") != self.policy_version
            or self.approval_binding.get("route_visit_id") != self.route_visit_id
            or self.approval_binding.get("operation_id") != self.operation_id
            or self.approval_binding.get("requested_by") != self.requested_by
            or scope.get("component_id") != self.component_id
            or scope.get("lot_id") != self.lot_id
            or authority.get("policy_version") != self.policy_version
        ):
            raise ValueError(
                "command genealogy differs from its exact approval binding"
            )
        if len(set(self.approval_record_ids)) != len(self.approval_record_ids):
            raise ValueError("approval record IDs must be unique")
        if len(set(self.approver_ids)) != len(self.approver_ids):
            raise ValueError("approver IDs must be distinct")
        if self.requested_by in self.approver_ids:
            raise ValueError("self-approval is prohibited")
        if self.consumed_at >= self.expires_at:
            raise ValueError("approval receipt was consumed after expiry")
        if self.accepted_at < self.consumed_at:
            raise ValueError("Core acceptance precedes HITL consumption")
        return self


class ComponentExecutionHistory(BaseModel):
    """Immutable history in append order; timestamps retain occurrence time.

    No lifecycle, current route pointer or active lot membership is inferred.
    Lot references capture membership at execution time; identity never changes.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    component_id: Identity
    original: ExecutionSegment
    rework: tuple[ReworkExecutionSegment, ...] = ()
    rework_commands: tuple[ReworkCommandRecord, ...] = ()

    @model_validator(mode="after")
    def consistent_history(self) -> Self:
        executions: set[str] = set()
        directives: set[str] = set()
        return_visits = {visit.id for visit in self.original.route.visits}
        for segment in (self.original, *self.rework):
            if isinstance(segment, ReworkExecutionSegment):
                directive = segment.directive
                if directive.id in directives:
                    raise ValueError("duplicate rework directive identity")
                if directive.origin_execution_id not in executions:
                    raise ValueError("rework origin must reference prior execution")
                if directive.return_visit_id not in return_visits:
                    raise ValueError("rework return visit is not on original route")
                directives.add(directive.id)
            for record in segment.executions:
                if record.component_id != self.component_id:
                    raise ValueError("history targets a different component")
                if record.id in executions:
                    raise ValueError("duplicate execution identity across history")
                executions.add(record.id)
        command_directives: set[str] = set()
        for command in self.rework_commands:
            if command.component_id != self.component_id:
                raise ValueError("rework command targets a different component")
            if command.directive_id in command_directives:
                raise ValueError("duplicate rework directive command identity")
            executed_directive = next(
                (
                    segment.directive
                    for segment in self.rework
                    if segment.directive.id == command.directive_id
                ),
                None,
            )
            if executed_directive is not None and (
                executed_directive.revision != command.directive_revision
                or executed_directive.component_id != command.component_id
                or executed_directive.rework_route_id != command.route_id
                or executed_directive.rework_route_revision != command.route_revision
            ):
                raise ValueError("command genealogy differs from executed directive")
            command_directives.add(command.directive_id)
        return self

    def append_rework(
        self, segment: ReworkExecutionSegment
    ) -> "ComponentExecutionHistory":
        """Return validated extended history; preserve every existing snapshot.

        This is a pure value operation, not ExecuteApprovedReworkDirective.
        Persistence, concurrency, replay policy and lifecycle binding are later
        work; the caller must not treat this return value as execution authority.
        """
        return ComponentExecutionHistory(
            component_id=self.component_id,
            original=self.original,
            rework=(*self.rework, segment),
            rework_commands=self.rework_commands,
        )

    def append_rework_command(
        self, command: ReworkCommandRecord
    ) -> "ComponentExecutionHistory":
        """Append approval/route acceptance without inventing process execution."""
        return ComponentExecutionHistory(
            component_id=self.component_id,
            original=self.original,
            rework=self.rework,
            rework_commands=(*self.rework_commands, command),
        )
