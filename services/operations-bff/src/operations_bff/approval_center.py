"""Approval Center BFF contracts and authority delegation.

The BFF presents persisted approval facts and forwards a human decision to the
owning approval authority. It never creates approvals, changes canonical state,
or treats a receipt as execution.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from .actor import ActorContext, Authenticated
from .errors import BadRequest, BffError, Unavailable


@dataclass(frozen=True)
class ApprovalQuery:
    status: str
    limit: int
    cursor: str | None
    actor: ActorContext
    authenticated: Authenticated
    correlation_id: str


@dataclass(frozen=True)
class ApprovalDecision:
    approval_request_id: str
    decision: str
    request_revision: int
    binding_sha256: str
    expected_revision: str
    policy_version: str
    idempotency_key: str
    reason: str
    actor: ActorContext
    authenticated: Authenticated
    correlation_id: str
    decided_at: datetime


class ApprovalReader(Protocol):
    """Adapter to the durable HITL approval query and decision authority."""

    def list_approvals(self, query: ApprovalQuery) -> Mapping[str, Any]: ...

    def get_approval(
        self, approval_request_id: str, query: ApprovalQuery
    ) -> Mapping[str, Any] | None: ...

    def decide(self, decision: ApprovalDecision) -> Mapping[str, Any]: ...


class ApprovalCenterService:
    def __init__(self, reader: ApprovalReader) -> None:
        self._reader = reader

    def list(self, query: ApprovalQuery) -> Mapping[str, Any]:
        try:
            body = self._reader.list_approvals(query)
        except BffError:
            raise
        except Exception as exc:
            raise Unavailable(
                "Approval records are unavailable",
                {"unavailable_sources": ["approval-authority"], "required": True},
            ) from exc
        if (
            not isinstance(body, Mapping)
            or body.get("contract_version") != "bff.approvals-query.v1"
        ):
            raise Unavailable("Approval authority returned an invalid query response")
        if body.get("status_filter") != query.status:
            raise Unavailable("Approval authority returned a mismatched status filter")
        items = body.get("items")
        if not isinstance(items, list) or len(items) > query.limit:
            raise Unavailable("Approval authority returned an invalid approval page")
        for item in items:
            if not isinstance(item, Mapping) or not _valid_summary(item):
                raise Unavailable(
                    "Approval authority returned incomplete binding context"
                )
            if query.status == "PENDING" and item.get("status") != "PENDING":
                raise Unavailable(
                    "Approval authority returned an item outside the requested filter"
                )
            if query.status == "COMPLETED" and item.get("status") == "PENDING":
                raise Unavailable(
                    "Approval authority returned an item outside the requested filter"
                )
        page = body.get("page")
        if (
            not isinstance(page, Mapping)
            or page.get("limit") != query.limit
            or (
                page.get("next_cursor") is not None
                and not _text(page.get("next_cursor"))
            )
            or not _text(body.get("generated_at"))
            or not _text(body.get("correlation_id"))
        ):
            raise Unavailable("Approval authority returned an invalid page envelope")
        return body

    def decide(self, decision: ApprovalDecision) -> Mapping[str, Any]:
        if decision.decision not in {"APPROVE", "REJECT"}:
            raise BadRequest("decision must be APPROVE or REJECT")
        if not decision.reason.strip():
            raise BadRequest("decision reason is required")
        try:
            receipt = self._reader.decide(decision)
        except BffError:
            raise
        except Exception as exc:
            raise Unavailable(
                "Approval decision authority is unavailable",
                {"unavailable_sources": ["approval-authority"], "required": True},
            ) from exc
        if (
            not isinstance(receipt, Mapping)
            or receipt.get("contract_version") != "bff.approval-decision-receipt.v1"
        ):
            raise Unavailable("Approval authority returned an invalid decision receipt")
        if receipt.get("approval_request_id") != decision.approval_request_id:
            raise Unavailable(
                "Approval authority returned a mismatched decision receipt"
            )
        if (
            receipt.get("outcome")
            not in {"RECORDED", "REJECTED", "STALE", "EXPIRED", "FORBIDDEN", "CONFLICT"}
            or receipt.get("request_revision") != decision.request_revision
            or receipt.get("binding_sha256") != decision.binding_sha256
            or not _text(receipt.get("decision_id"))
            or not _text(receipt.get("policy_version"))
            or receipt.get("policy_version") != decision.policy_version
            or not _text(receipt.get("recorded_at"))
            or not _text(receipt.get("idempotency_key"))
            or receipt.get("idempotency_key") != decision.idempotency_key
            or not _text(receipt.get("correlation_id"))
            or not isinstance(receipt.get("acted_as"), Mapping)
            or receipt["acted_as"].get("actor_id") != decision.actor.actor_id
            or receipt["acted_as"].get("derived_from") != "SESSION"
        ):
            raise Unavailable("Approval authority returned an unknown decision outcome")
        return receipt

    def detail(
        self, approval_request_id: str, query: ApprovalQuery
    ) -> Mapping[str, Any]:
        try:
            body = self._reader.get_approval(approval_request_id, query)
        except BffError:
            raise
        except Exception as exc:
            raise Unavailable(
                "Approval detail is unavailable",
                {"unavailable_sources": ["approval-authority"], "required": True},
            ) from exc
        if (
            not isinstance(body, Mapping)
            or body.get("approval_request_id") != approval_request_id
        ):
            raise Unavailable("Approval authority returned a mismatched detail record")
        if (
            not _valid_summary(body)
            or not isinstance(body.get("audit_records"), list)
            or not isinstance(body.get("presentation"), Mapping)
            or not _valid_presentation(body["presentation"])
        ):
            raise Unavailable(
                "Approval authority returned incomplete approval audit context"
            )
        return {
            "contract_version": "bff.approval-detail.v1",
            "item": {
                key: value
                for key, value in body.items()
                if key not in {"audit_records", "presentation"}
            },
            "audit_records": body["audit_records"],
            "presentation": body["presentation"],
        }


def _valid_summary(item: Mapping[str, Any]) -> bool:
    binding = item.get("binding")
    if not isinstance(binding, Mapping):
        return False
    authority = binding.get("authority")
    return bool(
        _text(item.get("approval_request_id"))
        and type(item.get("request_revision")) is int
        and item.get("request_revision") == 1
        and _sha256(item.get("binding_sha256"))
        and item.get("status")
        in {
            "PENDING",
            "APPROVED",
            "REJECTED",
            "CHANGES_REQUESTED",
            "REQUEST_ALTERNATIVE",
            "EXPIRED",
            "SUPERSEDED",
            "CANCELLED",
            "CONSUMED",
        }
        and _text(item.get("requester_id"))
        and _text(item.get("created_at"))
        and _text(item.get("expires_at"))
        and all(
            _text(binding.get(k))
            for k in (
                "action_proposal_id",
                "proposal_revision",
                "target",
                "target_revision",
                "world_id",
                "run_id",
                "branch_id",
                "base_revision",
                "expected_revision",
                "decision_context_version",
                "policy_version",
            )
        )
        and all(
            binding.get(k) is None or _text(binding.get(k))
            for k in (
                "recovery_plan_id",
                "recovery_plan_content_digest",
                "schedule_candidate_id",
            )
        )
        and isinstance(binding.get("target_scope"), Mapping)
        and isinstance(authority, Mapping)
        and _text(authority.get("risk_class"))
        and _text(authority.get("policy_id"))
        and _text(authority.get("policy_version"))
        and _text(authority.get("action_id"))
        and type(authority.get("action_version")) is int
        and authority.get("authority_level") in {"L0", "L1", "L2", "L3", "L4"}
        and authority.get("decision")
        in {"HUMAN_REQUIRED", "DUAL_APPROVAL_REQUIRED", "BREAK_GLASS_ONLY"}
        and isinstance(authority.get("hard_human_required"), bool)
        and isinstance(authority.get("dual_approval_required"), bool)
        and isinstance(authority.get("required_approver_roles"), list)
        and bool(authority.get("required_approver_roles"))
        and type(authority.get("required_approval_count")) is int
    )


def _valid_presentation(value: Mapping[str, Any]) -> bool:
    return bool(
        _text(value.get("summary"))
        and _text(value.get("reason"))
        and isinstance(value.get("evidence_refs"), list)
        and isinstance(value.get("counter_evidence_refs"), list)
        and isinstance(value.get("alternatives"), list)
        and isinstance(value.get("unknowns"), list)
        and _text(value.get("risk_summary"))
        and value.get("reversibility")
        in {"REVERSIBLE", "COMPENSATABLE", "IRREVERSIBLE"}
    )


def _sha256(value: object) -> bool:
    import re

    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())
