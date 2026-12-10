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

from .actor import ActorContext
from .errors import BadRequest, Unavailable


@dataclass(frozen=True)
class ApprovalQuery:
    status: str
    limit: int
    cursor: str | None
    actor: ActorContext
    correlation_id: str


@dataclass(frozen=True)
class ApprovalDecision:
    approval_request_id: str
    decision: str
    expected_revision: str
    policy_version: str
    idempotency_key: str
    rejection_reason: str | None
    actor: ActorContext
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
        if (
            decision.decision == "REJECT"
            and not (decision.rejection_reason or "").strip()
        ):
            raise BadRequest("rejection_reason is required for rejection")
        if decision.decision == "APPROVE" and decision.rejection_reason is not None:
            raise BadRequest("rejection_reason is only valid for rejection")
        try:
            receipt = self._reader.decide(decision)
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
            or not _text(receipt.get("revision"))
            or not _text(receipt.get("policy_version"))
            or not _text(receipt.get("recorded_at"))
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
            or not _text(body.get("consequence_summary"))
        ):
            raise Unavailable(
                "Approval authority returned incomplete approval audit context"
            )
        return {
            "contract_version": "bff.approval-detail.v1",
            "item": {
                key: value
                for key, value in body.items()
                if key not in {"audit_records", "consequence_summary"}
            },
            "audit_records": body["audit_records"],
            "consequence_summary": body["consequence_summary"],
        }


def _valid_summary(item: Mapping[str, Any]) -> bool:
    binding = item.get("binding")
    if not isinstance(binding, Mapping):
        return False
    authority = binding.get("authority")
    return bool(
        _text(item.get("approval_request_id"))
        and _text(item.get("revision"))
        and item.get("status")
        in {"PENDING", "APPROVED", "REJECTED", "EXPIRED", "SUPERSEDED"}
        and _text(item.get("requester_actor_id"))
        and _text(item.get("created_at"))
        and _text(item.get("expires_at"))
        and item.get("freshness") in {"CURRENT", "STALE", "EXPIRED", "UNKNOWN"}
        and all(
            _text(binding.get(k))
            for k in (
                "action_proposal_id",
                "proposal_revision",
                "target",
                "world_id",
                "base_revision",
                "decision_context_version",
            )
        )
        and isinstance(authority, Mapping)
        and all(
            _text(authority.get(k))
            for k in (
                "risk_class",
                "policy_id",
                "policy_version",
                "action_id",
                "decision",
            )
        )
    )


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())
