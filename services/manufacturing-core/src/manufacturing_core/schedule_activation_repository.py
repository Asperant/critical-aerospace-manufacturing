"""Durable Core schedule activation facts and transactional Twin outbox events."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import DictRow

from manufacturing_core.events_schedule import (
    ScheduleActivatedEventV1,
    ScheduleActivatedPayloadV1,
    ScheduleInvalidatedEventV1,
    ScheduleInvalidatedPayloadV1,
)
from manufacturing_core.events_v1 import EntityReference, UtcOccurrence, new_trace_id
from manufacturing_core.outbox import OutboxRecord, OutboxRepository
from manufacturing_core.schedule_activation import ActiveScheduleFact


class ScheduleActivationRepository:
    """Core-owned mutable current fact plus append-only activation history.

    Callers own the transaction boundary. Core state, audit history and the Twin
    event are committed together; a failed outbox insert cannot leave activation
    current without its event intent.
    """

    def __init__(self, connection: psycopg.Connection[DictRow]) -> None:
        self.connection = connection

    def activate(
        self,
        activation_id: UUID,
        idempotency_key: str,
        fact: ActiveScheduleFact,
        *,
        correlation_id: str,
        created_at: datetime,
    ) -> bool:
        self._require_transaction()
        if not isinstance(activation_id, UUID):
            raise TypeError("activation_id must be UUID")
        self._require_identity(idempotency_key, "idempotency_key")
        self._require_identity(correlation_id, "correlation_id")
        self._require_utc(created_at, "created_at")
        self._lock_world(fact.world_id)
        already = self.connection.execute(
            "SELECT activation_id, idempotency_key, world_id, schedule_id, "
            "schedule_revision, source_revision, source_digest, proposal_id, run_id, branch_id, "
            "validator_evidence_id, validator_evidence_digest, approval_id, "
            "approver_id, policy_revision "
            "FROM core.schedule_activation_history "
            "WHERE event_type='ACTIVATED' AND "
            "(activation_id=%s OR idempotency_key=%s)",
            (str(activation_id), idempotency_key),
        ).fetchone()
        if already is not None:
            if str(already["activation_id"]) != str(activation_id):
                raise ValueError("IDEMPOTENCY_KEY_REUSED")
            if already["idempotency_key"] != idempotency_key:
                raise ValueError("ACTIVATION_ID_REUSED")
            observed = tuple(
                already[key]
                for key in (
                    "world_id",
                    "schedule_id",
                    "schedule_revision",
                    "source_revision",
                    "source_digest",
                    "proposal_id",
                    "run_id",
                    "branch_id",
                    "validator_evidence_id",
                    "validator_evidence_digest",
                    "approval_id",
                    "approver_id",
                    "policy_revision",
                )
            )
            expected = tuple(
                getattr(fact, key)
                for key in (
                    "world_id",
                    "schedule_id",
                    "schedule_revision",
                    "source_revision",
                    "source_digest",
                    "proposal_id",
                    "run_id",
                    "branch_id",
                    "validator_evidence_id",
                    "validator_evidence_digest",
                    "approval_id",
                    "approver_id",
                    "policy_revision",
                )
            )
            if observed != expected:
                raise ValueError("ACTIVATION_ID_REUSED")
            return False
        prior = self.connection.execute(
            "SELECT activation_id, schedule_id, schedule_revision, source_revision, status "
            "FROM core.active_schedule_current WHERE world_id=%s FOR UPDATE",
            (fact.world_id,),
        ).fetchone()
        if prior is not None and str(prior["activation_id"]) == str(activation_id):
            return False
        if prior is not None and prior["status"] == "ACTIVE":
            self.connection.execute(
                "INSERT INTO core.schedule_activation_history "
                "(history_id, activation_id, idempotency_key, event_type, world_id, "
                "schedule_id, schedule_revision, source_revision, current_source_revision, "
                "detail, recorded_at) "
                "VALUES (%s,%s,NULL,'SUPERSEDED',%s,%s,%s,%s,%s,%s,%s)",
                (
                    str(uuid4()),
                    str(prior["activation_id"]),
                    fact.world_id,
                    prior["schedule_id"],
                    prior["schedule_revision"],
                    prior["source_revision"],
                    fact.source_revision,
                    f"REPLACED_BY_ACTIVATION:{activation_id}",
                    created_at,
                ),
            )
        event_id = uuid4()
        version_row = self.connection.execute(
            "SELECT count(*) + 1 AS version FROM core.schedule_activation_history "
            "WHERE world_id=%s AND schedule_id=%s",
            (fact.world_id, fact.schedule_id),
        ).fetchone()
        if version_row is None:
            raise RuntimeError("schedule activation version query returned no row")
        aggregate_version = int(version_row["version"])
        event = ScheduleActivatedEventV1(
            event_id=str(event_id),
            producer="manufacturing-core",
            world_id=fact.world_id,
            correlation_id=correlation_id,
            causation_id=str(activation_id),
            trace_id=new_trace_id(),
            occurred_at=UtcOccurrence(clock="UTC", value=created_at),
            observed_at=created_at,
            entity_refs=(
                EntityReference(
                    entity_type="Schedule",
                    id=fact.schedule_id,
                    revision=fact.schedule_revision,
                ),
            ),
            event_type="planning.schedule-activated",
            schema_version=1,
            payload=ScheduleActivatedPayloadV1(
                event_type="planning.schedule-activated",
                schema_version=1,
                aggregate_type="Schedule",
                aggregate_id=fact.schedule_id,
                aggregate_version=aggregate_version,
                world_id=fact.world_id,
                activation_id=str(activation_id),
                proposal_id=fact.proposal_id,
                schedule_id=fact.schedule_id,
                schedule_revision=fact.schedule_revision,
                run_id=fact.run_id,
                branch_id=fact.branch_id,
                source_revision=fact.source_revision,
                source_digest=fact.source_digest,
                validator_evidence_id=fact.validator_evidence_id,
                validator_evidence_digest=fact.validator_evidence_digest,
                approval_id=fact.approval_id,
                approver_id=fact.approver_id,
                policy_revision=fact.policy_revision,
            ),
        )
        self.connection.execute(
            "INSERT INTO core.active_schedule_current "
            "(world_id, activation_id, schedule_id, schedule_revision, proposal_id, "
            "run_id, branch_id, source_revision, source_digest, validator_evidence_id, "
            "validator_evidence_digest, approval_id, approver_id, policy_revision, "
            "activated_at, status) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'ACTIVE') "
            "ON CONFLICT (world_id) DO UPDATE SET activation_id=EXCLUDED.activation_id, "
            "schedule_id=EXCLUDED.schedule_id, schedule_revision=EXCLUDED.schedule_revision, "
            "proposal_id=EXCLUDED.proposal_id, run_id=EXCLUDED.run_id, "
            "branch_id=EXCLUDED.branch_id, source_revision=EXCLUDED.source_revision, "
            "source_digest=EXCLUDED.source_digest, "
            "validator_evidence_id=EXCLUDED.validator_evidence_id, "
            "validator_evidence_digest=EXCLUDED.validator_evidence_digest, "
            "approval_id=EXCLUDED.approval_id, approver_id=EXCLUDED.approver_id, "
            "policy_revision=EXCLUDED.policy_revision, activated_at=EXCLUDED.activated_at, "
            "status='ACTIVE', invalidated_at=NULL, invalidation_reason=NULL, "
            "current_source_revision=NULL",
            (
                fact.world_id,
                str(activation_id),
                fact.schedule_id,
                fact.schedule_revision,
                fact.proposal_id,
                fact.run_id,
                fact.branch_id,
                fact.source_revision,
                fact.source_digest,
                fact.validator_evidence_id,
                fact.validator_evidence_digest,
                fact.approval_id,
                fact.approver_id,
                fact.policy_revision,
                fact.activated_at,
            ),
        )
        self.connection.execute(
            "INSERT INTO core.schedule_activation_history "
            "(history_id, activation_id, idempotency_key, event_type, world_id, "
            "schedule_id, schedule_revision, source_revision, source_digest, proposal_id, run_id, "
            "branch_id, validator_evidence_id, validator_evidence_digest, approval_id, "
            "approver_id, policy_revision, recorded_at) "
            "VALUES (%s,%s,%s,'ACTIVATED',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                str(event_id),
                str(activation_id),
                idempotency_key,
                fact.world_id,
                fact.schedule_id,
                fact.schedule_revision,
                fact.source_revision,
                fact.source_digest,
                fact.proposal_id,
                fact.run_id,
                fact.branch_id,
                fact.validator_evidence_id,
                fact.validator_evidence_digest,
                fact.approval_id,
                fact.approver_id,
                fact.policy_revision,
                created_at,
            ),
        )
        OutboxRepository(self.connection).insert(
            OutboxRecord.new(event, created_at=created_at)
        )
        return True

    def invalidate_if_source_changed(
        self,
        world_id: str,
        *,
        current_source_revision: str,
        reason: str,
        correlation_id: str,
        now: datetime,
    ) -> bool:
        """Invalidate before exposing an active fact against changed Core inputs."""
        self._require_transaction()
        for value, name in (
            (world_id, "world_id"),
            (current_source_revision, "current_source_revision"),
            (reason, "reason"),
            (correlation_id, "correlation_id"),
        ):
            self._require_identity(value, name)
        self._require_utc(now, "now")
        self._lock_world(world_id)
        current = self.connection.execute(
            "SELECT * FROM core.active_schedule_current WHERE world_id=%s FOR UPDATE",
            (world_id,),
        ).fetchone()
        if current is None or current["status"] != "ACTIVE":
            return False
        if current["source_revision"] == current_source_revision:
            return False
        event_id = uuid4()
        version_row = self.connection.execute(
            "SELECT count(*) + 1 AS version FROM core.schedule_activation_history "
            "WHERE world_id=%s AND schedule_id=%s",
            (world_id, current["schedule_id"]),
        ).fetchone()
        if version_row is None:
            raise RuntimeError("schedule invalidation version query returned no row")
        event = ScheduleInvalidatedEventV1(
            event_id=str(event_id),
            producer="manufacturing-core",
            world_id=world_id,
            correlation_id=correlation_id,
            causation_id=str(current["activation_id"]),
            trace_id=new_trace_id(),
            occurred_at=UtcOccurrence(clock="UTC", value=now),
            observed_at=now,
            entity_refs=(
                EntityReference(
                    entity_type="Schedule",
                    id=current["schedule_id"],
                    revision=current["schedule_revision"],
                ),
            ),
            event_type="planning.schedule-invalidated",
            schema_version=1,
            payload=ScheduleInvalidatedPayloadV1(
                event_type="planning.schedule-invalidated",
                schema_version=1,
                aggregate_type="Schedule",
                aggregate_id=current["schedule_id"],
                aggregate_version=int(version_row["version"]),
                world_id=world_id,
                activation_id=str(current["activation_id"]),
                schedule_id=current["schedule_id"],
                schedule_revision=current["schedule_revision"],
                activated_source_revision=current["source_revision"],
                current_source_revision=current_source_revision,
                reason=reason,
            ),
        )
        self.connection.execute(
            "UPDATE core.active_schedule_current SET status='INVALIDATED', "
            "invalidated_at=%s, invalidation_reason=%s, current_source_revision=%s "
            "WHERE world_id=%s AND status='ACTIVE'",
            (now, reason, current_source_revision, world_id),
        )
        self.connection.execute(
            "INSERT INTO core.schedule_activation_history "
            "(history_id, activation_id, idempotency_key, event_type, world_id, schedule_id, "
            "schedule_revision, source_revision, current_source_revision, detail, recorded_at) "
            "VALUES (%s,%s,NULL,'INVALIDATED',%s,%s,%s,%s,%s,%s,%s)",
            (
                str(event_id),
                str(current["activation_id"]),
                world_id,
                current["schedule_id"],
                current["schedule_revision"],
                current["source_revision"],
                current_source_revision,
                reason,
                now,
            ),
        )
        OutboxRepository(self.connection).insert(
            OutboxRecord.new(event, created_at=now)
        )
        return True

    def current(self, world_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM core.active_schedule_current WHERE world_id=%s",
            (world_id,),
        ).fetchone()
        return None if row is None else dict(row)

    def current_for_source(
        self,
        world_id: str,
        *,
        current_source_revision: str,
        correlation_id: str,
        now: datetime,
    ) -> dict[str, Any] | None:
        """Return the current fact only after material-revision invalidation."""
        self.invalidate_if_source_changed(
            world_id,
            current_source_revision=current_source_revision,
            reason="SOURCE_REVISION_CHANGED",
            correlation_id=correlation_id,
            now=now,
        )
        row = self.current(world_id)
        return row if row is not None and row["status"] == "ACTIVE" else None

    def _lock_world(self, world_id: str) -> None:
        self.connection.execute(
            "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s, 0))",
            (world_id,),
        )

    @staticmethod
    def _require_identity(value: object, name: str) -> None:
        if (
            not isinstance(value, str)
            or not value.strip()
            or any(c.isspace() for c in value)
        ):
            raise ValueError(f"{name} must be a non-empty token")

    @staticmethod
    def _require_utc(value: datetime, name: str) -> None:
        if value.utcoffset() != UTC.utcoffset(value):
            raise ValueError(f"{name} must be UTC")

    def _require_transaction(self) -> None:
        if self.connection.info.transaction_status != TransactionStatus.INTRANS:
            raise ValueError("schedule activation requires a caller-owned transaction")
