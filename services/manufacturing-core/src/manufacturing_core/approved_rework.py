"""Core command boundary for ExecuteApprovedReworkDirective.v1.

The HITL request/result/receipt wire shapes are pinned to WP-HITL-005 PR #377,
head 792264f388b5c6b7758337c9dbfecf13ae42278b. This module intentionally
contains a transport port rather than importing the unmerged producer package.
Verification and consumption are separate remote facts; only Core's committed
command outcome and genealogy row represent Core acceptance.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from typing import Annotated, Literal, Protocol, Self, cast

import psycopg
from psycopg.rows import DictRow
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from manufacturing_core.command_persistence import PostgresCommandLedger
from manufacturing_core.commands import (
    CommandOutcome,
    CommandRejected,
    CommandType,
    OutcomeStatus,
    TypedOperationalCommand,
)
from manufacturing_core.enforcement import authorize
from manufacturing_core.observability import record_transition_rejection
from manufacturing_core.rework import ReworkCommandRecord
from manufacturing_core.rework_repository import ReworkHistoryRepository

Identity = Annotated[str, StringConstraints(strict=True, pattern=r"^\S+$")]
WireIdentity = Annotated[str, StringConstraints(strict=True, min_length=1)]
Sha256 = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]


class ReworkAuthorityBindingV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    risk_class: WireIdentity
    policy_id: WireIdentity
    policy_version: WireIdentity
    action_id: Literal["ExecuteApprovedReworkDirective"]
    action_version: Literal[1]
    variant: WireIdentity | None
    authority_level: WireIdentity
    decision: Literal["HUMAN_REQUIRED", "DUAL_APPROVAL_REQUIRED"]
    reason_code: WireIdentity
    hard_human_required: Literal[True]
    dual_approval_required: bool
    required_approver_roles: tuple[WireIdentity, ...] = Field(min_length=1)
    required_approval_count: int = Field(ge=1)

    @model_validator(mode="after")
    def valid_quorum(self) -> Self:
        if len(set(self.required_approver_roles)) != len(self.required_approver_roles):
            raise ValueError("required approver roles must be unique")
        if (self.decision == "DUAL_APPROVAL_REQUIRED") != (self.dual_approval_required):
            raise ValueError("dual approval decision and flag must agree")
        if self.dual_approval_required and (
            self.required_approval_count < 2
            or self.required_approval_count != len(self.required_approver_roles)
        ):
            raise ValueError("dual approval requires distinct role slots")
        return self


class ReworkTargetScopeV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target_id: WireIdentity
    lot_id: WireIdentity | None = None
    component_id: WireIdentity | None = None


class ReworkApprovalBindingV1(BaseModel):
    """Exact binding fields published by HITL request schema v1."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action_type: Literal["ExecuteApprovedReworkDirective.v1"]
    directive_id: WireIdentity
    directive_revision: WireIdentity
    action_proposal_id: WireIdentity
    proposal_revision: WireIdentity
    recovery_plan_id: WireIdentity | None
    recovery_plan_content_digest: WireIdentity | None
    schedule_candidate_id: WireIdentity | None
    target: WireIdentity
    world_id: WireIdentity
    base_revision: WireIdentity
    decision_context_version: WireIdentity
    authority: ReworkAuthorityBindingV1
    target_scope: ReworkTargetScopeV1
    expected_revision: WireIdentity
    policy_version: WireIdentity
    # Keep the original wire string: re-serializing a parsed timestamp could
    # change the exact approval-binding digest (for example Z vs +00:00).
    expires_at: Annotated[str, StringConstraints(strict=True, min_length=1)]
    idempotency_key: WireIdentity
    route_visit_id: WireIdentity
    operation_id: WireIdentity
    requested_by: WireIdentity

    @model_validator(mode="after")
    def exact_core_binding(self) -> Self:
        if self.base_revision != self.expected_revision:
            raise ValueError("base_revision must equal expected_revision")
        if self.policy_version != self.authority.policy_version:
            raise ValueError("policy_version differs from authority binding")
        if self.target != self.target_scope.target_id:
            raise ValueError("target differs from target_scope.target_id")
        if self.target_scope.component_id is None or self.target_scope.lot_id is None:
            raise ValueError(
                "rework command requires both lot and serialized component scope"
            )
        if (self.recovery_plan_id is None) != (
            self.recovery_plan_content_digest is None
        ):
            raise ValueError("plan identity and digest must both be set or null")
        try:
            expiry = datetime.fromisoformat(self.expires_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("expires_at must be an ISO-8601 timestamp") from exc
        if expiry.tzinfo is None or expiry.utcoffset() is None:
            raise ValueError("expires_at must include a timezone")
        return self


class ExecuteApprovedReworkDirectiveRequestV1(TypedOperationalCommand):
    """External Core command contract; service identity is supplied by auth."""

    command_type: Literal[CommandType.EXECUTE_APPROVED_REWORK_DIRECTIVE] = (  # type: ignore[reportIncompatibleVariableOverride]
        CommandType.EXECUTE_APPROVED_REWORK_DIRECTIVE
    )
    approval_request_id: Identity
    binding: ReworkApprovalBindingV1

    @model_validator(mode="after")
    def exact_envelope_binding(self) -> Self:
        if self.idempotency_key != self.binding.idempotency_key:
            raise ValueError("command and approval idempotency keys differ")
        if self.world_id != self.binding.world_id:
            raise ValueError("command and approval WorldID differ")
        if self.expected.expected_revision != self.binding.expected_revision:
            raise ValueError("command expected revision differs from approval binding")
        if (
            self.target.entity_type != "SerializedComponent"
            or self.target.entity_id != self.binding.target_scope.component_id
        ):
            raise ValueError("command target differs from approved component scope")
        return self

    def trusted_command(self, authenticated_consumer_id: str) -> CoreReworkCommandV1:
        component_id = self.binding.target_scope.component_id
        if component_id is None:  # guarded by exact_core_binding
            raise ValueError("rework target scope has no serialized component")
        return CoreReworkCommandV1(
            command_type=CommandType.EXECUTE_APPROVED_REWORK_DIRECTIVE,
            command_version=1,
            command_id=self.command_id,
            idempotency_key=self.idempotency_key,
            world_id=self.world_id,
            correlation_id=self.correlation_id,
            causation_id=self.causation_id,
            target=self.target,
            expected=self.expected,
            approval_request_id=self.approval_request_id,
            binding=self.binding,
            authenticated_consumer_id=authenticated_consumer_id,
        )


class CoreReworkCommandV1(TypedOperationalCommand):
    """Internal validated command; consumer identity is trusted auth context."""

    command_type: Literal[CommandType.EXECUTE_APPROVED_REWORK_DIRECTIVE] = (  # type: ignore[reportIncompatibleVariableOverride]
        CommandType.EXECUTE_APPROVED_REWORK_DIRECTIVE
    )
    approval_request_id: Identity
    binding: ReworkApprovalBindingV1
    authenticated_consumer_id: Identity

    def fingerprint(self) -> str:
        encoded = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class ApprovalVerificationRequestV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["approval-verification-request.v1"]
    approval_request_id: WireIdentity
    authenticated_consumer_id: WireIdentity
    binding: ReworkApprovalBindingV1


class ApprovalVerificationResultV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["approval-verification-result.v1"]
    approval_request_id: WireIdentity
    approval_record_ids: tuple[WireIdentity, ...] = Field(min_length=1)
    binding_sha256: Sha256
    authenticated_consumer_id: WireIdentity
    approver_ids: tuple[WireIdentity, ...] = Field(min_length=1)
    policy_version: WireIdentity
    expires_at: AwareDatetime
    verified_at: AwareDatetime

    @model_validator(mode="after")
    def distinct_records_and_approvers(self) -> Self:
        if len(set(self.approval_record_ids)) != len(self.approval_record_ids):
            raise ValueError("approval record IDs must be unique")
        if len(set(self.approver_ids)) != len(self.approver_ids):
            raise ValueError("approver IDs must be distinct")
        return self


class ApprovalConsumptionReceiptV1(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["approval-consumption-receipt.v1"]
    consumption_id: WireIdentity
    approval_request_id: WireIdentity
    approval_record_ids: tuple[WireIdentity, ...] = Field(min_length=1)
    idempotency_key: WireIdentity
    binding_sha256: Sha256
    authenticated_consumer_id: WireIdentity
    expires_at: AwareDatetime
    consumed_at: AwareDatetime

    @model_validator(mode="after")
    def distinct_records(self) -> Self:
        if len(set(self.approval_record_ids)) != len(self.approval_record_ids):
            raise ValueError("approval record IDs must be unique")
        return self


class ApprovalVerifierTransport(Protocol):
    """Transport implementing the PR #377 versioned request/result/receipt API."""

    def verify(
        self, request: ApprovalVerificationRequestV1
    ) -> ApprovalVerificationResultV1 | Mapping[str, object]: ...

    def consume(
        self, request: ApprovalVerificationRequestV1
    ) -> ApprovalConsumptionReceiptV1 | Mapping[str, object]: ...


def approval_binding_sha256(binding: ReworkApprovalBindingV1) -> str:
    """PR #377 RevisionBindingSnapshot canonical JSON digest algorithm."""
    canonical = json.dumps(
        binding.model_dump(mode="json"),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _parse_expiry(binding: ReworkApprovalBindingV1) -> datetime:
    return datetime.fromisoformat(binding.expires_at.replace("Z", "+00:00"))


class CoreReworkCommandService:
    """Verify/consume remotely; reserve and append genealogy in one Core tx."""

    def __init__(self, connection: object) -> None:
        self.connection = cast(psycopg.Connection[DictRow], connection)
        self.ledger = PostgresCommandLedger(self.connection)
        self.history = ReworkHistoryRepository(self.connection)

    def execute_approved_rework_directive(
        self,
        permissions: Collection[str] | None,
        request: ExecuteApprovedReworkDirectiveRequestV1,
        *,
        authenticated_actor_id: str,
        authenticated_consumer_id: str,
        verifier: ApprovalVerifierTransport,
        expected_world_id: str,
        now: datetime | None = None,
    ) -> CommandOutcome:
        """Accept a protected rework command; never claim physical execution.

        HITL verification and consumption happen outside Core's transaction.
        Core independently rechecks target and route under row locks and commits
        its own idempotency outcome with an append-only rework-command genealogy
        record. A receipt alone never produces an ACCEPTED Core outcome.
        """
        authorize(permissions, "ExecuteApprovedReworkDirective")
        instant = now or datetime.now(UTC)
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("now must include a timezone")
        if request.world_id != expected_world_id:
            raise CommandRejected(
                "WORLD_MISMATCH", "command WorldID is not trusted scope"
            )
        if authenticated_actor_id != request.binding.requested_by:
            raise CommandRejected(
                "ACTOR_BINDING_MISMATCH",
                "authenticated actor differs from the approved requester",
            )
        if not authenticated_actor_id.strip():
            raise ValueError("trusted authenticated actor identity is required")
        if not authenticated_consumer_id.strip():
            raise ValueError("trusted authenticated consumer identity is required")
        command = request.trusted_command(authenticated_consumer_id)
        component_id = command.binding.target_scope.component_id
        lot_id = command.binding.target_scope.lot_id
        if component_id is None or lot_id is None:  # guarded by request validation
            raise ValueError("rework target scope requires lot and component IDs")

        # Core replay lookup precedes expiry and HITL calls. A retry after expiry
        # can only return a previously committed Core outcome under the same key.
        if self.ledger.get_by_idempotency(command.idempotency_key) is not None:
            return self.ledger.accept(
                command,
                current_revision=None,
                expected_world_id=expected_world_id,
            )

        try:
            current_revision, route_id, route_revision = (
                self.history.validate_approved_rework(
                    command.binding,
                    expected_world_id=expected_world_id,
                )
            )
        except CommandRejected as error:
            return self._record_rejection(command, error, expected_world_id)

        expiry = _parse_expiry(command.binding)
        if instant >= expiry:
            return self._record_rejection(
                command,
                CommandRejected(
                    "APPROVAL_EXPIRED", "first execution is past approval expiry"
                ),
                expected_world_id,
                current_revision=current_revision,
                now=instant,
            )

        verifier_request = ApprovalVerificationRequestV1(
            schema_version="approval-verification-request.v1",
            approval_request_id=command.approval_request_id,
            authenticated_consumer_id=command.authenticated_consumer_id,
            binding=command.binding,
        )
        digest = approval_binding_sha256(command.binding)
        verification = ApprovalVerificationResultV1.model_validate(
            verifier.verify(verifier_request)
        )
        verification_checked_at = now or datetime.now(UTC)
        if (
            verification.approval_request_id != command.approval_request_id
            or verification.authenticated_consumer_id
            != command.authenticated_consumer_id
            or verification.binding_sha256 != digest
            or verification.policy_version != command.binding.policy_version
            or verification.expires_at != expiry
            or verification.verified_at > verification_checked_at
            or verification.verified_at >= expiry
            or len(verification.approver_ids)
            < command.binding.authority.required_approval_count
            or command.binding.requested_by in verification.approver_ids
        ):
            return self._record_rejection(
                command,
                CommandRejected(
                    "APPROVAL_BINDING_MISMATCH",
                    "HITL verification result does not match the exact request",
                ),
                expected_world_id,
                current_revision=current_revision,
                now=instant,
            )

        receipt = ApprovalConsumptionReceiptV1.model_validate(
            verifier.consume(verifier_request)
        )
        receipt_checked_at = now or datetime.now(UTC)
        if (
            receipt.approval_request_id != command.approval_request_id
            or receipt.approval_record_ids != verification.approval_record_ids
            or receipt.idempotency_key != command.idempotency_key
            or receipt.binding_sha256 != digest
            or receipt.authenticated_consumer_id != command.authenticated_consumer_id
            or receipt.expires_at != expiry
            or receipt.consumed_at > receipt_checked_at
        ):
            return self._record_rejection(
                command,
                CommandRejected(
                    "APPROVAL_RECEIPT_MISMATCH",
                    "HITL consumption receipt does not match verification",
                ),
                expected_world_id,
                current_revision=current_revision,
                now=instant,
            )
        # A replayed receipt is not execution proof. If there is no committed
        # Core outcome, expiry still prohibits starting the first execution.
        if receipt_checked_at >= receipt.expires_at:
            return self._record_rejection(
                command,
                CommandRejected(
                    "APPROVAL_EXPIRED", "first execution is past approval expiry"
                ),
                expected_world_id,
                current_revision=current_revision,
                now=receipt_checked_at,
            )

        genealogy = ReworkCommandRecord(
            command_id=str(command.command_id),
            idempotency_key=command.idempotency_key,
            approval_request_id=command.approval_request_id,
            approval_binding=command.binding.model_dump(mode="json"),
            approval_record_ids=verification.approval_record_ids,
            approver_ids=verification.approver_ids,
            authenticated_consumer_id=command.authenticated_consumer_id,
            binding_sha256=digest,
            consumption_id=receipt.consumption_id,
            directive_id=command.binding.directive_id,
            directive_revision=command.binding.directive_revision,
            proposal_id=command.binding.action_proposal_id,
            proposal_revision=command.binding.proposal_revision,
            component_id=component_id,
            lot_id=lot_id,
            target_revision=command.binding.expected_revision,
            world_id=command.world_id,
            policy_version=command.binding.policy_version,
            expires_at=receipt.expires_at,
            route_id=route_id,
            route_revision=route_revision,
            route_visit_id=command.binding.route_visit_id,
            operation_id=command.binding.operation_id,
            requested_by=command.binding.requested_by,
            consumed_at=receipt.consumed_at,
            accepted_at=receipt_checked_at,
        )

        def mutate() -> None:
            self.history.append_approved_rework(
                command.binding,
                genealogy,
                expected_world_id=expected_world_id,
            )

        return self.ledger.accept(
            command,
            current_revision=current_revision,
            mutate=mutate,
            now=receipt_checked_at,
            expected_world_id=expected_world_id,
        )

    def _record_rejection(
        self,
        command: CoreReworkCommandV1,
        error: CommandRejected,
        expected_world_id: str,
        *,
        current_revision: str | None = None,
        now: datetime | None = None,
    ) -> CommandOutcome:
        if current_revision is None:
            component_id = command.binding.target_scope.component_id
            lot_id = command.binding.target_scope.lot_id
            if component_id is None or lot_id is None:
                raise ValueError("rework target scope requires lot and component IDs")
            current_revision = self.history.current_component_revision(
                component_id,
                lot_id,
            )

        def reject() -> None:
            raise error

        outcome = self.ledger.accept(
            command,
            current_revision=current_revision,
            mutate=reject,
            now=now,
            expected_world_id=expected_world_id,
        )
        if outcome.status is OutcomeStatus.REJECTED and outcome.error_code:
            record_transition_rejection(
                command.correlation_id,
                str(command.command_id),
                "command.ExecuteApprovedReworkDirective",
                outcome.error_code,
            )
        return outcome


def approval_verification_payload(
    request: ApprovalVerificationRequestV1,
) -> dict[str, object]:
    """Return the exact v1 JSON payload for a transport adapter."""
    return cast(dict[str, object], request.model_dump(mode="json"))
