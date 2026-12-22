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
import os
import threading
from collections.abc import Mapping, Sequence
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
from fastapi import FastAPI, HTTPException, Query, Request

from automation.model import ActionBinding, utc
from automation.outcome import AutomationOutcome, OutcomeState
from automation.workflow import WorkflowState
from automation.workflow_state import WorkflowStateRecord

WORKFLOW_HISTORY_CONTRACT = "automation.workflow-history.v1"
PROJECTION_AUTHORITY = "READ_ONLY_AUDIT_PROJECTION"
AUTOMATION_ISSUER = "http://keycloak:8080/realms/cap-platform"
AUTOMATION_JWKS_URL = f"{AUTOMATION_ISSUER}/protocol/openid-connect/certs"
AUTOMATION_AUDIENCE = "automation-service"
WORKFLOW_HISTORY_READ_SCOPE = "automation:workflow-history:read"
WORKFLOW_HISTORY_ALLOWED_CLIENTS = frozenset(
    {"cap-operations-bff", "cap-ai-intelligence"}
)
MAX_QUERY_LIMIT = 200


class WorkflowHistoryError(ValueError):
    """Raised when a workflow history projection or audit linkage is invalid."""


class WorkflowHistoryBindingError(WorkflowHistoryError):
    """Raised when approval or outcome linkage mismatches the bound action/world."""


class WorkflowHistoryConflictError(WorkflowHistoryError):
    """Raised when storing conflicting history for an existing run."""


class VerifierLike(Protocol):
    def verify(self, token: str | None) -> ServicePrincipal: ...


def _nonblank(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkflowHistoryError(f"{label} must be a nonblank string")
    return value


def _canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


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
            raise WorkflowHistoryError("timeline sequence must be an int >= 1")
        if not utc(self.recorded_at):
            raise WorkflowHistoryError("timeline recorded_at must be aware UTC")
        _nonblank(self.state, "timeline state")
        if self.state not in {s.value for s in WorkflowState}:
            raise WorkflowHistoryError(f"unknown timeline state {self.state!r}")
        if (self.state == WorkflowState.WAITING.value) != (
            self.wait_reason is not None
        ):
            raise WorkflowHistoryError("wait_reason belongs exclusively to WAITING")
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


@dataclass(frozen=True, slots=True)
class WorkflowHistoryProjection:
    """Versioned ``automation.workflow-history.v1`` domain audit projection."""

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

    def body_document(self) -> dict[str, Any]:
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

    def to_record(self) -> dict[str, Any]:
        doc = self.body_document()
        doc["content_digest"] = self.content_digest
        return doc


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
) -> WorkflowHistoryProjection:
    """Assemble a verified ``automation.workflow-history.v1`` projection."""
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
    )
    digest = (
        "sha256:"
        + hashlib.sha256(_canonical_json_bytes(draft.body_document())).hexdigest()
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
        content_digest=digest,
    )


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
        expected = (
            "sha256:"
            + hashlib.sha256(
                _canonical_json_bytes(projection.body_document())
            ).hexdigest()
        )
        if projection.content_digest != expected:
            raise WorkflowHistoryError("projection content_digest mismatch")
        key = (projection.workflow_id, projection.run_id)
        with self._lock:
            existing = self._runs.get(key)
            if existing is not None:
                if existing.content_digest == projection.content_digest:
                    return existing
                if (
                    existing.world_id != projection.world_id
                    or existing.action_id != projection.action_id
                ):
                    raise WorkflowHistoryConflictError(
                        "conflicting world/action for existing workflow run"
                    )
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
        limit: int = 50,
    ) -> tuple[WorkflowHistoryProjection, ...]:
        _nonblank(world_id, "world_id")
        with self._lock:
            matches = [
                proj
                for proj in self._runs.values()
                if proj.world_id == world_id
                and (correlation_id is None or proj.correlation_id == correlation_id)
                and (action_id is None or proj.action_id == action_id)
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


def create_workflow_history_app(
    store: WorkflowHistoryStore,
    verifier: VerifierLike,
) -> FastAPI:
    app = FastAPI(
        title="Automation Workflow History & Audit Read API",
        docs_url=None,
        redoc_url=None,
    )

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

    return app
