"""Fail-closed HTTP adapter for Core ScheduleActivationFactsPort."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx
import psycopg
from cap_authority_policy import (
    AuthorityLevel,
    AuthorityPolicy,
    Decision,
    EvaluationContext,
    WorldType,
)
from cap_authority_policy.policy import PolicyArtifactError
from cap_service_auth import CredentialError
from manufacturing_core.schedule_activation import (
    ActivateScheduleRequest,
    BoundHumanApproval,
    CurrentScheduleSource,
    IndependentValidation,
    ScheduleActivationFactsPort,
    ScheduleActivationPolicyFact,
)
from psycopg.rows import DictRow

from .service_auth import (
    ServiceAuthConfigError,
    TokenProvider,
    core_schedule_activation_facts_credentials,
)


class ScheduleActivationFactsUnavailable(RuntimeError):
    """Raised when Scheduler, Validator, HITL, or source facts are unavailable."""


def _parse_utc(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ScheduleActivationFactsUnavailable(f"missing timestamp: {field}")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ScheduleActivationFactsUnavailable(f"invalid timestamp: {field}") from exc


def _str_field(body: Mapping[str, Any], key: str) -> str:
    value = body.get(key)
    return value if isinstance(value, str) else ""


class HttpScheduleActivationFactsPort(ScheduleActivationFactsPort):
    """Server-side HTTP+DB facts adapter for accept_schedule_activation."""

    def __init__(
        self,
        *,
        connection: psycopg.Connection[DictRow],
        request: ActivateScheduleRequest,
        scheduler_url: str,
        validator_url: str,
        hitl_url: str,
        scheduler_credentials: TokenProvider,
        validator_credentials: TokenProvider,
        approval_credentials: TokenProvider,
        authority_policy: AuthorityPolicy | None = None,
        source_reader: Callable[
            [psycopg.Connection[DictRow], str], CurrentScheduleSource | None
        ]
        | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._connection = connection
        self._request = request
        self._scheduler_url = scheduler_url.rstrip("/")
        self._validator_url = validator_url.rstrip("/")
        self._hitl_url = hitl_url.rstrip("/")
        self._scheduler_credentials = scheduler_credentials
        self._validator_credentials = validator_credentials
        self._approval_credentials = approval_credentials
        self._authority_policy = authority_policy
        self._source_reader = source_reader
        self._timeout = timeout_seconds

    def current_source(self, world_id: str) -> CurrentScheduleSource | None:
        if self._source_reader is not None:
            return self._source_reader(self._connection, world_id)
        body = self._get_json(
            f"{self._scheduler_url}/internal/v1/schedule-sources/{quote(world_id, safe='')}",
            credentials=self._scheduler_credentials,
            source_name="scheduler-service",
            params={
                "run_id": self._request.run_id,
                "branch_id": self._request.branch_id,
            },
        )
        if body is None:
            return None
        return CurrentScheduleSource(
            world_id=str(body.get("world_id", "")),
            world_kind=str(body.get("world_kind", "")),
            run_id=str(body.get("run_id", "")),
            branch_id=str(body.get("branch_id", "")),
            source_revision=str(body.get("source_revision", "")),
            source_digest=str(body.get("source_digest", "")),
        )

    def validation(self, evidence_id: str) -> IndependentValidation | None:
        body = self._get_json(
            f"{self._validator_url}/internal/v1/schedule-validation-evidence/{quote(evidence_id, safe='')}",
            credentials=self._validator_credentials,
            source_name="schedule-validator",
            params={
                "world_id": self._request.world_id,
                "run_id": self._request.run_id,
                "branch_id": self._request.branch_id,
            },
        )
        if body is None:
            return None
        return IndependentValidation(
            evidence_id=str(body.get("evidence_id", "")),
            evidence_digest=str(body.get("evidence_digest", "")),
            validator_id=str(body.get("validator_id", "")),
            status=str(body.get("status", "")),
            proposal_id=str(body.get("proposal_id", "")),
            schedule_id=str(body.get("schedule_id", "")),
            schedule_revision=str(body.get("schedule_revision", "")),
            world_id=str(body.get("world_id", "")),
            run_id=str(body.get("run_id", "")),
            branch_id=str(body.get("branch_id", "")),
            source_revision=str(body.get("source_revision", "")),
            source_digest=str(body.get("source_digest", "")),
            checked_at=_parse_utc(body.get("checked_at"), "checked_at"),
        )

    def approval(self, approval_id: str) -> BoundHumanApproval | None:
        body = self._get_json(
            f"{self._hitl_url}/internal/v1/schedule-approval-decision-facts/{quote(approval_id, safe='')}",
            credentials=self._approval_credentials,
            source_name="hitl-approval",
            params={
                "expires_at": self._request.expires_at.isoformat(),
                "proposal_id": self._request.proposal_id,
                "proposal_revision": self._request.schedule_revision,
                "schedule_id": self._request.schedule_id,
                "schedule_revision": self._request.schedule_revision,
                "world_id": self._request.world_id,
                "run_id": self._request.run_id,
                "branch_id": self._request.branch_id,
                "policy_revision": self._request.policy_revision,
            },
        )
        if body is None:
            return None
        approver_role = body.get("approver_role")
        if not isinstance(approver_role, str) or not approver_role.strip():
            raise ScheduleActivationFactsUnavailable(
                "hitl-approval approver_role malformed"
            )
        status = body.get("status")
        if not isinstance(status, str) or status not in {
            "APPROVED",
            "PENDING",
            "REJECTED",
            "REVOKED",
        }:
            raise ScheduleActivationFactsUnavailable("hitl-approval status invalid")
        return BoundHumanApproval(
            approval_id=_str_field(body, "approval_id"),
            approver_id=_str_field(body, "approver_id"),
            proposer_id=_str_field(body, "requester_id"),
            authenticated=body.get("authenticated") is True,
            human=body.get("human") is True,
            roles=frozenset({approver_role}),
            proposal_id=_str_field(body, "proposal_id"),
            schedule_id=_str_field(body, "schedule_id"),
            schedule_revision=_str_field(body, "schedule_revision"),
            world_id=_str_field(body, "world_id"),
            policy_revision=_str_field(body, "policy_revision"),
            approved_at=_parse_utc(body.get("approved_at"), "approved_at"),
            expires_at=_parse_utc(body.get("expires_at"), "expires_at"),
            revoked=status != "APPROVED",
        )

    def policy(self, proposal_id: str) -> ScheduleActivationPolicyFact | None:
        del proposal_id
        policy = self._authority_policy
        if policy is None:
            try:
                policy = AuthorityPolicy.load_default()
            except (PolicyArtifactError, OSError, ValueError) as exc:
                raise ScheduleActivationFactsUnavailable(
                    "authority policy unavailable"
                ) from exc
        result = policy.evaluate(
            EvaluationContext(
                action_id="ActivateSchedule",
                action_version=1,
                policy_version=self._request.policy_revision,
                world_id=self._request.world_id,
                world_type=WorldType.PRIMARY,
                variant=None,
                scope_bounded=True,
                validation_deterministic=True,
                state_fresh=True,
                preconditions_explicit=True,
                impact_acceptable=True,
                policy_preapproved=True,
                auditable=True,
                trigger_fact_verified=True,
            )
        )
        return ScheduleActivationPolicyFact(
            action=result.action_id or "",
            decision=result.decision.value,
            revision=result.policy_version,
            human_approval_required=(
                result.authority_level == AuthorityLevel.L3
                and result.decision == Decision.HUMAN_REQUIRED
            ),
        )

    def _get_json(
        self,
        url: str,
        *,
        credentials: TokenProvider,
        source_name: str,
        params: Mapping[str, str],
    ) -> Mapping[str, Any] | None:
        try:
            token = credentials.token()
        except CredentialError as exc:
            raise ScheduleActivationFactsUnavailable(
                f"{source_name} credentials unavailable"
            ) from exc
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.get(
                    url,
                    params=dict(params),
                    headers={"Authorization": f"Bearer {token}"},
                )
        except httpx.HTTPError as exc:
            raise ScheduleActivationFactsUnavailable(
                f"{source_name} unreachable"
            ) from exc
        if response.status_code == 404:
            return None
        if response.status_code >= 500 or response.status_code in {401, 403, 422}:
            raise ScheduleActivationFactsUnavailable(
                f"{source_name} returned {response.status_code}"
            )
        if response.status_code < 200 or response.status_code >= 300:
            raise ScheduleActivationFactsUnavailable(
                f"{source_name} error {response.status_code}"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise ScheduleActivationFactsUnavailable(
                f"{source_name} returned invalid JSON"
            ) from exc
        if not isinstance(body, Mapping):
            raise ScheduleActivationFactsUnavailable(
                f"{source_name} returned malformed payload"
            )
        return body


def build_schedule_activation_facts_factory(
    environ: Mapping[str, str] = os.environ,
) -> (
    Callable[
        [psycopg.Connection[DictRow], ActivateScheduleRequest],
        ScheduleActivationFactsPort,
    ]
    | None
):
    """Build a fail-closed ScheduleActivationFactsPort factory when all upstream URLs are configured."""
    scheduler_url = environ.get("CAP_SCHEDULE_ACTIVATION_SCHEDULER_URL", "").strip()
    validator_url = environ.get("CAP_SCHEDULE_ACTIVATION_VALIDATOR_URL", "").strip()
    hitl_url = environ.get("CAP_SCHEDULE_ACTIVATION_HITL_URL", "").strip()
    if not (scheduler_url and validator_url and hitl_url):
        return None
    try:
        sched_creds, val_creds, app_creds = core_schedule_activation_facts_credentials(
            environ
        )
        authority_policy = AuthorityPolicy.load_default()
    except (ServiceAuthConfigError, PolicyArtifactError, OSError, ValueError):
        return None

    def _factory(
        connection: psycopg.Connection[DictRow], request: ActivateScheduleRequest
    ) -> ScheduleActivationFactsPort:
        return HttpScheduleActivationFactsPort(
            connection=connection,
            request=request,
            scheduler_url=scheduler_url,
            validator_url=validator_url,
            hitl_url=hitl_url,
            scheduler_credentials=sched_creds,
            validator_credentials=val_creds,
            approval_credentials=app_creds,
            authority_policy=authority_policy,
        )

    return _factory
