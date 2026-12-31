"""PostgreSQL persistence and read-only query store for Scheduler candidates (CHG-152)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from psycopg import Connection
from psycopg.rows import DictRow, dict_row


class SchedulerPersistenceError(RuntimeError):
    """Raised when persisted candidate or dispatch-fact lookup fails closed."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


class ConnectionFactory(Protocol):
    def __call__(self) -> Connection[DictRow]: ...


@dataclass(frozen=True, slots=True)
class DispatchFactQuery:
    world_id: str
    environment_id: str
    proposal_id: str
    proposal_revision: str
    plan_id: str
    plan_digest: str
    lot_id: str


@dataclass(frozen=True, slots=True)
class DispatchFactRecord:
    schedule_id: str
    schedule_revision: str
    proposal_id: str
    proposal_revision: str
    plan_id: str
    plan_digest: str
    world_id: str
    run_id: str
    branch_id: str
    source_revision: str
    lot_id: str
    lot_revision: str
    route_id: str
    route_revision: str
    operation_id: str
    operation_revision: str
    resource_id: str
    producer_id: str
    generated_at: datetime
    valid_until: datetime

    def to_wire(self) -> dict[str, str]:
        return {
            "schedule_id": self.schedule_id,
            "schedule_revision": self.schedule_revision,
            "proposal_id": self.proposal_id,
            "proposal_revision": self.proposal_revision,
            "plan_id": self.plan_id,
            "plan_digest": self.plan_digest,
            "world_id": self.world_id,
            "run_id": self.run_id,
            "branch_id": self.branch_id,
            "source_revision": self.source_revision,
            "lot_id": self.lot_id,
            "lot_revision": self.lot_revision,
            "route_id": self.route_id,
            "route_revision": self.route_revision,
            "operation_id": self.operation_id,
            "operation_revision": self.operation_revision,
            "resource_id": self.resource_id,
            "producer_id": self.producer_id,
            "generated_at": _iso_utc(self.generated_at),
            "valid_until": _iso_utc(self.valid_until),
        }


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise SchedulerPersistenceError(
            "TIMESTAMP_TZ_REQUIRED", "timestamp must be aware"
        )
    return (
        value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    )


def _parse_dt(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise SchedulerPersistenceError("TIMESTAMP_TZ_REQUIRED", field)
        return parsed.astimezone(UTC)
    raise SchedulerPersistenceError("TIMESTAMP_INVALID", field)


class SchedulerStore(Protocol):
    def save_candidate(
        self,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
        plan_id: str,
        plan_digest: str,
        incident_id: str,
        source_snapshot_revision: str,
        source_revision: str,
        recommended_candidate_id: str,
        generated_at: datetime,
        valid_until: datetime,
        plan_wire: Mapping[str, Any],
        dispatch_facts: tuple[DispatchFactRecord, ...],
    ) -> None: ...

    def read_dispatch_facts(self, query: DispatchFactQuery) -> DispatchFactRecord: ...

    def read_recovery_plan(
        self, *, world_id: str, run_id: str, branch_id: str, plan_id: str
    ) -> dict[str, Any]: ...

    def list_recovery_plans(
        self, *, world_id: str, run_id: str, branch_id: str, limit: int = 10
    ) -> list[dict[str, Any]]: ...


class PostgresSchedulerStore:
    """Durable PostgreSQL store for Scheduler candidate RecoveryPlans & dispatch facts."""

    def __init__(
        self,
        connect_fn: ConnectionFactory,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._connect = connect_fn
        self._clock = clock

    def save_candidate(
        self,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
        plan_id: str,
        plan_digest: str,
        incident_id: str,
        source_snapshot_revision: str,
        source_revision: str,
        recommended_candidate_id: str,
        generated_at: datetime,
        valid_until: datetime,
        plan_wire: Mapping[str, Any],
        dispatch_facts: tuple[DispatchFactRecord, ...],
    ) -> None:
        encoded = json.dumps(plan_wire, sort_keys=True, separators=(",", ":"))
        with self._connect() as conn, conn.transaction():
            existing = conn.execute(
                "SELECT plan_digest FROM scheduler.candidate_recovery_plan "
                "WHERE world_id = %s AND run_id = %s AND branch_id = %s AND plan_id = %s",
                (world_id, run_id, branch_id, plan_id),
            ).fetchone()
            if existing is not None:
                if existing["plan_digest"] != plan_digest:
                    raise SchedulerPersistenceError(
                        "PLAN_DIGEST_CONFLICT",
                        f"plan_id {plan_id} already exists with different digest",
                    )
                return
            conn.execute(
                "INSERT INTO scheduler.candidate_recovery_plan ("
                "world_id, run_id, branch_id, plan_id, plan_digest, incident_id, "
                "source_snapshot_revision, source_revision, recommended_candidate_id, "
                "authority, generated_at, valid_until, plan_wire_json"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'CANDIDATE_ONLY', %s, %s, %s::jsonb)",
                (
                    world_id,
                    run_id,
                    branch_id,
                    plan_id,
                    plan_digest,
                    incident_id,
                    source_snapshot_revision,
                    source_revision,
                    recommended_candidate_id,
                    generated_at,
                    valid_until,
                    encoded,
                ),
            )
            for fact in dispatch_facts:
                conn.execute(
                    "INSERT INTO scheduler.candidate_dispatch_fact ("
                    "schedule_id, schedule_revision, proposal_id, proposal_revision, "
                    "plan_id, plan_digest, world_id, run_id, branch_id, source_revision, "
                    "lot_id, lot_revision, route_id, route_revision, operation_id, "
                    "operation_revision, resource_id, producer_id, generated_at, valid_until"
                    ") VALUES ("
                    "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                    "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s"
                    ") ON CONFLICT DO NOTHING",
                    (
                        fact.schedule_id,
                        fact.schedule_revision,
                        fact.proposal_id,
                        fact.proposal_revision,
                        fact.plan_id,
                        fact.plan_digest,
                        fact.world_id,
                        fact.run_id,
                        fact.branch_id,
                        fact.source_revision,
                        fact.lot_id,
                        fact.lot_revision,
                        fact.route_id,
                        fact.route_revision,
                        fact.operation_id,
                        fact.operation_revision,
                        fact.resource_id,
                        fact.producer_id,
                        fact.generated_at,
                        fact.valid_until,
                    ),
                )

    def read_dispatch_facts(self, query: DispatchFactQuery) -> DispatchFactRecord:
        with self._connect() as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            row = conn.execute(
                "SELECT schedule_id, schedule_revision, proposal_id, proposal_revision, "
                "plan_id, plan_digest, world_id, run_id, branch_id, source_revision, "
                "lot_id, lot_revision, route_id, route_revision, operation_id, "
                "operation_revision, resource_id, producer_id, generated_at, valid_until "
                "FROM scheduler.candidate_dispatch_fact "
                "WHERE world_id = %s AND proposal_id = %s AND proposal_revision = %s "
                "AND plan_id = %s AND plan_digest = %s AND lot_id = %s",
                (
                    query.world_id,
                    query.proposal_id,
                    query.proposal_revision,
                    query.plan_id,
                    query.plan_digest,
                    query.lot_id,
                ),
            ).fetchone()
        if row is None:
            raise SchedulerPersistenceError(
                "DISPATCH_FACTS_NOT_FOUND",
                f"missing dispatch facts for world={query.world_id} plan={query.plan_id} lot={query.lot_id}",
            )
        valid_until = _parse_dt(row["valid_until"], "valid_until")
        generated_at = _parse_dt(row["generated_at"], "generated_at")
        now = self._clock()
        if now >= valid_until:
            raise SchedulerPersistenceError(
                "DISPATCH_FACTS_EXPIRED", "plan validity expired"
            )
        if generated_at > now:
            raise SchedulerPersistenceError(
                "DISPATCH_FACTS_FROM_FUTURE", "generated_at > now"
            )
        return DispatchFactRecord(
            schedule_id=str(row["schedule_id"]),
            schedule_revision=str(row["schedule_revision"]),
            proposal_id=str(row["proposal_id"]),
            proposal_revision=str(row["proposal_revision"]),
            plan_id=str(row["plan_id"]),
            plan_digest=str(row["plan_digest"]),
            world_id=str(row["world_id"]),
            run_id=str(row["run_id"]),
            branch_id=str(row["branch_id"]),
            source_revision=str(row["source_revision"]),
            lot_id=str(row["lot_id"]),
            lot_revision=str(row["lot_revision"]),
            route_id=str(row["route_id"]),
            route_revision=str(row["route_revision"]),
            operation_id=str(row["operation_id"]),
            operation_revision=str(row["operation_revision"]),
            resource_id=str(row["resource_id"]),
            producer_id=str(row["producer_id"]),
            generated_at=generated_at,
            valid_until=valid_until,
        )

    def read_recovery_plan(
        self, *, world_id: str, run_id: str, branch_id: str, plan_id: str
    ) -> dict[str, Any]:
        with self._connect() as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            row = conn.execute(
                "SELECT plan_id, plan_digest, authority, plan_wire_json "
                "FROM scheduler.candidate_recovery_plan "
                "WHERE world_id = %s AND run_id = %s AND branch_id = %s AND plan_id = %s",
                (world_id, run_id, branch_id, plan_id),
            ).fetchone()
        if row is None:
            raise SchedulerPersistenceError(
                "RECOVERY_PLAN_NOT_FOUND",
                f"missing plan {plan_id} in {world_id}/{run_id}/{branch_id}",
            )
        wire = row["plan_wire_json"]
        if isinstance(wire, str):
            wire = json.loads(wire)
        return {
            "contract": "scheduler.recovery-plan.v1",
            "authority": str(row["authority"]),
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
            "plan_id": str(row["plan_id"]),
            "plan_digest": str(row["plan_digest"]),
            "recovery_plan": wire,
        }

    def list_recovery_plans(
        self, *, world_id: str, run_id: str, branch_id: str, limit: int = 10
    ) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            rows = conn.execute(
                "SELECT plan_id, plan_digest, authority, plan_wire_json "
                "FROM scheduler.candidate_recovery_plan "
                "WHERE world_id = %s AND run_id = %s AND branch_id = %s "
                "ORDER BY created_at DESC LIMIT %s",
                (world_id, run_id, branch_id, max(1, min(limit, 50))),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            wire = row["plan_wire_json"]
            if isinstance(wire, str):
                wire = json.loads(wire)
            items.append(
                {
                    "contract": "scheduler.recovery-plan.v1",
                    "authority": str(row["authority"]),
                    "world_id": world_id,
                    "run_id": run_id,
                    "branch_id": branch_id,
                    "plan_id": str(row["plan_id"]),
                    "plan_digest": str(row["plan_digest"]),
                    "recovery_plan": wire,
                }
            )
        return items


class ValidationEvidenceStoreError(SchedulerPersistenceError):
    """Base error for durable validation evidence persistence."""


class ValidationEvidenceNotFound(ValidationEvidenceStoreError):
    """Raised when a requested validation evidence record does not exist."""


class ValidationEvidenceConflict(ValidationEvidenceStoreError):
    """Raised on immutability, digest, or context conflicts."""


@dataclass(frozen=True, slots=True)
class PersistedValidationEvidence:
    """Durable validation evidence record persisted in PostgreSQL."""

    evidence_id: str
    evidence_digest: str
    world_id: str
    run_id: str
    branch_id: str
    payload: Mapping[str, Any]


def _canonical_evidence_digest(payload: Mapping[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "evidence_digest"}
    encoded = json.dumps(
        body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


class PostgresValidationEvidenceStore:
    """Append-only, immutable PostgreSQL 18 store for Validator Evidence (CHG-162)."""

    def __init__(self, connect: ConnectionFactory) -> None:
        self._connect = connect

    def save(self, record: Any) -> PersistedValidationEvidence:
        payload = dict(record.payload)
        computed_digest = _canonical_evidence_digest(payload)
        if (
            record.evidence_digest != computed_digest
            or payload.get("evidence_digest") != computed_digest
        ):
            raise ValidationEvidenceConflict(
                "EVIDENCE_DIGEST_MISMATCH",
                f"evidence {record.evidence_id} digest does not match payload",
            )
        source_binding = payload.get("source_binding")
        if not isinstance(source_binding, Mapping):
            raise ValidationEvidenceConflict(
                "EVIDENCE_BINDING_MISSING",
                f"evidence {record.evidence_id} missing source_binding",
            )
        proposal_id = str(payload.get("proposal_id", "")).strip()
        schedule_id = str(payload.get("schedule_id", "")).strip()
        schedule_revision = str(payload.get("schedule_revision", "")).strip()
        source_revision_id = str(
            source_binding.get("source_revision_id")
            or payload.get("source_revision", "")
        ).strip()
        source_digest = str(
            payload.get("source_digest") or source_binding.get("snapshot_revision", "")
        ).strip()
        status = str(payload.get("status", "")).strip()
        if not all(
            (
                proposal_id,
                schedule_id,
                schedule_revision,
                source_revision_id,
                source_digest,
                status,
            )
        ):
            raise ValidationEvidenceConflict(
                "EVIDENCE_FIELDS_INCOMPLETE",
                f"evidence {record.evidence_id} missing required fields",
            )

        with self._connect() as conn, conn.transaction():
            inserted = conn.execute(
                "INSERT INTO scheduler.schedule_validation_evidence ("
                "  evidence_id, evidence_digest, world_id, run_id, branch_id, "
                "  proposal_id, schedule_id, schedule_revision, "
                "  source_revision_id, source_digest, status, payload_json"
                ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb) "
                "ON CONFLICT (evidence_id) DO NOTHING "
                "RETURNING evidence_id",
                (
                    record.evidence_id,
                    record.evidence_digest,
                    record.world_id,
                    record.run_id,
                    record.branch_id,
                    proposal_id,
                    schedule_id,
                    schedule_revision,
                    source_revision_id,
                    source_digest,
                    status,
                    json.dumps(payload, sort_keys=True),
                ),
            ).fetchone()
            if inserted is not None:
                return PersistedValidationEvidence(
                    evidence_id=record.evidence_id,
                    evidence_digest=record.evidence_digest,
                    world_id=record.world_id,
                    run_id=record.run_id,
                    branch_id=record.branch_id,
                    payload=payload,
                )

            existing = conn.execute(
                "SELECT evidence_id, evidence_digest, world_id, run_id, branch_id, payload_json "
                "FROM scheduler.schedule_validation_evidence "
                "WHERE evidence_id = %s",
                (record.evidence_id,),
            ).fetchone()
            if existing is None:
                raise ValidationEvidenceConflict(
                    "EVIDENCE_IMMUTABILITY_CONFLICT",
                    f"evidence {record.evidence_id} conflict state",
                )
            existing_payload = existing["payload_json"]
            if isinstance(existing_payload, str):
                existing_payload = json.loads(existing_payload)
            if str(existing["evidence_digest"]) != record.evidence_digest or (
                str(existing["world_id"]),
                str(existing["run_id"]),
                str(existing["branch_id"]),
            ) != (record.world_id, record.run_id, record.branch_id):
                raise ValidationEvidenceConflict(
                    "EVIDENCE_IMMUTABILITY_CONFLICT",
                    f"evidence {record.evidence_id} already exists with different digest or context",
                )
            return PersistedValidationEvidence(
                evidence_id=str(existing["evidence_id"]),
                evidence_digest=str(existing["evidence_digest"]),
                world_id=str(existing["world_id"]),
                run_id=str(existing["run_id"]),
                branch_id=str(existing["branch_id"]),
                payload=dict(existing_payload),
            )

    def get(
        self,
        evidence_id: str,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
    ) -> PersistedValidationEvidence:
        with self._connect() as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            row = conn.execute(
                "SELECT evidence_id, evidence_digest, world_id, run_id, branch_id, payload_json "
                "FROM scheduler.schedule_validation_evidence "
                "WHERE evidence_id = %s",
                (evidence_id,),
            ).fetchone()
        if row is None:
            raise ValidationEvidenceNotFound(
                "VALIDATION_EVIDENCE_NOT_FOUND",
                f"evidence {evidence_id} not found",
            )
        if (str(row["world_id"]), str(row["run_id"]), str(row["branch_id"])) != (
            world_id,
            run_id,
            branch_id,
        ):
            raise ValidationEvidenceConflict(
                "VALIDATION_EVIDENCE_CONTEXT_MISMATCH",
                f"evidence {evidence_id} context mismatch",
            )
        payload = row["payload_json"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        payload_dict = dict(payload)
        stored_digest = str(row["evidence_digest"])
        if (
            stored_digest != _canonical_evidence_digest(payload_dict)
            or payload_dict.get("evidence_digest") != stored_digest
        ):
            raise ValidationEvidenceConflict(
                "EVIDENCE_INTEGRITY_CORRUPTED",
                f"evidence {evidence_id} failed digest integrity check",
            )
        return PersistedValidationEvidence(
            evidence_id=str(row["evidence_id"]),
            evidence_digest=stored_digest,
            world_id=str(row["world_id"]),
            run_id=str(row["run_id"]),
            branch_id=str(row["branch_id"]),
            payload=payload_dict,
        )

    def list_for_context(
        self, *, world_id: str, run_id: str, branch_id: str, limit: int = 10
    ) -> list[PersistedValidationEvidence]:
        with self._connect() as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            rows = conn.execute(
                "SELECT evidence_id, evidence_digest, world_id, run_id, branch_id, payload_json "
                "FROM scheduler.schedule_validation_evidence "
                "WHERE world_id = %s AND run_id = %s AND branch_id = %s "
                "ORDER BY created_at DESC LIMIT %s",
                (world_id, run_id, branch_id, max(1, min(limit, 50))),
            ).fetchall()
        items: list[PersistedValidationEvidence] = []
        for row in rows:
            payload = row["payload_json"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            payload_dict = dict(payload)
            stored_digest = str(row["evidence_digest"])
            if (
                stored_digest != _canonical_evidence_digest(payload_dict)
                or payload_dict.get("evidence_digest") != stored_digest
            ):
                raise ValidationEvidenceConflict(
                    "EVIDENCE_INTEGRITY_CORRUPTED",
                    f"evidence {row['evidence_id']} failed digest integrity check",
                )
            items.append(
                PersistedValidationEvidence(
                    evidence_id=str(row["evidence_id"]),
                    evidence_digest=stored_digest,
                    world_id=str(row["world_id"]),
                    run_id=str(row["run_id"]),
                    branch_id=str(row["branch_id"]),
                    payload=payload_dict,
                )
            )
        return items


def open_connection_factory(dsn: str) -> ConnectionFactory:
    """Return a psycopg DictRow connection factory for Scheduler persistence."""
    target_dsn = dsn.strip()
    if not target_dsn:
        raise ValueError("CAP_SCHEDULER_DSN is required")

    def _connect() -> Connection[DictRow]:
        return Connection[DictRow].connect(
            target_dsn, row_factory=dict_row, connect_timeout=10
        )

    return _connect
