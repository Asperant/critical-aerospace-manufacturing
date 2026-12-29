"""Authenticated Operations BFF transport to the HITL approval authority.

The adapter carries a client-credentials token and a separately signed
session-derived ActorContext. It maps the published HITL contracts without
creating freshness, presentation, policy or binding facts.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import quote

import httpx
from opentelemetry import propagate, trace

from .approval_center import ApprovalDecision, ApprovalQuery
from .delegation import HITL_AUDIENCE, ActorContextIssuer, issue_session_actor_assertion
from .errors import Conflict, NotFound, PermissionDenied, Unavailable

READ_SCOPE = "hitl:approval:read"
DECIDE_SCOPE = "hitl:approval:decide"
BFF_BINDING_FIELDS = (
    "action_proposal_id",
    "proposal_revision",
    "recovery_plan_id",
    "recovery_plan_content_digest",
    "schedule_candidate_id",
    "target",
    "target_revision",
    "target_scope",
    "world_id",
    "run_id",
    "branch_id",
    "base_revision",
    "expected_revision",
    "decision_context_version",
    "policy_version",
    "authority",
)


class ScopedTokenProvider(Protocol):
    def access_token(self, *, audience: str, scope: str) -> str: ...


class HitlApprovalHTTPClient:
    """Map participant-scoped HITL v1 HTTP responses into BFF v1 responses."""

    def __init__(
        self,
        *,
        base_url: str,
        world_id: str,
        run_id: str,
        branch_id: str,
        read_credentials: ScopedTokenProvider,
        decide_credentials: ScopedTokenProvider,
        actor_signer: ActorContextIssuer,
        http_client: httpx.Client,
        clock,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("HITL base URL must be absolute HTTP(S)")
        if not all(value.strip() for value in (world_id, run_id, branch_id)):
            raise ValueError("HITL world, run and branch bindings are required")
        self._base_url = base_url.rstrip("/")
        self._scope = {
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
        }
        self._read_credentials = read_credentials
        self._decide_credentials = decide_credentials
        self._actor_signer = actor_signer
        self._http = http_client
        self._clock = clock

    def list_approvals(self, query: ApprovalQuery) -> Mapping[str, Any]:
        upstream_filter = "ALL" if query.status == "COMPLETED" else query.status
        body = self._request(
            "GET",
            "/internal/v1/approval-requests",
            authenticated=query.authenticated,
            correlation_id=query.correlation_id,
            credential_provider=self._read_credentials,
            scope=READ_SCOPE,
            params={
                **self._scope,
                "status_filter": upstream_filter,
                "limit": query.limit,
                **({"cursor": query.cursor} if query.cursor else {}),
            },
        )
        self._validate_page(body, query)
        items = [self._summary(item) for item in body["items"]]
        if any(not self._matches_scope(item["binding"]) for item in items):
            raise Unavailable("HITL returned an approval from another scope")
        if query.status == "COMPLETED":
            items = [item for item in items if item["status"] != "PENDING"]
        return {
            "contract_version": "bff.approvals-query.v1",
            "status_filter": query.status,
            "items": items,
            "page": body["page"],
            "generated_at": body["generated_at"],
            "correlation_id": body["correlation_id"],
        }

    def get_approval(
        self, approval_request_id: str, query: ApprovalQuery
    ) -> Mapping[str, Any] | None:
        body = self._request(
            "GET",
            f"/internal/v1/approval-requests/{quote(approval_request_id, safe='')}",
            authenticated=query.authenticated,
            correlation_id=query.correlation_id,
            credential_provider=self._read_credentials,
            scope=READ_SCOPE,
        )
        detail = self._validate_detail(body, approval_request_id)
        summary = self._summary(detail)
        if not self._matches_scope(summary["binding"]):
            raise Unavailable("HITL returned an approval from another scope")
        decisions = detail.get("decisions")
        if not isinstance(decisions, list):
            raise Unavailable("HITL returned an invalid decision history")
        audit_records = [self._audit_record(item) for item in decisions]
        presentation = detail.get("presentation")
        if not isinstance(presentation, Mapping):
            raise Unavailable("HITL returned incomplete presentation context")
        return {
            **summary,
            "audit_records": audit_records,
            "presentation": dict(presentation),
        }

    def _matches_scope(self, binding: Mapping[str, Any]) -> bool:
        return all(binding.get(key) == value for key, value in self._scope.items())

    def decide(self, decision: ApprovalDecision) -> Mapping[str, Any]:
        current = self._request(
            "GET",
            f"/internal/v1/approval-requests/{quote(decision.approval_request_id, safe='')}",
            authenticated=decision.authenticated,
            correlation_id=decision.correlation_id,
            credential_provider=self._read_credentials,
            scope=READ_SCOPE,
        )
        detail = self._validate_detail(current, decision.approval_request_id)
        self._assert_current_binding(detail, decision)
        hitl_decision = "APPROVED" if decision.decision == "APPROVE" else "REJECTED"
        body = self._request(
            "POST",
            f"/internal/v1/approval-requests/{quote(decision.approval_request_id, safe='')}/decisions",
            authenticated=decision.authenticated,
            correlation_id=decision.correlation_id,
            credential_provider=self._decide_credentials,
            scope=DECIDE_SCOPE,
            json={
                "schema_version": "approval-decision-command.v1",
                "request_revision": decision.request_revision,
                "binding_sha256": decision.binding_sha256,
                "policy_version": decision.policy_version,
                "decision": hitl_decision,
                "reason": decision.reason,
                "idempotency_key": decision.idempotency_key,
            },
        )
        if (
            body.get("schema_version") != "approval-decision.v1"
            or body.get("approval_request_id") != decision.approval_request_id
            or body.get("request_revision") != decision.request_revision
            or body.get("binding_sha256") != decision.binding_sha256
            or body.get("policy_version") != decision.policy_version
            or body.get("idempotency_key") != decision.idempotency_key
            or body.get("decision") != hitl_decision
            or body.get("reason") != decision.reason
            or body.get("approver_id") != decision.actor.actor_id
            or body.get("approver_role")
            not in detail["binding"]["authority"].get("required_approver_roles", [])
        ):
            raise Unavailable("HITL returned a mismatched decision record")
        return {
            "contract_version": "bff.approval-decision-receipt.v1",
            "approval_request_id": body["approval_request_id"],
            "outcome": "RECORDED",
            "request_revision": body["request_revision"],
            "binding_sha256": body["binding_sha256"],
            "decision_id": body["decision_id"],
            "decision": body["decision"],
            "reason": body["reason"],
            "idempotency_key": body["idempotency_key"],
            "acted_as": {
                "actor_id": body["approver_id"],
                "derived_from": "SESSION",
            },
            "policy_version": body["policy_version"],
            "recorded_at": body["decided_at"],
            "correlation_id": decision.correlation_id,
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        authenticated,
        correlation_id: str,
        credential_provider: ScopedTokenProvider,
        scope: str,
        params: Mapping[str, str | int | None] | None = None,
        json: Mapping[str, object] | None = None,
    ) -> dict[str, Any]:
        now = self._clock()
        try:
            service_credential = credential_provider.access_token(
                audience=HITL_AUDIENCE, scope=scope
            )
            assertion = issue_session_actor_assertion(
                self._actor_signer,
                authenticated,
                audience=HITL_AUDIENCE,
                world_id=self._scope["world_id"],
                run_id=self._scope["run_id"],
                branch_id=self._scope["branch_id"],
                correlation_id=correlation_id,
                now=now,
            )
        except Exception as error:
            raise Unavailable("HITL service credentials are unavailable") from error
        if (
            not isinstance(service_credential, str)
            or not service_credential.strip()
            or not correlation_id.strip()
        ):
            raise Unavailable("HITL service request context is unavailable")

        carrier: dict[str, str] = {}
        tracer = trace.get_tracer("operations-bff.hitl-approval")
        with tracer.start_as_current_span("bff.hitl-approval"):
            propagate.inject(carrier)
            headers = {
                "Authorization": f"Bearer {service_credential}",
                "X-Cap-Actor-Context": assertion,
                "X-Correlation-ID": correlation_id,
                "Accept": "application/json",
                "Cache-Control": "no-store",
            }
            if "traceparent" in carrier:
                headers["traceparent"] = carrier["traceparent"]
            try:
                response = self._http.request(
                    method,
                    f"{self._base_url}{path}",
                    params=params,
                    json=json,
                    headers=headers,
                )
            except httpx.HTTPError as error:
                raise Unavailable("HITL approval service is unavailable") from error
        if response.status_code == 404:
            raise NotFound("Approval request was not found")
        if response.status_code == 409:
            raise Conflict(
                "Approval request revision or idempotency binding conflicted"
            )
        if response.status_code in {401, 403}:
            raise PermissionDenied("HITL approval access was refused")
        if response.status_code < 200 or response.status_code >= 300:
            raise Unavailable("HITL approval service returned an error")
        try:
            body = response.json()
        except ValueError as error:
            raise Unavailable("HITL approval response is not valid JSON") from error
        if not isinstance(body, dict):
            raise Unavailable("HITL approval response is not an object")
        return body

    def _validate_page(self, body: Mapping[str, Any], query: ApprovalQuery) -> None:
        scope = body.get("scope")
        page = body.get("page")
        if (
            body.get("schema_version") != "approval-requests-page.v1"
            or body.get("actor_id") != query.actor.actor_id
            or scope != self._scope
            or body.get("status_filter")
            != ("ALL" if query.status == "COMPLETED" else query.status)
            or body.get("correlation_id") != query.correlation_id
            or not isinstance(body.get("generated_at"), str)
            or not isinstance(page, Mapping)
            or page.get("limit") != query.limit
            or not isinstance(body.get("items"), list)
            or len(body["items"]) > query.limit
        ):
            raise Unavailable("HITL returned a mismatched approval page")

    @staticmethod
    def _validate_detail(body: Mapping[str, Any], request_id: str) -> dict[str, Any]:
        if (
            body.get("schema_version") != "approval-request.v1"
            or body.get("approval_request_id") != request_id
            or type(body.get("request_revision")) is not int
            or body.get("request_revision") != 1
            or not isinstance(body.get("binding_sha256"), str)
            or len(body["binding_sha256"]) != 64
            or any(char not in "0123456789abcdef" for char in body["binding_sha256"])
            or not isinstance(body.get("binding"), Mapping)
            or not isinstance(body.get("presentation"), Mapping)
            or not isinstance(body.get("decisions"), list)
            or not isinstance(body.get("status"), str)
        ):
            raise Unavailable("HITL returned an invalid approval detail")
        binding = body["binding"]
        expires_at = binding.get("expires_at")
        if not isinstance(expires_at, str) or not expires_at.strip():
            raise Unavailable("HITL approval expiry is unavailable")
        return {**body, "expires_at": expires_at}

    @staticmethod
    def _summary(item: Any) -> dict[str, Any]:
        if not isinstance(item, Mapping):
            raise Unavailable("HITL returned an invalid approval summary")
        binding = item.get("binding")
        if not isinstance(binding, Mapping):
            raise Unavailable("HITL returned an incomplete approval binding")
        if any(key not in binding for key in BFF_BINDING_FIELDS):
            raise Unavailable("HITL returned an incomplete approval binding")
        return {
            "approval_request_id": item.get("approval_request_id"),
            "request_revision": item.get("request_revision"),
            "binding_sha256": item.get("binding_sha256"),
            "status": item.get("status"),
            "requester_id": item.get("requester_id"),
            "created_at": item.get("created_at"),
            "expires_at": item.get("expires_at", binding.get("expires_at")),
            "binding": {key: binding[key] for key in BFF_BINDING_FIELDS},
        }

    @staticmethod
    def _audit_record(item: Any) -> dict[str, Any]:
        if (
            not isinstance(item, Mapping)
            or item.get("schema_version") != "approval-decision.v1"
            or item.get("decision")
            not in {"APPROVED", "REJECTED", "CHANGES_REQUESTED", "REQUEST_ALTERNATIVE"}
            or not isinstance(item.get("decision_id"), str)
            or not isinstance(item.get("approver_id"), str)
            or not isinstance(item.get("approver_role"), str)
            or not isinstance(item.get("decided_at"), str)
            or not isinstance(item.get("binding_sha256"), str)
            or not isinstance(item.get("reason"), str)
            or not item["reason"].strip()
        ):
            raise Unavailable("HITL returned an invalid approval audit record")
        record = {
            "record_id": item["decision_id"],
            "decision": item["decision"],
            "actor_id": item["approver_id"],
            "actor_type": "HUMAN",
            "role": item["approver_role"],
            "recorded_at": item["decided_at"],
            "binding_sha256": item["binding_sha256"],
            "reason": item.get("reason"),
        }
        return record

    @staticmethod
    def _assert_current_binding(
        detail: Mapping[str, Any], decision: ApprovalDecision
    ) -> None:
        binding = detail["binding"]
        authority = binding.get("authority")
        try:
            expires_at = datetime.fromisoformat(
                str(binding["expires_at"]).replace("Z", "+00:00")
            )
        except (KeyError, ValueError) as error:
            raise Unavailable("HITL approval expiry is invalid") from error
        if expires_at.tzinfo is None:
            raise Unavailable("HITL approval expiry is not timezone-aware")
        if (
            detail.get("request_revision") != decision.request_revision
            or detail.get("binding_sha256") != decision.binding_sha256
            or binding.get("expected_revision") != decision.expected_revision
            or binding.get("policy_version") != decision.policy_version
            or not isinstance(authority, Mapping)
            or authority.get("policy_version") != decision.policy_version
            or detail.get("status") != "PENDING"
            or expires_at.astimezone(UTC) <= decision.decided_at
        ):
            raise Conflict(
                "Approval request is stale, expired or has a different binding"
            )
