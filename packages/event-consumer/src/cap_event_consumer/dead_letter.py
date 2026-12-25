"""FR-EVT-010: per-consumer quarantine of poison and retry-exhausted deliveries.

`Limited Retry -> Quarantine -> Alert -> Resolution/Replay` (02). A quarantined
delivery keeps its original bytes and event_id; it is never edited, deleted or
treated as resolved until a controlled re-drive reprocesses it through the same
consumer and ledger (no new domain event, no duplicate effect).
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from psycopg import Connection, sql
from psycopg.pq import TransactionStatus
from psycopg.rows import DictRow

SUMMARY_LIMIT = 500


class FailureType(Enum):
    POISON = "POISON"  # can never succeed as delivered (identity/admission)
    RETRY_EXHAUSTED = "RETRY_EXHAUSTED"  # transient failure on the final delivery


def summarize(error: BaseException) -> str:
    """Bounded failure summary: exception class and first message line only."""
    message = str(error).splitlines()[0] if str(error) else ""
    text = f"{type(error).__name__}: {message}" if message else type(error).__name__
    return text[:SUMMARY_LIMIT]


@dataclass(frozen=True)
class DeadLetterQueue:
    """Quarantine table in the consumer's private schema (migration 0002)."""

    schema: str

    def _table(self) -> sql.Composed:
        return sql.SQL("{}.{}").format(
            sql.Identifier(self.schema), sql.Identifier("dead_letter")
        )

    def record(
        self,
        connection: Connection[DictRow],
        *,
        consumer_scope: str,
        payload: bytes,
        event_id: str | None,
        failure_type: FailureType,
        summary: str,
        attempt: int,
    ) -> int:
        """Insert or refresh the quarantine row; caller owns the transaction."""
        if connection.info.transaction_status != TransactionStatus.INTRANS:
            raise ValueError("an active caller-owned transaction is required")
        if not consumer_scope.strip() or attempt < 1 or not summary.strip():
            raise ValueError("consumer scope, attempt and summary are required")
        digest = hashlib.sha256(payload).hexdigest()
        row = connection.execute(
            sql.SQL(
                "INSERT INTO {table} AS d (consumer_scope, payload_sha256, event_id, "
                "payload, failure_type, failure_summary, attempt_count) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (consumer_scope, payload_sha256) DO UPDATE SET "
                "failure_type = EXCLUDED.failure_type, "
                "failure_summary = EXCLUDED.failure_summary, "
                "attempt_count = d.attempt_count + EXCLUDED.attempt_count, "
                "last_failed_at = transaction_timestamp(), status = 'QUARANTINED', "
                "resolved_at = NULL, resolved_by = NULL, resolution = NULL "
                "RETURNING dead_letter_id"
            ).format(table=self._table()),
            (
                consumer_scope,
                digest,
                event_id,
                payload,
                failure_type.value,
                summary[:SUMMARY_LIMIT],
                attempt,
            ),
        ).fetchone()
        assert row is not None
        return int(row["dead_letter_id"])

    def get(
        self, connection: Connection[DictRow], consumer_scope: str, dead_letter_id: int
    ) -> DictRow | None:
        return connection.execute(
            sql.SQL(
                "SELECT * FROM {} WHERE consumer_scope = %s AND dead_letter_id = %s"
            ).format(self._table()),
            (consumer_scope, dead_letter_id),
        ).fetchone()

    def open_entries(
        self, connection: Connection[DictRow], consumer_scope: str
    ) -> list[DictRow]:
        """Quarantined entries without payload bytes, oldest first."""
        return connection.execute(
            sql.SQL(
                "SELECT dead_letter_id, event_id, payload_sha256, failure_type, "
                "failure_summary, attempt_count, first_failed_at, last_failed_at "
                "FROM {} WHERE consumer_scope = %s AND status = 'QUARANTINED' "
                "ORDER BY first_failed_at, dead_letter_id"
            ).format(self._table()),
            (consumer_scope,),
        ).fetchall()

    def resolve(
        self,
        connection: Connection[DictRow],
        consumer_scope: str,
        dead_letter_id: int,
        *,
        resolved_by: str,
        resolution: str,
    ) -> None:
        if not resolved_by.strip():
            raise ValueError("re-drive initiator is required")
        updated = connection.execute(
            sql.SQL(
                "UPDATE {} SET status = 'REDRIVEN', resolved_at = transaction_timestamp(), "
                "resolved_by = %s, resolution = %s "
                "WHERE consumer_scope = %s AND dead_letter_id = %s "
                "AND status = 'QUARANTINED'"
            ).format(self._table()),
            (resolved_by, resolution, consumer_scope, dead_letter_id),
        ).rowcount
        if updated != 1:
            raise ValueError("dead letter is not quarantined in this consumer scope")

    def health(
        self, connection: Connection[DictRow], consumer_scope: str
    ) -> Mapping[str, object]:
        """Observable DLQ state (02): count, oldest age, failure classification."""
        rows = connection.execute(
            sql.SQL(
                "SELECT failure_type, count(*) AS n, "
                "EXTRACT(EPOCH FROM transaction_timestamp() - min(first_failed_at)) "
                "AS oldest FROM {} WHERE consumer_scope = %s AND status = 'QUARANTINED' "
                "GROUP BY failure_type"
            ).format(self._table()),
            (consumer_scope,),
        ).fetchall()
        by_type = {row["failure_type"]: int(row["n"]) for row in rows}
        oldest = max((float(row["oldest"]) for row in rows), default=None)
        depth = sum(by_type.values())
        return {
            "consumer_scope": consumer_scope,
            # SRE-INV-06: a quarantined event is never considered resolved.
            "status": "ALERT" if depth else "CLEAR",
            "depth": depth,
            "oldest_age_seconds": oldest,
            "by_failure_type": by_type,
        }
