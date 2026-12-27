"""PostgreSQL persistence and read-only query store for Scheduler candidates (CHG-152)."""

from __future__ import annotations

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
