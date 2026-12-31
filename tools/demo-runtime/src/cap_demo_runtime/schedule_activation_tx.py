"""Two-phase schedule activation transaction, HITL consume, and crash recovery."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from manufacturing_core.schedule_activation import (
    ActivateScheduleRequest,
    ActiveScheduleFact,
    ScheduleActivationRejected,
    TrustedScheduleActivationPrincipal,
    accept_schedule_activation,
    authorize_activation_facts,
)
from manufacturing_core.schedule_activation_repository import (
    ScheduleActivationRepository,
)
from psycopg.rows import DictRow

from .hitl_enforcement import (
    HitlApprovalVerifierProtocol,
    HitlRejectedError,
    HitlUnavailableError,
    canonical_binding_sha256,
)
from .schedule_activation_facts import (
    HttpScheduleActivationFactsPort,
    ScheduleActivationFactsUnavailable,
)
from .service_auth import CORE_APPROVAL_CLIENT_ID

_MAX_CONCURRENCY_ATTEMPTS = 3


def schedule_activation_command_fingerprint(
    request: ActivateScheduleRequest,
    *,
    binding_sha256: str,
    source_digest: str,
) -> str:
    """Compute a deterministic 64-hex command fingerprint bound to source_digest."""
    payload = {
        "command_id": request.command_id,
        "idempotency_key": request.idempotency_key,
        "world_id": request.world_id,
        "run_id": request.run_id,
        "branch_id": request.branch_id,
        "proposal_id": request.proposal_id,
        "schedule_id": request.schedule_id,
        "schedule_revision": request.schedule_revision,
        "validator_evidence_id": request.validator_evidence_id,
        "validator_evidence_digest": request.validator_evidence_digest,
        "approval_id": request.approval_id,
        "policy_revision": request.policy_revision,
        "expires_at": request.expires_at.astimezone(UTC).isoformat(),
        "binding_sha256": binding_sha256,
        "source_digest": source_digest,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_schedule_activation_consume_binding(
    request: ActivateScheduleRequest,
    *,
    requester_id: str,
    policy_version: str,
) -> dict[str, Any]:
    """Build the ActivateSchedule@v1 binding matching approval-verification-request.v2."""
    return {
        "action_type": "ActivateSchedule@v1",
        "action_proposal_id": request.proposal_id,
        "proposal_revision": request.schedule_revision,
        "schedule_candidate_id": request.schedule_id,
        "target_revision": request.schedule_revision,
        "world_id": request.world_id,
        "run_id": request.run_id,
        "branch_id": request.branch_id,
        "policy_version": policy_version,
        "expires_at": request.expires_at.astimezone(UTC)
        .isoformat()
        .replace("+00:00", "Z"),
        "idempotency_key": request.idempotency_key,
        "requested_by": requester_id,
        "authority": {
            "risk_class": "CR-3",
            "policy_id": "HITL-AUTHORITY",
            "policy_version": policy_version,
            "action_id": "ActivateSchedule",
            "action_version": 1,
            "variant": "INCIDENT_OR_UNCLASSIFIED",
            "authority_level": "L3",
            "decision": "HUMAN_REQUIRED",
            "reason_code": "POLICY_CLASSIFIED",
            "hard_human_required": False,
            "dual_approval_required": False,
            "required_approver_roles": ["MANUFACTURING_OPERATIONS"],
            "required_approval_count": 1,
        },
    }


def _set_repeatable_read(connection: psycopg.Connection[DictRow]) -> None:
    if hasattr(connection, "info") or hasattr(connection, "pgconn"):
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")


def _validate_consume_receipt(
    receipt: Any,
    *,
    approval_request_id: str,
    binding_sha256: str,
    idempotency_key: str,
    consumer_id: str,
    expires_at: datetime,
    now: datetime,
) -> None:
    if (
        receipt.get("schema_version") != "approval-consumption-receipt.v1"
        or receipt.get("approval_request_id") != approval_request_id
        or receipt.get("binding_sha256") != binding_sha256
        or receipt.get("idempotency_key") != idempotency_key
        or receipt.get("authenticated_consumer_id") != consumer_id
    ):
        raise ScheduleActivationRejected("HITL_CONSUMPTION_RECEIPT_MISMATCH")
    try:
        receipt_expires = datetime.fromisoformat(str(receipt.get("expires_at")))
    except ValueError as exc:
        raise ScheduleActivationRejected("HITL_CONSUMPTION_EXPIRY_INVALID") from exc
    if receipt_expires != expires_at or now >= receipt_expires:
        raise ScheduleActivationRejected("APPROVAL_EXPIRED")


def execute_two_phase_schedule_activation(
    *,
    connect: Callable[[], psycopg.Connection[DictRow]],
    facts_port: HttpScheduleActivationFactsPort,
    request: ActivateScheduleRequest,
    principal: TrustedScheduleActivationPrincipal,
    correlation_id: str,
    writer_factory: Callable[[psycopg.Connection[DictRow]], Any] = (
        ScheduleActivationRepository
    ),
    hitl_verifier: HitlApprovalVerifierProtocol | None = None,
    consumer_id: str = CORE_APPROVAL_CLIENT_ID,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> tuple[ActiveScheduleFact, bool]:
    """Run Phase 1A (HTTP) -> TX1 (CONSUMING intent) -> HITL consume -> TX2 (Activation)."""
    # Phase 1A: All remote HTTP calls happen outside any DB transaction.
    facts_port.preload_remote_facts()

    # Phase 1B (TX 1): Short REPEATABLE READ cut + intent persistence with bounded retry.
    source_1 = None
    consume_binding: dict[str, Any] | None = None
    binding_sha256 = ""
    fingerprint = ""
    for attempt in range(1, _MAX_CONCURRENCY_ATTEMPTS + 1):
        try:
            with connect() as conn, conn.transaction():
                _set_repeatable_read(conn)
                tx1_facts = facts_port.with_connection(conn, lock_for_share=False)
                source_1 = tx1_facts.current_source(request.world_id)
                validation_1 = tx1_facts.validation(request.validator_evidence_id)
                approval_1 = tx1_facts.approval(request.approval_id)
                policy_1 = tx1_facts.policy(request.proposal_id)
                if source_1 is None:
                    raise ScheduleActivationRejected("CURRENT_SOURCE_UNAVAILABLE")
                if validation_1 is None:
                    raise ScheduleActivationRejected("VALIDATION_UNAVAILABLE")
                if approval_1 is None:
                    raise ScheduleActivationRejected("APPROVAL_UNAVAILABLE")
                if policy_1 is None:
                    raise ScheduleActivationRejected("POLICY_UNAVAILABLE")

                authorize_activation_facts(
                    request,
                    source=source_1,
                    validation=validation_1,
                    approval=approval_1,
                    policy_action=policy_1.action,
                    policy_decision=policy_1.decision,
                    policy_revision=policy_1.revision,
                    human_approval_required=policy_1.human_approval_required,
                    authenticated_client_id=principal.client_id,
                    authenticated_scopes=principal.scopes,
                    now=clock(),
                )

                consume_binding = build_schedule_activation_consume_binding(
                    request,
                    requester_id=approval_1.proposer_id,
                    policy_version=policy_1.revision,
                )
                binding_sha256 = (
                    facts_port.approval_binding_sha256
                    or canonical_binding_sha256(consume_binding)
                )
                fingerprint = schedule_activation_command_fingerprint(
                    request,
                    binding_sha256=binding_sha256,
                    source_digest=source_1.source_digest,
                )

                other_key_row = conn.execute(
                    "SELECT idempotency_key FROM core.approval_execution_intent "
                    "WHERE approval_request_id = %s AND idempotency_key <> %s LIMIT 1",
                    (request.approval_id, request.idempotency_key),
                ).fetchone()
                if other_key_row is not None:
                    raise ScheduleActivationRejected("APPROVAL_REPLAY_CONFLICT")

                tx1_now = clock().astimezone(UTC)
                conn.execute(
                    "INSERT INTO core.approval_execution_intent "
                    "(idempotency_key, approval_request_id, binding_sha256, "
                    "command_fingerprint, status, created_at, updated_at) "
                    "VALUES (%s, %s, %s, %s, 'CONSUMING', %s, %s) "
                    "ON CONFLICT (idempotency_key) DO NOTHING",
                    (
                        request.idempotency_key,
                        request.approval_id,
                        binding_sha256,
                        fingerprint,
                        tx1_now,
                        tx1_now,
                    ),
                )
                intent_row = conn.execute(
                    "SELECT approval_request_id, binding_sha256, command_fingerprint, status "
                    "FROM core.approval_execution_intent WHERE idempotency_key = %s",
                    (request.idempotency_key,),
                ).fetchone()
                if intent_row is None or (
                    str(intent_row["approval_request_id"]),
                    str(intent_row["binding_sha256"]),
                    str(intent_row["command_fingerprint"]),
                ) != (request.approval_id, binding_sha256, fingerprint):
                    raise ScheduleActivationRejected("IDEMPOTENCY_CONFLICT")
            break
        except (
            psycopg.errors.SerializationFailure,
            psycopg.errors.DeadlockDetected,
        ) as exc:
            if attempt >= _MAX_CONCURRENCY_ATTEMPTS:
                raise ScheduleActivationFactsUnavailable(
                    "concurrent schedule activation intent serialization conflict"
                ) from exc

    assert source_1 is not None and consume_binding is not None

    # Phase 1C: Atomic HITL consumption outside DB transaction.
    if hitl_verifier is not None:
        try:
            receipt = hitl_verifier.consume(
                approval_request_id=request.approval_id,
                binding=consume_binding,
            )
        except HitlUnavailableError as exc:
            raise ScheduleActivationFactsUnavailable(
                "hitl-approval consume unavailable"
            ) from exc
        except HitlRejectedError as exc:
            raise ScheduleActivationRejected("HITL_CONSUMPTION_REJECTED") from exc
        _validate_consume_receipt(
            receipt,
            approval_request_id=request.approval_id,
            binding_sha256=binding_sha256,
            idempotency_key=request.idempotency_key,
            consumer_id=consumer_id,
            expires_at=request.expires_at,
            now=clock(),
        )

    # Phase 2 (TX 2): Short REPEATABLE READ activation TX with bounded 40001/40P01 retry.
    for attempt in range(1, _MAX_CONCURRENCY_ATTEMPTS + 1):
        try:
            with connect() as conn, conn.transaction():
                _set_repeatable_read(conn)
                tx2_facts = facts_port.with_connection(conn, lock_for_share=True)
                source_2 = tx2_facts.current_source(request.world_id)
                if source_2 is None:
                    raise ScheduleActivationRejected("CURRENT_SOURCE_UNAVAILABLE")
                if source_2.source_digest != source_1.source_digest:
                    raise ScheduleActivationRejected("SOURCE_DRIFT_AFTER_CONSUME")
                fact, created = accept_schedule_activation(
                    request,
                    principal=principal,
                    facts=tx2_facts,
                    writer=writer_factory(conn),
                    correlation_id=correlation_id,
                    now=clock(),
                )
                conn.execute(
                    "UPDATE core.approval_execution_intent "
                    "SET status = 'COMMITTED', updated_at = %s "
                    "WHERE idempotency_key = %s",
                    (clock().astimezone(UTC), request.idempotency_key),
                )
                return fact, created
        except (
            psycopg.errors.SerializationFailure,
            psycopg.errors.DeadlockDetected,
        ) as exc:
            if attempt == _MAX_CONCURRENCY_ATTEMPTS:
                raise ScheduleActivationRejected("CONCURRENCY_CONFLICT") from exc
    raise ScheduleActivationRejected("CONCURRENCY_CONFLICT")


def reconcile_stuck_consuming_schedule_intents(
    connection: psycopg.Connection[DictRow],
    *,
    now: datetime,
    grace_seconds: int = 300,
) -> list[dict[str, object]]:
    """Read-only reconciliation report for stuck CONSUMING intents (never deletes or auto-activates)."""
    cutoff = now.astimezone(UTC) - timedelta(seconds=grace_seconds)
    rows = connection.execute(
        "SELECT idempotency_key, approval_request_id, binding_sha256, "
        "command_fingerprint, status, created_at, updated_at "
        "FROM core.approval_execution_intent "
        "WHERE status = 'CONSUMING' AND updated_at <= %s "
        "ORDER BY created_at, idempotency_key",
        (cutoff,),
    ).fetchall()
    return [
        {
            "idempotency_key": str(row["idempotency_key"]),
            "approval_request_id": str(row["approval_request_id"]),
            "binding_sha256": str(row["binding_sha256"]),
            "command_fingerprint": str(row["command_fingerprint"]),
            "status": str(row["status"]),
            "classification": "BURNED_OR_STUCK_CONSUMING",
            "created_at": row["created_at"].isoformat(),
            "updated_at": row["updated_at"].isoformat(),
        }
        for row in rows
    ]
