"""PostgreSQL effect ledger in the private ``automation_effect`` schema (WP-AUTO-002).

Each call is its own committed transaction, so a claim is durable before ``claim``
returns. Errors propagate: the guard sends nothing when the ledger cannot answer.
"""

from __future__ import annotations

from cap_event_consumer.database import connect_runtime

from automation.effect_ledger import Identity, LedgerEntry
from automation.model import ActionBinding, SubmitOutcome, SubmitStatus
from automation.outcome import EffectRequest

_IN_FLIGHT = "IN_FLIGHT"


class PostgresEffectLedger:
    def __init__(self, dsn: str) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise ValueError("a restricted runtime DSN is required")
        self._dsn = dsn

    def get(self, world_id: str, action_id: str) -> LedgerEntry | None:
        with connect_runtime(
            self._dsn, application_name="automation-effect-ledger"
        ) as connection:
            row = connection.execute(
                """
                SELECT environment_id, command_id, idempotency_key, command_digest,
                       status, outcome_id, core_event_id
                FROM automation_effect.effect_ledger
                WHERE world_id = %s AND action_id = %s
                """,
                (world_id, action_id),
            ).fetchone()
        if row is None:
            return None
        status = row["status"]
        outcome = None
        if status != _IN_FLIGHT:
            outcome = SubmitOutcome(SubmitStatus(status), row["outcome_id"])
        identity = (row["command_id"], row["idempotency_key"], row["command_digest"])
        return LedgerEntry(
            row["environment_id"], identity, outcome, row["core_event_id"]
        )

    def claim(self, binding: ActionBinding, identity: Identity) -> bool:
        with connect_runtime(
            self._dsn, application_name="automation-effect-ledger"
        ) as connection:
            row = connection.execute(
                """
                INSERT INTO automation_effect.effect_ledger (
                    world_id, action_id, environment_id,
                    command_id, idempotency_key, command_digest, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                RETURNING action_id
                """,
                (
                    binding.world_id,
                    binding.action_id,
                    binding.environment_id,
                    *identity,
                    _IN_FLIGHT,
                ),
            ).fetchone()
        return row is not None

    def record(
        self, binding: ActionBinding, identity: Identity, outcome: SubmitOutcome
    ) -> None:
        with connect_runtime(
            self._dsn, application_name="automation-effect-ledger"
        ) as connection:
            connection.execute(
                """
                UPDATE automation_effect.effect_ledger
                SET status = %s, outcome_id = %s,
                    updated_at = transaction_timestamp()
                WHERE world_id = %s AND action_id = %s AND environment_id = %s
                  AND command_id = %s AND idempotency_key = %s
                  AND command_digest = %s
                  AND status IN ('IN_FLIGHT', 'UNRESOLVED')
                """,
                (
                    outcome.status.value,
                    outcome.outcome_id,
                    binding.world_id,
                    binding.action_id,
                    binding.environment_id,
                    *identity,
                ),
            )

    def record_verified(self, request: EffectRequest, core_event_id: str) -> None:
        with connect_runtime(
            self._dsn, application_name="automation-effect-ledger"
        ) as connection:
            connection.execute(
                """
                UPDATE automation_effect.effect_ledger
                SET status = 'ACCEPTED', core_event_id = %s,
                    updated_at = transaction_timestamp()
                WHERE world_id = %s AND action_id = %s
                  AND command_id = %s AND idempotency_key = %s
                  AND command_digest = %s
                  AND core_event_id IS NULL
                  AND status IN ('IN_FLIGHT', 'UNRESOLVED', 'ACCEPTED')
                """,
                (
                    core_event_id,
                    request.world_id,
                    request.action_id,
                    request.command_id,
                    request.idempotency_key,
                    request.command_digest,
                ),
            )


__all__ = ["PostgresEffectLedger"]
