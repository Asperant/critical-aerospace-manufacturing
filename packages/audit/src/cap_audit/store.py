"""PostgreSQL protected-action audit store (WP-OBS-004).

The store is the system of record for protected actions (AUD-N1); telemetry
is never consulted or written here. A separate migration identity owns the
``audit`` schema and the runtime identity gets SELECT/INSERT only, so there is
no runtime UPDATE/DELETE/DDL path; triggers additionally reject UPDATE, DELETE
and TRUNCATE for every role. ``append`` is fail-closed: unless the row is
durably committed it raises, and the caller must not treat the protected action
as recorded (02 "Fail-Closed Posture").
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from importlib.resources import files
from typing import Any, LiteralString, cast

import psycopg
from psycopg import errors, sql
from psycopg.rows import DictRow, dict_row

from cap_audit.record import CATEGORIES, canonical_bytes, digest, validate

VERSION = "0001_audit"
SCHEMA = "audit"
LOCK_KEY = 731_401
RUNTIME_TABLES: dict[str, LiteralString] = {
    "protected_action_record": "SELECT, INSERT",
    "schema_migration": "SELECT",
}
MAX_QUERY = 1000


class AuditStoreError(RuntimeError):
    """The audit store refused an operation or is misconfigured."""


class AuditUnavailable(AuditStoreError):
    """The record was not durably accepted: the protected action must not proceed."""


class DuplicateRecordError(AuditStoreError):
    """A different record already uses this record_id: records are write-once."""


@dataclass(frozen=True)
class AuditReceipt:
    record_id: str
    sequence: int
    record_sha256: str
    recorded_at: datetime


@dataclass(frozen=True)
class StoredRecord:
    receipt: AuditReceipt
    record: dict[str, Any]


def _require_restricted(conn: psycopg.Connection[DictRow], role: str) -> None:
    row = conn.execute(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
        "FROM pg_catalog.pg_roles WHERE rolname = %s",
        (role,),
    ).fetchone()
    if row is None or any(row.values()):
        raise AuditStoreError("audit role is missing or has administrative privileges")


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    if not dsn.strip():
        raise AuditStoreError("explicit audit store DSN required")
    conn = psycopg.Connection[DictRow].connect(
        dsn, row_factory=dict_row, connect_timeout=10
    )
    try:
        conn.execute("SET search_path TO pg_catalog")
        _require_restricted(conn, conn.info.user)
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


def migrate(dsn: str, runtime_role: str) -> bool:
    """Apply the audit schema; True when applied, False on a verified replay."""
    source = files("cap_audit").joinpath(f"migrations/{VERSION}.sql").read_text("utf-8")
    checksum = hashlib.sha256(source.encode()).hexdigest()
    with _connect(dsn) as conn, conn.transaction():
        conn.execute("SELECT pg_catalog.pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        _require_restricted(conn, runtime_role)
        if runtime_role == conn.info.user:
            raise AuditStoreError("migration and runtime roles must differ")
        member = conn.execute(
            "SELECT pg_catalog.pg_has_role(%s, current_user, 'MEMBER') AS member",
            (runtime_role,),
        ).fetchone()
        if member is None or member["member"]:
            raise AuditStoreError("runtime must not inherit the migration identity")
        owner = conn.execute(
            "SELECT pg_catalog.pg_get_userbyid(nspowner) AS owner "
            "FROM pg_catalog.pg_namespace WHERE nspname = %s",
            (SCHEMA,),
        ).fetchone()
        if owner is not None and owner["owner"] != conn.info.user:
            raise AuditStoreError("audit schema has an unexpected owner")
        ledger = conn.execute(
            "SELECT to_regclass('audit.schema_migration') AS t"
        ).fetchone()
        if ledger is not None and ledger["t"]:
            applied = conn.execute(
                "SELECT version, sha256, runtime_role FROM audit.schema_migration"
            ).fetchall()
            expected = {
                "version": VERSION,
                "sha256": checksum,
                "runtime_role": runtime_role,
            }
            if applied != [expected]:
                raise AuditStoreError("migration ledger/version/checksum mismatch")
            return False
        conn.execute(cast(Any, source.encode()))
        conn.execute(
            "INSERT INTO audit.schema_migration VALUES (%s, %s, %s)",
            (VERSION, checksum, runtime_role),
        )
        role = sql.Identifier(runtime_role)
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA audit TO {}").format(role))
        for table, privileges in RUNTIME_TABLES.items():
            conn.execute(
                sql.SQL("GRANT " + privileges + " ON TABLE audit.{} TO {}").format(
                    sql.Identifier(table), role
                )
            )
    return True


_COLUMNS: LiteralString = (
    "sequence, record_id, record_canonical, record_sha256, recorded_at"
)


def _stored(row: Mapping[str, Any]) -> StoredRecord:
    text = cast(str, row["record_canonical"])
    if hashlib.sha256(text.encode()).hexdigest() != row["record_sha256"]:
        raise AuditStoreError(
            f"audit record {row['record_id']} failed its digest check"
        )
    return StoredRecord(
        AuditReceipt(
            str(row["record_id"]),
            int(row["sequence"]),
            row["record_sha256"],
            row["recorded_at"],
        ),
        cast(dict[str, Any], json.loads(text)),
    )


class AuditStore:
    """Runtime access to audit.protected_action_record (append and read only)."""

    def __init__(self, conn: psycopg.Connection[DictRow]) -> None:
        self.conn = conn

    @classmethod
    def connect(cls, dsn: str) -> AuditStore:
        try:
            return cls(_connect(dsn))
        except psycopg.Error as exc:
            raise AuditUnavailable(
                f"audit store unreachable: {type(exc).__name__}"
            ) from exc

    def close(self) -> None:
        self.conn.close()

    def append(self, record: Mapping[str, Any]) -> AuditReceipt:
        """Durably append ``record``; raise unless it is committed.

        Re-appending an identical record (a retry after an ambiguous commit)
        returns the original receipt; a different record under the same id is
        refused.
        """
        data = validate(json.loads(json.dumps(record)))
        sha = digest(data)
        try:
            with self.conn.transaction():
                row = self.conn.execute(
                    "INSERT INTO audit.protected_action_record (record_id, category, "
                    "action_id, actor_id, world_id, environment_id, outcome, record_canonical, "
                    "record_sha256) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (record_id) DO NOTHING "
                    "RETURNING sequence, record_id, record_sha256, recorded_at",
                    (
                        uuid.UUID(data["record_id"]),
                        data["category"],
                        data["action_id"],
                        data["actor"]["id"],
                        data["world"]["world_id"],
                        data["environment_id"],
                        data["effect"]["status"],
                        canonical_bytes(data).decode(),
                        sha,
                    ),
                ).fetchone()
        except errors.IntegrityError as exc:
            raise AuditStoreError(
                f"audit store rejected the record: {exc.sqlstate}"
            ) from exc
        except psycopg.Error as exc:
            raise AuditUnavailable(
                f"audit record not durably accepted: {type(exc).__name__}"
            ) from exc
        if row is None:
            existing = self.get(data["record_id"])
            if existing is None or existing.receipt.record_sha256 != sha:
                raise DuplicateRecordError(
                    f"record_id {data['record_id']} already used"
                )
            return existing.receipt
        return AuditReceipt(
            str(row["record_id"]),
            int(row["sequence"]),
            row["record_sha256"],
            row["recorded_at"],
        )

    def get(self, record_id: str) -> StoredRecord | None:
        try:
            row = self.conn.execute(
                "SELECT " + _COLUMNS + " FROM audit.protected_action_record "
                "WHERE record_id = %s",
                (uuid.UUID(record_id),),
            ).fetchone()
            self.conn.commit()
        except psycopg.Error as exc:
            raise AuditUnavailable(
                f"audit store read failed: {type(exc).__name__}"
            ) from exc
        return None if row is None else _stored(row)

    def query(
        self,
        *,
        action_id: str | None = None,
        actor_id: str | None = None,
        category: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> list[StoredRecord]:
        """Records in append order matching every given filter (keyset paging)."""
        if category is not None and category not in CATEGORIES:
            raise AuditStoreError("unknown protected-action category")
        if not 1 <= limit <= MAX_QUERY:
            raise AuditStoreError(f"limit must be between 1 and {MAX_QUERY}")
        for bound in (since, until):
            if bound is not None and bound.tzinfo is None:
                raise AuditStoreError("time bounds must be timezone-aware")
        try:
            rows = self.conn.execute(
                "SELECT " + _COLUMNS + " FROM audit.protected_action_record "
                "WHERE sequence > %(after)s "
                "AND (%(action)s::text IS NULL OR action_id = %(action)s) "
                "AND (%(actor)s::text IS NULL OR actor_id = %(actor)s) "
                "AND (%(category)s::text IS NULL OR category = %(category)s) "
                "AND (%(since)s::timestamptz IS NULL OR recorded_at >= %(since)s) "
                "AND (%(until)s::timestamptz IS NULL OR recorded_at < %(until)s) "
                "ORDER BY sequence LIMIT %(limit)s",
                {
                    "after": after_sequence,
                    "action": action_id,
                    "actor": actor_id,
                    "category": category,
                    "since": since,
                    "until": until,
                    "limit": limit,
                },
            ).fetchall()
            self.conn.commit()
        except psycopg.Error as exc:
            raise AuditUnavailable(
                f"audit store read failed: {type(exc).__name__}"
            ) from exc
        return [_stored(row) for row in rows]
