"""WP-AUTO-006 (FR-AUTO-011) domain-level workflow history and audit projection.

Projects one protected action's workflow execution state together with its exact
bound proposal/plan metadata, verified ApprovalRecord linkage, and Core/Twin
command outcome linkage for authenticated read-only consumption by the Operations
BFF / UI and Audit / Intelligence readers. Nothing here mutates Core state,
grants approval, or retries/triggers workflow execution.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, cast

from cap_service_auth import (
    JwksKeySource,
    ServiceAuthError,
    ServicePrincipal,
    ServiceTokenVerifier,
    bearer_token,
)
from fastapi import FastAPI, HTTPException, Query, Request, Response

from automation.approval_request import ScheduleApprovalBindingV1
from automation.model import ActionBinding, utc
from automation.outcome import AutomationOutcome, OutcomeState
from automation.trusted_policy_context import (
    CoreDispatchFacts,
    ScheduleDispatchFacts,
    SimulatorDispatchFacts,
    ValidationDispatchFacts,
)
from automation.workflow import WorkflowState
from automation.workflow_context import WorkflowContext
from automation.workflow_state import WorkflowStateRecord

WORKFLOW_HISTORY_CONTRACT = "automation.workflow-history.v1"
WORKFLOW_HISTORY_V2_CONTRACT = "automation.branch-workflow-history.v1"
PROJECTION_AUTHORITY = "READ_ONLY_AUDIT_PROJECTION"
AUTOMATION_ISSUER = "http://keycloak:8080/realms/cap-platform"
AUTOMATION_JWKS_URL = f"{AUTOMATION_ISSUER}/protocol/openid-connect/certs"
AUTOMATION_AUDIENCE = "automation-service"
WORKFLOW_HISTORY_READ_SCOPE = "automation:workflow-history:read"
WORKFLOW_HISTORY_ALLOWED_CLIENTS = frozenset(
    {"cap-operations-bff", "cap-ai-intelligence"}
)
BRANCH_BINDING_SOURCES = frozenset(
    {"WORKFLOW_CONTEXT", "APPROVAL_REQUEST_BINDING", "TRUSTED_POLICY_CONTEXT"}
)
MAX_QUERY_LIMIT = 200
TERMINAL_OBSERVATION = "TERMINAL"
CORRELATION_HEADER = "X-Correlation-Id"
_CORRELATION_RE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_API_LOGGER = logging.getLogger("automation.history_api")


class WorkflowHistoryError(ValueError):
    """Raised when a workflow history projection or audit linkage is invalid."""


class WorkflowHistoryBindingError(WorkflowHistoryError):
    """Raised when approval, branch, or outcome linkage mismatches the action/world."""


class WorkflowHistoryConflictError(WorkflowHistoryError):
    """Raised when storing conflicting history for an existing run."""


class VerifierLike(Protocol):
    def verify(self, token: str) -> ServicePrincipal: ...


def _nonblank(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkflowHistoryError(f"{label} must be a nonblank string")
    return value


def _canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _compute_digest(body: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json_bytes(body)).hexdigest()


@dataclass(frozen=True, slots=True)
class ApprovalAuditLink:
    """Immutable reference binding one protected workflow to its HITL approval record."""

    approval_request_id: str
    approval_revision: int
    decision: str
    decided_by: str
    decided_at: datetime
    binding_digest: str
    approval_record_ref: str
    world_id: str
    action_id: str

    def __post_init__(self) -> None:
        _nonblank(self.approval_request_id, "approval_request_id")
        if type(self.approval_revision) is not int or self.approval_revision < 1:
            raise WorkflowHistoryError("approval_revision must be an int >= 1")
        _nonblank(self.decision, "decision")
        _nonblank(self.decided_by, "decided_by")
        if not utc(self.decided_at):
            raise WorkflowHistoryError("decided_at must be an aware UTC datetime")
        _nonblank(self.binding_digest, "binding_digest")
        if not self.binding_digest.startswith("sha256:"):
            raise WorkflowHistoryError("binding_digest must use sha256: prefix")
        _nonblank(self.approval_record_ref, "approval_record_ref")
        _nonblank(self.world_id, "world_id")
        _nonblank(self.action_id, "action_id")

    def to_record(self) -> dict[str, Any]:
        return {
            "approval_request_id": self.approval_request_id,
            "approval_revision": self.approval_revision,
            "decision": self.decision,
            "decided_by": self.decided_by,
            "decided_at": self.decided_at.isoformat().replace("+00:00", "Z"),
            "binding_digest": self.binding_digest,
            "approval_record_ref": self.approval_record_ref,
            "world_id": self.world_id,
            "action_id": self.action_id,
        }


@dataclass(frozen=True, slots=True)
class WorkflowTimelineEntry:
    """Single domain-readable lifecycle transition in a protected action run."""

    sequence: int
    recorded_at: datetime
    state: str
    wait_reason: str | None
    actor_kind: str
    summary: str
    evidence_ref: str | None = None

    def __post_init__(self) -> None:
        if type(self.sequence) is not int or self.sequence < 1:
            raise WorkflowHistoryError("sequence must be an int >= 1")
        if not utc(self.recorded_at):
            raise WorkflowHistoryError("recorded_at must be an aware UTC datetime")
        _nonblank(self.state, "state")
        if self.state not in {member.value for member in WorkflowState}:
            raise WorkflowHistoryError(f"unsupported workflow state: {self.state}")
        if self.wait_reason is not None:
            _nonblank(self.wait_reason, "wait_reason")
        _nonblank(self.actor_kind, "actor_kind")
        _nonblank(self.summary, "summary")
        if self.evidence_ref is not None:
            _nonblank(self.evidence_ref, "evidence_ref")

    def to_record(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "recorded_at": self.recorded_at.isoformat().replace("+00:00", "Z"),
            "state": self.state,
            "wait_reason": self.wait_reason,
            "actor_kind": self.actor_kind,
            "summary": self.summary,
            "evidence_ref": self.evidence_ref,
        }


def resolve_authoritative_branch_id(
    *,
    binding: ActionBinding,
    context: WorkflowContext | None = None,
    approval_binding: ScheduleApprovalBindingV1 | None = None,
    policy_facts: tuple[
        CoreDispatchFacts,
        ScheduleDispatchFacts,
        ValidationDispatchFacts,
        SimulatorDispatchFacts,
    ]
    | None = None,
    approval_request_branch_id: str | None = None,
) -> tuple[str | None, str | None]:
    """Resolve branch_id strictly from consistent immutable authoritative sources.

    Returns ``(None, None)`` when no authoritative branch binding exists; never
    defaults ambiguous legacy records to a branch name and never reads caller input.
    """
    candidates: list[tuple[str, str]] = []
    if context is not None:
        if context.world_id != binding.world_id:
            raise WorkflowHistoryBindingError(
                "workflow context world_id disagrees with ActionBinding"
            )
        if context.branch_id is not None:
            _nonblank(context.branch_id, "context.branch_id")
            candidates.append((context.branch_id, "WORKFLOW_CONTEXT"))

    if approval_binding is not None:
        if (
            approval_binding.world_id != binding.world_id
            or approval_binding.proposal_id != binding.proposal_id
            or approval_binding.proposal_revision != binding.proposal_revision
            or approval_binding.schedule_id != binding.plan_id
        ):
            raise WorkflowHistoryBindingError(
                "approval_binding identity disagrees with ActionBinding"
            )
        _nonblank(approval_binding.branch_id, "approval_binding.branch_id")
        candidates.append((approval_binding.branch_id, "APPROVAL_REQUEST_BINDING"))

    if approval_request_branch_id is not None:
        _nonblank(approval_request_branch_id, "approval_request_branch_id")
        candidates.append((approval_request_branch_id, "APPROVAL_REQUEST_BINDING"))

    if policy_facts is not None:
        core_f, sched_f, val_f, sim_f = policy_facts
        if core_f.world_id != binding.world_id or not (
            core_f.branch_id == sched_f.branch_id == val_f.branch_id == sim_f.branch_id
        ):
            raise WorkflowHistoryBindingError(
                "TrustedDispatchPolicyContext world/branch disagrees with ActionBinding"
            )
        candidates.append((sched_f.branch_id, "TRUSTED_POLICY_CONTEXT"))

    if not candidates:
        return None, None
    distinct_branches = {branch for branch, _ in candidates}
    if len(distinct_branches) != 1:
        raise WorkflowHistoryBindingError("AUTHORITATIVE_BRANCH_MISMATCH")
    return candidates[0]


@dataclass(frozen=True, slots=True)
class WorkflowHistoryProjection:
    """Versioned workflow history projection supporting v1 and branch-isolated v2."""

    contract_version: str
    projection_authority: str
    workflow_id: str
    run_id: str
    recorded_at: datetime
    world_id: str
    environment_id: str
    action_id: str
    correlation_id: str | None
    simulation_run_id: str | None
    definition_id: str
    definition_version: int
    proposal_id: str
    proposal_revision: str
    plan_id: str
    plan_digest: str
    plan_producer_id: str
    command_type: str
    command_version: int
    target_type: str
    target_id: str
    command_digest: str
    state_basis: tuple[dict[str, str], ...]
    workflow_state: str
    wait_reason: str | None
    engine_status: str
    observation: str
    end_reason: str | None
    approval_link: ApprovalAuditLink | None
    outcome: dict[str, Any] | None
    timeline: tuple[WorkflowTimelineEntry, ...]
    content_digest: str
    branch_id: str | None = None
    branch_binding_source: str | None = None
    v2_content_digest: str | None = None

    def body_document(self) -> dict[str, Any]:
        """Exact ``automation.workflow-history.v1`` body without branch extension."""
        return {
            "contract_version": self.contract_version,
            "projection_authority": self.projection_authority,
            "workflow_id": self.workflow_id,
            "run_id": self.run_id,
            "recorded_at": self.recorded_at.isoformat().replace("+00:00", "Z"),
            "world_id": self.world_id,
            "environment_id": self.environment_id,
            "action_id": self.action_id,
            "correlation_id": self.correlation_id,
            "simulation_run_id": self.simulation_run_id,
            "definition_id": self.definition_id,
            "definition_version": self.definition_version,
            "proposal_id": self.proposal_id,
            "proposal_revision": self.proposal_revision,
            "plan_id": self.plan_id,
            "plan_digest": self.plan_digest,
            "plan_producer_id": self.plan_producer_id,
            "command_type": self.command_type,
            "command_version": self.command_version,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "command_digest": self.command_digest,
            "state_basis": [dict(item) for item in self.state_basis],
            "workflow_state": self.workflow_state,
            "wait_reason": self.wait_reason,
            "engine_status": self.engine_status,
            "observation": self.observation,
            "end_reason": self.end_reason,
            "approval_link": (
                None if self.approval_link is None else self.approval_link.to_record()
            ),
            "outcome": self.outcome,
            "timeline": [entry.to_record() for entry in self.timeline],
        }

    def body_document_v2(self) -> dict[str, Any]:
        """Exact ``automation.branch-workflow-history.v1`` body with mandatory branch_id."""
        if self.branch_id is None or self.branch_binding_source is None:
            raise WorkflowHistoryBindingError("BRANCH_BINDING_UNAVAILABLE")
        doc = self.body_document()
        ordered: dict[str, Any] = {}
        for key, value in doc.items():
            if key == "contract_version":
                ordered[key] = WORKFLOW_HISTORY_V2_CONTRACT
            elif key == "world_id":
                ordered[key] = value
                ordered["branch_id"] = self.branch_id
                ordered["branch_binding_source"] = self.branch_binding_source
            else:
                ordered[key] = value
        return ordered

    def to_record(self) -> dict[str, Any]:
        doc = self.body_document()
        doc["content_digest"] = self.content_digest
        return doc

    def to_v2_record(self) -> dict[str, Any]:
        if self.v2_content_digest is None:
            raise WorkflowHistoryBindingError("BRANCH_BINDING_UNAVAILABLE")
        doc = self.body_document_v2()
        doc["content_digest"] = self.v2_content_digest
        return doc

    @classmethod
    def from_v1_record(
        cls,
        payload: Mapping[str, Any],
        *,
        branch_id: str | None = None,
        branch_binding_source: str | None = None,
        v2_content_digest: str | None = None,
    ) -> WorkflowHistoryProjection:
        """Reconstruct and cryptographically verify one stored projection payload."""
        if payload.get("contract_version") != WORKFLOW_HISTORY_CONTRACT:
            raise WorkflowHistoryError("unsupported stored workflow history contract")
        if payload.get("projection_authority") != PROJECTION_AUTHORITY:
            raise WorkflowHistoryError("unexpected projection_authority")
        recorded_at = _parse_utc(payload.get("recorded_at"), "recorded_at")
        approval_raw = payload.get("approval_link")
        approval_link = (
            None
            if approval_raw is None
            else ApprovalAuditLink(
                approval_request_id=str(approval_raw["approval_request_id"]),
                approval_revision=int(approval_raw["approval_revision"]),
                decision=str(approval_raw["decision"]),
                decided_by=str(approval_raw["decided_by"]),
                decided_at=_parse_utc(approval_raw["decided_at"], "decided_at"),
                binding_digest=str(approval_raw["binding_digest"]),
                approval_record_ref=str(approval_raw["approval_record_ref"]),
                world_id=str(approval_raw["world_id"]),
                action_id=str(approval_raw["action_id"]),
            )
        )
        timeline = tuple(
            WorkflowTimelineEntry(
                sequence=int(item["sequence"]),
                recorded_at=_parse_utc(item["recorded_at"], "timeline.recorded_at"),
                state=str(item["state"]),
                wait_reason=cast("str | None", item.get("wait_reason")),
                actor_kind=str(item["actor_kind"]),
                summary=str(item["summary"]),
                evidence_ref=cast("str | None", item.get("evidence_ref")),
            )
            for item in cast("list[Mapping[str, Any]]", payload["timeline"])
        )
        state_basis = tuple(
            {
                "entity_type": str(item["entity_type"]),
                "entity_id": str(item["entity_id"]),
                "revision": str(item["revision"]),
            }
            for item in cast("list[Mapping[str, Any]]", payload["state_basis"])
        )
        projection = cls(
            contract_version=str(payload["contract_version"]),
            projection_authority=str(payload["projection_authority"]),
            workflow_id=str(payload["workflow_id"]),
            run_id=str(payload["run_id"]),
            recorded_at=recorded_at,
            world_id=str(payload["world_id"]),
            environment_id=str(payload["environment_id"]),
            action_id=str(payload["action_id"]),
            correlation_id=cast("str | None", payload.get("correlation_id")),
            simulation_run_id=cast("str | None", payload.get("simulation_run_id")),
            definition_id=str(payload["definition_id"]),
            definition_version=int(payload["definition_version"]),
            proposal_id=str(payload["proposal_id"]),
            proposal_revision=str(payload["proposal_revision"]),
            plan_id=str(payload["plan_id"]),
            plan_digest=str(payload["plan_digest"]),
            plan_producer_id=str(payload["plan_producer_id"]),
            command_type=str(payload["command_type"]),
            command_version=int(payload["command_version"]),
            target_type=str(payload["target_type"]),
            target_id=str(payload["target_id"]),
            command_digest=str(payload["command_digest"]),
            state_basis=state_basis,
            workflow_state=str(payload["workflow_state"]),
            wait_reason=cast("str | None", payload.get("wait_reason")),
            engine_status=str(payload["engine_status"]),
            observation=str(payload["observation"]),
            end_reason=cast("str | None", payload.get("end_reason")),
            approval_link=approval_link,
            outcome=cast("dict[str, Any] | None", payload.get("outcome")),
            timeline=timeline,
            content_digest=str(payload["content_digest"]),
            branch_id=branch_id,
            branch_binding_source=branch_binding_source,
            v2_content_digest=v2_content_digest,
        )
        verify_projection_digests(projection)
        return projection


def _parse_utc(value: object, label: str) -> datetime:
    text = _nonblank(value, label)
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if not utc(parsed):
        raise WorkflowHistoryError(f"{label} must be a UTC ISO-8601 timestamp")
    return parsed


def verify_projection_digests(projection: WorkflowHistoryProjection) -> None:
    expected_v1 = _compute_digest(projection.body_document())
    if projection.content_digest != expected_v1:
        raise WorkflowHistoryError("projection content_digest mismatch")
    if (projection.branch_id is None) != (projection.branch_binding_source is None):
        raise WorkflowHistoryBindingError(
            "branch_id and branch_binding_source must both be set or both None"
        )
    if projection.branch_id is not None:
        _nonblank(projection.branch_id, "branch_id")
        if projection.branch_binding_source not in BRANCH_BINDING_SOURCES:
            raise WorkflowHistoryBindingError("unsupported branch_binding_source")
        expected_v2 = _compute_digest(projection.body_document_v2())
        if projection.v2_content_digest != expected_v2:
            raise WorkflowHistoryError("projection v2_content_digest mismatch")
    elif projection.v2_content_digest is not None:
        raise WorkflowHistoryBindingError(
            "v2_content_digest cannot be set when branch_id is None"
        )


def _validate_outcome_linkage(
    outcome: AutomationOutcome | Mapping[str, Any] | None,
    *,
    world_id: str,
    action_id: str,
    command_digest: str,
) -> dict[str, Any] | None:
    if outcome is None:
        return None
    record = (
        outcome.record()
        if isinstance(outcome, AutomationOutcome)
        else dict(cast(Mapping[str, Any], outcome))
    )
    if record.get("world_id") != world_id or record.get("action_id") != action_id:
        raise WorkflowHistoryBindingError(
            "outcome world_id/action_id disagrees with workflow ActionBinding"
        )
    if record.get("command_digest") != command_digest:
        raise WorkflowHistoryBindingError(
            "outcome command_digest disagrees with workflow ActionBinding"
        )
    if record.get("state") == OutcomeState.VERIFIED_SUCCESS.value and not record.get(
        "effect_verified"
    ):
        raise WorkflowHistoryBindingError(
            "VERIFIED_SUCCESS outcome requires effect_verified=true"
        )
    return record


def build_workflow_history_projection(
    *,
    binding: ActionBinding,
    state_record: WorkflowStateRecord,
    recorded_at: datetime,
    timeline: Sequence[WorkflowTimelineEntry],
    approval_link: ApprovalAuditLink | None = None,
    outcome_override: AutomationOutcome | None = None,
    branch_id: str | None = None,
    branch_binding_source: str | None = None,
) -> WorkflowHistoryProjection:
    """Assemble a verified workflow history projection supporting v1 and v2."""
    if not utc(recorded_at):
        raise WorkflowHistoryError("recorded_at must be an aware UTC datetime")
    if state_record.world_id is not None and state_record.world_id != binding.world_id:
        raise WorkflowHistoryBindingError(
            "workflow state_record.world_id disagrees with ActionBinding"
        )
    if (
        state_record.action_id is not None
        and state_record.action_id != binding.action_id
    ):
        raise WorkflowHistoryBindingError(
            "workflow state_record.action_id disagrees with ActionBinding"
        )
    if (
        state_record.environment_id is not None
        and state_record.environment_id != binding.environment_id
    ):
        raise WorkflowHistoryBindingError(
            "workflow state_record.environment_id disagrees with ActionBinding"
        )
    if (
        branch_id is not None
        and state_record.branch_id is not None
        and branch_id != state_record.branch_id
    ):
        raise WorkflowHistoryBindingError(
            "branch_id disagrees with workflow state_record.branch_id"
        )
    resolved_branch = branch_id if branch_id is not None else state_record.branch_id
    resolved_source = branch_binding_source
    if resolved_branch is not None:
        _nonblank(resolved_branch, "branch_id")
        if resolved_source is None:
            resolved_source = "WORKFLOW_CONTEXT"
        if resolved_source not in BRANCH_BINDING_SOURCES:
            raise WorkflowHistoryBindingError("unsupported branch_binding_source")
    elif resolved_source is not None:
        raise WorkflowHistoryBindingError(
            "branch_binding_source requires a bound branch_id"
        )

    if approval_link is not None and (
        approval_link.world_id != binding.world_id
        or approval_link.action_id != binding.action_id
    ):
        raise WorkflowHistoryBindingError(
            "approval_link world_id/action_id disagrees with ActionBinding"
        )
    effective_outcome = (
        state_record.outcome if outcome_override is None else outcome_override
    )
    if (
        state_record.outcome is not None
        and outcome_override is not None
        and state_record.outcome.record() != outcome_override.record()
    ):
        raise WorkflowHistoryBindingError(
            "outcome_override conflicts with state_record.outcome"
        )
    outcome_doc = _validate_outcome_linkage(
        effective_outcome,
        world_id=binding.world_id,
        action_id=binding.action_id,
        command_digest=binding.command_digest,
    )

    state_payload = state_record.record()
    current_state = state_payload.get("state")
    if not isinstance(current_state, str) or not current_state:
        raise WorkflowHistoryError("state_record must carry an observed workflow state")
    if not timeline:
        raise WorkflowHistoryError("at least one timeline entry is required")
    ordered_timeline = tuple(timeline)
    for idx, entry in enumerate(ordered_timeline, start=1):
        if entry.sequence != idx:
            raise WorkflowHistoryError("timeline sequences must be contiguous 1..N")

    draft = WorkflowHistoryProjection(
        contract_version=WORKFLOW_HISTORY_CONTRACT,
        projection_authority=PROJECTION_AUTHORITY,
        workflow_id=state_record.workflow_id,
        run_id=state_record.run_id,
        recorded_at=recorded_at,
        world_id=binding.world_id,
        environment_id=binding.environment_id,
        action_id=binding.action_id,
        correlation_id=state_record.correlation_id,
        simulation_run_id=state_record.simulation_run_id,
        definition_id=str(
            state_payload.get("definition_id") or "SINGLE_PROTECTED_ACTION"
        ),
        definition_version=int(state_payload.get("definition_version") or 1),
        proposal_id=binding.proposal_id,
        proposal_revision=binding.proposal_revision,
        plan_id=binding.plan_id,
        plan_digest=binding.plan_digest,
        plan_producer_id=binding.plan_producer_id,
        command_type=binding.command_type,
        command_version=binding.command_version,
        target_type=binding.target_type,
        target_id=binding.target_id,
        command_digest=binding.command_digest,
        state_basis=tuple(
            {
                "entity_type": sr.entity_type,
                "entity_id": sr.entity_id,
                "revision": sr.revision,
            }
            for sr in binding.state_basis
        ),
        workflow_state=current_state,
        wait_reason=cast("str | None", state_payload.get("wait_reason")),
        engine_status=state_record.engine_status,
        observation=state_record.observation.value,
        end_reason=state_record.end_reason,
        approval_link=approval_link,
        outcome=outcome_doc,
        timeline=ordered_timeline,
        content_digest="",
        branch_id=resolved_branch,
        branch_binding_source=resolved_source,
        v2_content_digest=None,
    )
    digest_v1 = _compute_digest(draft.body_document())
    digest_v2 = (
        None if resolved_branch is None else _compute_digest(draft.body_document_v2())
    )
    return WorkflowHistoryProjection(
        contract_version=draft.contract_version,
        projection_authority=draft.projection_authority,
        workflow_id=draft.workflow_id,
        run_id=draft.run_id,
        recorded_at=draft.recorded_at,
        world_id=draft.world_id,
        environment_id=draft.environment_id,
        action_id=draft.action_id,
        correlation_id=draft.correlation_id,
        simulation_run_id=draft.simulation_run_id,
        definition_id=draft.definition_id,
        definition_version=draft.definition_version,
        proposal_id=draft.proposal_id,
        proposal_revision=draft.proposal_revision,
        plan_id=draft.plan_id,
        plan_digest=draft.plan_digest,
        plan_producer_id=draft.plan_producer_id,
        command_type=draft.command_type,
        command_version=draft.command_version,
        target_type=draft.target_type,
        target_id=draft.target_id,
        command_digest=draft.command_digest,
        state_basis=draft.state_basis,
        workflow_state=draft.workflow_state,
        wait_reason=draft.wait_reason,
        engine_status=draft.engine_status,
        observation=draft.observation,
        end_reason=draft.end_reason,
        approval_link=draft.approval_link,
        outcome=draft.outcome,
        timeline=draft.timeline,
        content_digest=digest_v1,
        branch_id=resolved_branch,
        branch_binding_source=resolved_source,
        v2_content_digest=digest_v2,
    )


def validate_projection_transition(
    existing: WorkflowHistoryProjection, incoming: WorkflowHistoryProjection
) -> bool:
    """Validate idempotent duplicate vs valid forward update; return True if duplicate."""
    if (
        existing.content_digest == incoming.content_digest
        and existing.v2_content_digest == incoming.v2_content_digest
        and existing.branch_id == incoming.branch_id
        and existing.branch_binding_source == incoming.branch_binding_source
    ):
        return True
    if (
        existing.world_id != incoming.world_id
        or existing.environment_id != incoming.environment_id
        or existing.action_id != incoming.action_id
    ):
        raise WorkflowHistoryConflictError(
            "conflicting world/environment/action for existing workflow run"
        )
    if existing.branch_id is not None and incoming.branch_id != existing.branch_id:
        raise WorkflowHistoryConflictError(
            "cannot alter or clear bound branch_id on existing workflow run"
        )
    if existing.observation == TERMINAL_OBSERVATION:
        raise WorkflowHistoryConflictError(
            "cannot overwrite terminal workflow history projection with different content"
        )
    if len(incoming.timeline) < len(existing.timeline):
        raise WorkflowHistoryConflictError(
            "cannot shrink recorded workflow history timeline"
        )
    return False


class WorkflowHistoryStore(Protocol):
    def get(
        self, workflow_id: str, run_id: str
    ) -> WorkflowHistoryProjection | None: ...

    def query(
        self,
        *,
        world_id: str,
        correlation_id: str | None = None,
        action_id: str | None = None,
        simulation_run_id: str | None = None,
        branch_id: str | None = None,
        require_branch: bool = False,
        limit: int = 50,
    ) -> tuple[WorkflowHistoryProjection, ...]: ...


class InMemoryWorkflowHistoryStore:
    """Thread-safe deterministic read/append store for workflow history projections."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: dict[tuple[str, str], WorkflowHistoryProjection] = {}

    def record_history(
        self, projection: WorkflowHistoryProjection
    ) -> WorkflowHistoryProjection:
        verify_projection_digests(projection)
        key = (projection.workflow_id, projection.run_id)
        with self._lock:
            existing = self._runs.get(key)
            if existing is not None and validate_projection_transition(
                existing, projection
            ):
                return existing
            self._runs[key] = projection
        return projection

    def get(self, workflow_id: str, run_id: str) -> WorkflowHistoryProjection | None:
        with self._lock:
            return self._runs.get((workflow_id, run_id))

    def query(
        self,
        *,
        world_id: str,
        correlation_id: str | None = None,
        action_id: str | None = None,
        simulation_run_id: str | None = None,
        branch_id: str | None = None,
        require_branch: bool = False,
        limit: int = 50,
    ) -> tuple[WorkflowHistoryProjection, ...]:
        _nonblank(world_id, "world_id")
        if require_branch:
            _nonblank(branch_id, "branch_id")
        with self._lock:
            matches = [
                proj
                for proj in self._runs.values()
                if proj.world_id == world_id
                and (correlation_id is None or proj.correlation_id == correlation_id)
                and (action_id is None or proj.action_id == action_id)
                and (
                    simulation_run_id is None
                    or proj.simulation_run_id == simulation_run_id
                )
                and (
                    (not require_branch and branch_id is None)
                    or (proj.branch_id is not None and proj.branch_id == branch_id)
                )
            ]
        matches.sort(
            key=lambda p: (p.recorded_at, p.workflow_id, p.run_id),
            reverse=True,
        )
        return tuple(matches[:limit])


def workflow_history_verifier(
    environ: Mapping[str, str] = os.environ,
) -> ServiceTokenVerifier:
    issuer = environ.get("CAP_AUTOMATION_HISTORY_ISSUER", "")
    jwks = environ.get("CAP_AUTOMATION_HISTORY_JWKS_URL", "")
    audience = environ.get("CAP_AUTOMATION_HISTORY_AUDIENCE", "")
    raw_clients = environ.get("CAP_AUTOMATION_HISTORY_ALLOWED_CLIENTS", "")
    clients = frozenset(c.strip() for c in raw_clients.split(",") if c.strip())
    if (
        issuer != AUTOMATION_ISSUER
        or jwks != AUTOMATION_JWKS_URL
        or audience != AUTOMATION_AUDIENCE
        or not clients
        or not clients <= WORKFLOW_HISTORY_ALLOWED_CLIENTS
    ):
        raise RuntimeError("Automation workflow-history verifier config rejected")
    return ServiceTokenVerifier(
        issuer=issuer,
        audience=audience,
        allowed_clients=clients,
        keys=JwksKeySource(jwks),
    )


def _log_request(
    request: Request, status: int, started: float, error_type: str | None = None
) -> None:
    """One event per request: route template and outcome, never headers or bodies."""
    # Unmatched paths are caller-chosen text, so only a matched template is logged.
    route = getattr(request.scope.get("route"), "path", "unmatched")
    if route == "/healthz" and status < 400:
        return  # probed every few seconds
    supplied = request.headers.get(CORRELATION_HEADER, "")
    extra: dict[str, Any] = {
        "event_name": "automation.history_request_completed",
        "correlation_id": (
            supplied if _CORRELATION_RE.fullmatch(supplied) else uuid.uuid4().hex
        ),
        "attributes": {
            "route": route,
            "method": request.method,
            "status_code": status,
            "duration_ms": round((time.perf_counter() - started) * 1000, 3),
        },
    }
    if status < 400:
        # Only an authorized request gets its caller-supplied world recorded.
        extra["world_id"] = request.query_params.get("world_id")
        level = logging.INFO
    else:
        extra["event_name"] = "automation.history_request_failed"
        level = logging.ERROR if status >= 500 else logging.WARNING
        extra["error_code"] = f"HISTORY_HTTP_{status}"
        if error_type is not None:
            extra["error_type"] = error_type
    _API_LOGGER.log(level, "workflow history request", extra=extra)


def create_workflow_history_app(
    store: WorkflowHistoryStore,
    verifier: VerifierLike,
    *,
    health_check: Callable[[], None] | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Automation Workflow History & Audit Read API",
        docs_url=None,
        redoc_url=None,
    )

    @app.middleware("http")
    async def observe_request(  # pyright: ignore[reportUnusedFunction]
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as error:
            _log_request(request, 500, started, type(error).__name__)
            raise
        _log_request(request, response.status_code, started)
        return response

    def _authorize(request: Request) -> None:
        try:
            principal = verifier.verify(
                bearer_token(request.headers.get("authorization"))
            )
            if (
                principal.client_id not in WORKFLOW_HISTORY_ALLOWED_CLIENTS
                or principal.audience != AUTOMATION_AUDIENCE
            ):
                raise ServiceAuthError("CLIENT_NOT_ALLOWED")
            principal.require_exact_scopes(frozenset({WORKFLOW_HISTORY_READ_SCOPE}))
        except ServiceAuthError as error:
            if error.code == "SIGNING_KEYS_UNAVAILABLE":
                raise HTTPException(
                    status_code=503, detail="Workflow history auth unavailable"
                ) from error
            status = (
                403
                if error.code
                in {
                    "CLIENT_NOT_ALLOWED",
                    "MISSING_SCOPE",
                    "INSUFFICIENT_SCOPE",
                    "FORBIDDEN",
                    "SCOPE_SET_MISMATCH",
                }
                else 401
            )
            raise HTTPException(
                status_code=status,
                detail="Authenticated workflow-history reader required",
                headers={"WWW-Authenticate": "Bearer"},
            ) from error

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        if health_check is not None:
            try:
                health_check()
            except Exception as error:
                raise HTTPException(
                    status_code=503, detail="Workflow history store unavailable"
                ) from error
        return {
            "status": "ok",
            "service": "automation-service",
            "contract": WORKFLOW_HISTORY_CONTRACT,
        }

    @app.get(
        "/internal/v1/workflows/history",
        operation_id="listAutomationWorkflowHistoryV1",
    )
    def list_history(  # pyright: ignore[reportUnusedFunction]
        request: Request,
        world_id: str,
        correlation_id: str | None = None,
        action_id: str | None = None,
        limit: int = Query(default=50, ge=1, le=MAX_QUERY_LIMIT),
    ) -> dict[str, object]:
        _authorize(request)
        if not world_id.strip():
            raise HTTPException(status_code=422, detail="world_id is required")
        items = store.query(
            world_id=world_id,
            correlation_id=correlation_id,
            action_id=action_id,
            limit=limit,
        )
        return {
            "contract_version": WORKFLOW_HISTORY_CONTRACT,
            "projection_authority": PROJECTION_AUTHORITY,
            "world_id": world_id,
            "items": [item.to_record() for item in items],
        }

    @app.get(
        "/internal/v1/workflows/{workflow_id}/runs/{run_id}/history",
        operation_id="getAutomationWorkflowHistoryV1",
    )
    def get_run_history(  # pyright: ignore[reportUnusedFunction]
        workflow_id: str,
        run_id: str,
        request: Request,
        world_id: str,
    ) -> dict[str, Any]:
        _authorize(request)
        if not world_id.strip():
            raise HTTPException(status_code=422, detail="world_id is required")
        found = store.get(workflow_id, run_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Workflow history not found")
        if found.world_id != world_id:
            raise HTTPException(
                status_code=409,
                detail="Workflow history world_id does not match request",
            )
        return found.to_record()

    @app.get(
        "/internal/v2/workflows/history",
        operation_id="listAutomationWorkflowHistoryV2",
    )
    def list_history_v2(  # pyright: ignore[reportUnusedFunction]
        request: Request,
        world_id: str,
        branch_id: str,
        simulation_run_id: str | None = None,
        correlation_id: str | None = None,
        action_id: str | None = None,
        limit: int = Query(default=50, ge=1, le=MAX_QUERY_LIMIT),
    ) -> dict[str, object]:
        _authorize(request)
        if not world_id.strip() or not branch_id.strip():
            raise HTTPException(
                status_code=422, detail="world_id and branch_id are required"
            )
        items = store.query(
            world_id=world_id,
            correlation_id=correlation_id,
            action_id=action_id,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            require_branch=True,
            limit=limit,
        )
        return {
            "contract_version": WORKFLOW_HISTORY_V2_CONTRACT,
            "projection_authority": PROJECTION_AUTHORITY,
            "world_id": world_id,
            "branch_id": branch_id,
            "items": [item.to_v2_record() for item in items],
        }

    @app.get(
        "/internal/v2/workflows/{workflow_id}/runs/{run_id}/history",
        operation_id="getAutomationWorkflowHistoryV2",
    )
    def get_run_history_v2(  # pyright: ignore[reportUnusedFunction]
        workflow_id: str,
        run_id: str,
        request: Request,
        world_id: str,
        branch_id: str,
    ) -> dict[str, Any]:
        _authorize(request)
        if not world_id.strip() or not branch_id.strip():
            raise HTTPException(
                status_code=422, detail="world_id and branch_id are required"
            )
        found = store.get(workflow_id, run_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Workflow history not found")
        if found.world_id != world_id:
            raise HTTPException(
                status_code=409,
                detail="Workflow history world_id does not match request",
            )
        if found.branch_id is None or found.v2_content_digest is None:
            raise HTTPException(
                status_code=409,
                detail="BRANCH_BINDING_UNAVAILABLE: authoritative branch_id missing",
            )
        if found.branch_id != branch_id:
            raise HTTPException(
                status_code=409,
                detail="BRANCH_MISMATCH: Workflow history branch_id does not match request",
            )
        return found.to_v2_record()

    return app


def create_workflow_history_app_from_env(
    environ: Mapping[str, str] = os.environ,
) -> FastAPI:
    from automation.history_store import PostgresWorkflowHistoryStore

    dsn = environ.get("CAP_AUTOMATION_HISTORY_DSN", "").strip()
    if not dsn:
        raise WorkflowHistoryError("CAP_AUTOMATION_HISTORY_DSN is required")
    store = PostgresWorkflowHistoryStore(dsn)
    return create_workflow_history_app(
        store,
        workflow_history_verifier(environ),
        health_check=store.check_health,
    )


__all__ = [
    "AUTOMATION_AUDIENCE",
    "AUTOMATION_ISSUER",
    "AUTOMATION_JWKS_URL",
    "BRANCH_BINDING_SOURCES",
    "PROJECTION_AUTHORITY",
    "WORKFLOW_HISTORY_ALLOWED_CLIENTS",
    "WORKFLOW_HISTORY_CONTRACT",
    "WORKFLOW_HISTORY_READ_SCOPE",
    "WORKFLOW_HISTORY_V2_CONTRACT",
    "ApprovalAuditLink",
    "InMemoryWorkflowHistoryStore",
    "VerifierLike",
    "WorkflowHistoryBindingError",
    "WorkflowHistoryConflictError",
    "WorkflowHistoryError",
    "WorkflowHistoryProjection",
    "WorkflowHistoryStore",
    "WorkflowTimelineEntry",
    "build_workflow_history_projection",
    "create_workflow_history_app",
    "create_workflow_history_app_from_env",
    "resolve_authoritative_branch_id",
    "validate_projection_transition",
    "verify_projection_digests",
    "workflow_history_verifier",
]
