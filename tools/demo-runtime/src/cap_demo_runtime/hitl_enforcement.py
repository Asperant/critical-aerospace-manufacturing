"""Fail-closed HITL approval verification and crash-safe consumption for Core commands."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol, cast

import httpx
import psycopg
from cap_service_auth import CredentialError
from manufacturing_core.command_persistence import PostgresCommandLedger
from manufacturing_core.commands import CommandOutcome, DispatchLot, PlaceLotOnHold
from manufacturing_core.transitions import CoreTransitionService, TransitionRepository
from psycopg.rows import DictRow

from .service_auth import CORE_APPROVAL_CLIENT_ID, TokenProvider


class HitlRejectedError(RuntimeError):
    """Raised when HITL approval is missing, expired, mismatched, self-approved, or replayed."""

    def __init__(self, detail: str, *, status_code: int = 403) -> None:
        super().__init__(detail)
        self.status_code = status_code


class HitlUnavailableError(RuntimeError):
    """Raised when the HITL service or its credentials are unavailable (fail closed)."""


class HitlApprovalVerifierProtocol(Protocol):
    """Transport port for HITL v2 approval verification and consumption."""

    def verify(
        self, *, approval_request_id: str, binding: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...

    def consume(
        self, *, approval_request_id: str, binding: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...


def canonical_binding_sha256(binding: Mapping[str, Any]) -> str:
    """Compute the canonical SHA-256 digest matching cap_approval_audit."""
    encoded = json.dumps(
        binding,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class HttpHitlApprovalVerifier:
    """HTTP client for hitl-approval /internal/v2/approval-verifications and consumptions."""

    def __init__(
        self,
        *,
        base_url: str,
        verify_credentials: TokenProvider,
        consume_credentials: TokenProvider,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._verify_credentials = verify_credentials
        self._consume_credentials = consume_credentials
        self._timeout = timeout_seconds

    def verify(
        self, *, approval_request_id: str, binding: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        return self._post(
            "/internal/v2/approval-verifications",
            approval_request_id=approval_request_id,
            binding=binding,
            credentials=self._verify_credentials,
        )

    def consume(
        self, *, approval_request_id: str, binding: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        return self._post(
            "/internal/v2/approval-consumptions",
            approval_request_id=approval_request_id,
            binding=binding,
            credentials=self._consume_credentials,
        )

    def _post(
        self,
        path: str,
        *,
        approval_request_id: str,
        binding: Mapping[str, Any],
        credentials: TokenProvider,
    ) -> Mapping[str, Any]:
        try:
            token = credentials.token()
        except CredentialError as exc:
            raise HitlUnavailableError("HITL service credentials unavailable") from exc
        payload = {
            "schema_version": "approval-verification-request.v2",
            "approval_request_id": approval_request_id,
            "binding": dict(binding),
        }
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(
                    f"{self._base_url}{path}",
                    json=payload,
                    headers={"Authorization": f"Bearer {token}"},
                )
        except httpx.HTTPError as exc:
            raise HitlUnavailableError("HITL approval service unreachable") from exc
        if response.status_code >= 500 or response.status_code in {401, 404}:
            raise HitlUnavailableError(
                f"HITL approval service unavailable ({response.status_code})"
            )
        if response.status_code in {403, 409, 422}:
            raise HitlRejectedError("HITL approval rejected", status_code=403)
        if response.status_code < 200 or response.status_code >= 300:
            raise HitlUnavailableError(
                f"HITL approval service error ({response.status_code})"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise HitlUnavailableError("HITL approval returned invalid JSON") from exc
        if not isinstance(body, Mapping):
            raise HitlUnavailableError("HITL approval returned malformed payload")
        return body


_REQUIRED_BINDING_KEYS = frozenset(
    {
        "action_type",
        "directive_id",
        "directive_revision",
        "action_proposal_id",
        "proposal_revision",
        "recovery_plan_id",
        "recovery_plan_content_digest",
        "schedule_candidate_id",
        "target",
        "target_scope",
        "target_revision",
        "world_id",
        "run_id",
        "branch_id",
        "base_revision",
        "expected_revision",
        "decision_context_version",
        "authority",
        "policy_version",
        "expires_at",
        "idempotency_key",
        "route_visit_id",
        "operation_id",
        "requested_by",
    }
)


def validate_command_binding(
    command: PlaceLotOnHold | DispatchLot,
    *,
    approval_request_id: str,
    binding: Mapping[str, Any],
    expected_world_id: str,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """Verify the approval binding structure, expiry, and exact correspondence with the command."""
    if not isinstance(approval_request_id, str) or not approval_request_id.strip():
        raise HitlRejectedError("HITL approval_request_id is required")
    if not isinstance(binding, Mapping):
        raise HitlRejectedError("HITL approval binding must be an object")
    if set(binding.keys()) != _REQUIRED_BINDING_KEYS:
        raise HitlRejectedError("HITL approval binding fields do not match contract")
    if (
        binding.get("world_id") != expected_world_id
        or binding.get("world_id") != command.world_id
    ):
        raise HitlRejectedError("HITL approval world_id mismatch")
    if binding.get("target") != command.target.entity_id:
        raise HitlRejectedError("HITL approval target mismatch")
    target_scope = binding.get("target_scope")
    if not isinstance(target_scope, Mapping) or (
        target_scope.get("lot_id") != command.target.entity_id
        and target_scope.get("target_id") != command.target.entity_id
    ):
        raise HitlRejectedError("HITL approval target_scope mismatch")
    if binding.get("expected_revision") != command.expected.expected_revision:
        raise HitlRejectedError("HITL approval expected_revision mismatch")
    if binding.get("idempotency_key") != command.idempotency_key:
        raise HitlRejectedError("HITL approval idempotency_key mismatch")
    allowed_actions = {
        command.command_type.value,
        f"{command.command_type.value}.v1",
        "ExecuteApprovedReworkDirective.v1",
    }
    if binding.get("action_type") not in allowed_actions:
        raise HitlRejectedError("HITL approval action_type mismatch")
    if (
        isinstance(command, DispatchLot)
        and binding.get("operation_id") != command.operation_id
    ):
        raise HitlRejectedError("HITL approval operation_id mismatch")

    authority = binding.get("authority")
    if not isinstance(authority, Mapping):
        raise HitlRejectedError("HITL approval authority metadata invalid")
    req_count = authority.get("required_approval_count")
    if type(req_count) is not int or req_count < 1:
        raise HitlRejectedError("HITL approval required_approval_count invalid")

    try:
        expires_at = datetime.fromisoformat(cast(str, binding.get("expires_at")))
    except (TypeError, ValueError) as exc:
        raise HitlRejectedError("HITL approval expires_at invalid") from exc
    instant = now or datetime.now(UTC)
    if expires_at.tzinfo is None or instant >= expires_at:
        raise HitlRejectedError("HITL approval is expired")

    return canonical_binding_sha256(binding), expires_at


@dataclass(frozen=True)
class _IntentRecord:
    approval_request_id: str
    binding_sha256: str
    command_fingerprint: str
    status: str


def _load_intent(
    connection: psycopg.Connection[DictRow], idempotency_key: str
) -> _IntentRecord | None:
    row = connection.execute(
        "SELECT approval_request_id, binding_sha256, command_fingerprint, status "
        "FROM core.approval_execution_intent WHERE idempotency_key = %s",
        (idempotency_key,),
    ).fetchone()
    if row is None:
        return None
    return _IntentRecord(
        approval_request_id=str(row["approval_request_id"]),
        binding_sha256=str(row["binding_sha256"]),
        command_fingerprint=str(row["command_fingerprint"]),
        status=str(row["status"]),
    )


def _record_consuming_intent(
    connection: psycopg.Connection[DictRow],
    *,
    idempotency_key: str,
    approval_request_id: str,
    binding_sha256: str,
    command_fingerprint: str,
) -> None:
    connection.execute(
        "INSERT INTO core.approval_execution_intent "
        "(idempotency_key, approval_request_id, binding_sha256, command_fingerprint, status) "
        "VALUES (%s, %s, %s, %s, 'CONSUMING') "
        "ON CONFLICT (idempotency_key) DO NOTHING",
        (idempotency_key, approval_request_id, binding_sha256, command_fingerprint),
    )


def _mark_intent_committed(
    connection: psycopg.Connection[DictRow], idempotency_key: str
) -> None:
    connection.execute(
        "UPDATE core.approval_execution_intent "
        "SET status = 'COMMITTED', updated_at = now() "
        "WHERE idempotency_key = %s",
        (idempotency_key,),
    )


def _validate_verification_response(
    verification: Mapping[str, Any],
    *,
    approval_request_id: str,
    binding_sha256: str,
    binding: Mapping[str, Any],
    expires_at: datetime,
    consumer_id: str,
    now: datetime,
) -> tuple[str, ...]:
    if (
        verification.get("schema_version") != "approval-verification-result.v2"
        or verification.get("approval_request_id") != approval_request_id
        or verification.get("authenticated_consumer_id") != consumer_id
        or verification.get("binding_sha256") != binding_sha256
        or verification.get("policy_version") != binding.get("policy_version")
        or verification.get("world_id") != binding.get("world_id")
    ):
        raise HitlRejectedError("HITL verification result binding mismatch")
    try:
        verified_expires = datetime.fromisoformat(
            cast(str, verification.get("expires_at"))
        )
        verified_at = datetime.fromisoformat(cast(str, verification.get("verified_at")))
    except (TypeError, ValueError) as exc:
        raise HitlRejectedError("HITL verification timestamps invalid") from exc
    if verified_expires != expires_at or verified_at >= expires_at or verified_at > now:
        raise HitlRejectedError("HITL verification expiry or timestamp mismatch")

    approver_ids = verification.get("approver_ids")
    record_ids = verification.get("approval_record_ids")
    required_count = cast(
        int, cast(Mapping[str, Any], binding["authority"])["required_approval_count"]
    )
    if (
        not isinstance(approver_ids, list)
        or not isinstance(record_ids, list)
        or len(approver_ids) < required_count
        or not record_ids
        or binding.get("requested_by") in approver_ids
    ):
        raise HitlRejectedError(
            "HITL verification quorum or self-approval check failed"
        )
    return tuple(str(item) for item in record_ids)


def _validate_consumption_receipt(
    receipt: Mapping[str, Any],
    *,
    approval_request_id: str,
    binding_sha256: str,
    idempotency_key: str,
    expires_at: datetime,
    consumer_id: str,
    expected_record_ids: tuple[str, ...] | None,
    now: datetime,
) -> None:
    if (
        receipt.get("schema_version") != "approval-consumption-receipt.v1"
        or receipt.get("approval_request_id") != approval_request_id
        or receipt.get("binding_sha256") != binding_sha256
        or receipt.get("idempotency_key") != idempotency_key
        or receipt.get("authenticated_consumer_id") != consumer_id
    ):
        raise HitlRejectedError("HITL consumption receipt mismatch")
    if expected_record_ids is not None:
        got_records = receipt.get("approval_record_ids")
        if (
            not isinstance(got_records, list)
            or tuple(str(x) for x in got_records) != expected_record_ids
        ):
            raise HitlRejectedError("HITL consumption approval_record_ids mismatch")
    try:
        receipt_expires = datetime.fromisoformat(cast(str, receipt.get("expires_at")))
    except (TypeError, ValueError) as exc:
        raise HitlRejectedError("HITL consumption expires_at invalid") from exc
    if receipt_expires != expires_at or now >= receipt_expires:
        raise HitlRejectedError("HITL approval expired before Core execution")


def execute_hitl_enforced_command(
    connection: psycopg.Connection[DictRow],
    *,
    permissions: Collection[str],
    command: PlaceLotOnHold | DispatchLot,
    approval_request_id: str,
    binding: Mapping[str, Any],
    verifier: HitlApprovalVerifierProtocol,
    expected_world_id: str,
    consumer_id: str = CORE_APPROVAL_CLIENT_ID,
    now: datetime | None = None,
) -> CommandOutcome:
    """Enforce HITL verification/consumption with crash-safe idempotency before Core mutation."""
    instant = now or datetime.now(UTC)
    binding_sha256, expires_at = validate_command_binding(
        command,
        approval_request_id=approval_request_id,
        binding=binding,
        expected_world_id=expected_world_id,
        now=instant,
    )

    fingerprint = command.fingerprint()
    ledger = PostgresCommandLedger(connection)
    existing = ledger.get_by_idempotency(command.idempotency_key)
    if existing is not None:
        # Safe idempotent replay (or ledger-enforced conflict rejection) of a committed Core command.
        service = CoreTransitionService(connection)
        if isinstance(command, PlaceLotOnHold):
            return service.place_lot_on_hold(
                permissions,
                command,
                now=instant,
                expected_world_id=expected_world_id,
            )
        return service.dispatch_lot(
            permissions,
            command,
            resource_available=True,
            now=instant,
            expected_world_id=expected_world_id,
        )

    # Check Core freshness BEFORE consuming the HITL approval so stale commands do not burn approvals.
    current_revision = TransitionRepository(connection).lot_revision(
        command.target.entity_id
    )
    if current_revision is None:
        raise HitlRejectedError("target lot not found", status_code=409)
    if current_revision != command.expected.expected_revision:
        raise HitlRejectedError(
            "target lot revision is stale; approval not consumed",
            status_code=409,
        )

    intent = _load_intent(connection, command.idempotency_key)
    expected_record_ids: tuple[str, ...] | None = None
    if intent is not None:
        if (
            intent.approval_request_id != approval_request_id
            or intent.binding_sha256 != binding_sha256
            or intent.command_fingerprint != fingerprint
        ):
            raise HitlRejectedError(
                "idempotency_key conflict with prior approval execution intent",
                status_code=409,
            )
        # Crash-recovery path: verify already succeeded and intent was persisted before/during consume.
    else:
        verification = verifier.verify(
            approval_request_id=approval_request_id, binding=binding
        )
        verification_checked_at = now or datetime.now(UTC)
        expected_record_ids = _validate_verification_response(
            verification,
            approval_request_id=approval_request_id,
            binding_sha256=binding_sha256,
            binding=binding,
            expires_at=expires_at,
            consumer_id=consumer_id,
            now=verification_checked_at,
        )
        with connection.transaction():
            _record_consuming_intent(
                connection,
                idempotency_key=command.idempotency_key,
                approval_request_id=approval_request_id,
                binding_sha256=binding_sha256,
                command_fingerprint=fingerprint,
            )
        if not getattr(connection, "autocommit", True):
            connection.commit()

    receipt = verifier.consume(approval_request_id=approval_request_id, binding=binding)
    receipt_checked_at = now or datetime.now(UTC)
    _validate_consumption_receipt(
        receipt,
        approval_request_id=approval_request_id,
        binding_sha256=binding_sha256,
        idempotency_key=command.idempotency_key,
        expires_at=expires_at,
        consumer_id=consumer_id,
        expected_record_ids=expected_record_ids,
        now=receipt_checked_at,
    )

    service = CoreTransitionService(connection)
    if isinstance(command, PlaceLotOnHold):
        outcome = service.place_lot_on_hold(
            permissions,
            command,
            now=instant,
            expected_world_id=expected_world_id,
        )
    else:
        outcome = service.dispatch_lot(
            permissions,
            command,
            resource_available=True,
            now=instant,
            expected_world_id=expected_world_id,
        )
    with connection.transaction():
        _mark_intent_committed(connection, command.idempotency_key)
    if not getattr(connection, "autocommit", True):
        connection.commit()
    return outcome
