"""Durable PostgreSQL store for authenticated AI AgentRun provenance."""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

import psycopg
from psycopg.types.json import Jsonb

from .model import AgentRunRecord, AgentRunStoreError

_POLICY_VERSION = "signal-triage-v1"
_TOOLSET_VERSION = "ai.tool-interface.v1"


class PostgresAgentRunStore:
    """Persist one immutable invocation envelope and its terminal run facts."""

    def __init__(self, database_url: str) -> None:
        if not database_url.strip():
            raise ValueError("AI database URL is required")
        self._database_url = database_url

    async def check(self) -> None:
        async with await psycopg.AsyncConnection.connect(self._database_url) as conn:
            await conn.execute("SELECT 1 FROM ai_intelligence.agent_runs LIMIT 0")

    async def reserve(
        self,
        *,
        agent_run_id: str,
        client_id: str,
        idempotency_key: str,
        request_digest: str,
        assertion_id: str,
        world_id: str,
        run_id: str,
        branch_id: str,
        correlation_id: str,
        causation_id: str | None,
        traceparent: str,
        actor_subject: str,
        actor_roles: tuple[str, ...],
        policy_version: str = _POLICY_VERSION,
        now: datetime,
    ) -> tuple[AgentRunRecord, bool]:
        async with (
            await psycopg.AsyncConnection.connect(self._database_url) as conn,
            conn.transaction(),
        ):
            cursor = await conn.execute(
                """INSERT INTO ai_intelligence.agent_runs (
                     agent_run_id, client_id, idempotency_key, request_digest,
                     assertion_jti, world_id, run_id, branch_id, correlation_id,
                     causation_id, traceparent, actor_subject, actor_roles,
                     policy_version, toolset_version, state, state_history,
                     output, failure_code, created_at, updated_at
                   ) VALUES (
                     %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                     %s, %s, 'ACCEPTED', %s, NULL, NULL, %s, %s
                   ) ON CONFLICT DO NOTHING RETURNING
                     agent_run_id, state, state_history, policy_version,
                     toolset_version, request_digest, output, failure_code""",
                (
                    agent_run_id,
                    client_id,
                    idempotency_key,
                    request_digest,
                    assertion_id,
                    world_id,
                    run_id,
                    branch_id,
                    correlation_id,
                    causation_id,
                    traceparent,
                    actor_subject,
                    Jsonb(list(actor_roles)),
                    policy_version,
                    _TOOLSET_VERSION,
                    Jsonb(["CREATED", "AUTHENTICATED", "CONTEXT_BOUND", "ACCEPTED"]),
                    now,
                    now,
                ),
            )
            row = await cursor.fetchone()
            if row is not None:
                return _record(row), True

            existing_cursor = await conn.execute(
                """SELECT agent_run_id, state, state_history, policy_version,
                          toolset_version, request_digest, output, failure_code
                   FROM ai_intelligence.agent_runs
                   WHERE client_id = %s AND idempotency_key = %s
                   FOR UPDATE""",
                (client_id, idempotency_key),
            )
            existing_row = await existing_cursor.fetchone()
            if existing_row is not None:
                existing = _record(existing_row)
                if existing.request_digest != request_digest:
                    raise AgentRunStoreError("IDEMPOTENCY_CONFLICT")
                return existing, False

            replay_cursor = await conn.execute(
                "SELECT 1 FROM ai_intelligence.agent_runs WHERE assertion_jti = %s",
                (assertion_id,),
            )
            if await replay_cursor.fetchone() is not None:
                raise AgentRunStoreError("ACTOR_ASSERTION_REPLAY")
            raise AgentRunStoreError("IDEMPOTENCY_CONFLICT")

    async def finish(
        self,
        *,
        agent_run_id: str,
        state: str,
        state_history: tuple[str, ...],
        output: dict[str, Any] | Any | None,
        failure_code: str | None,
        now: datetime,
    ) -> AgentRunRecord:
        async with await psycopg.AsyncConnection.connect(self._database_url) as conn:
            cursor = await conn.execute(
                """UPDATE ai_intelligence.agent_runs
                   SET state = %s, state_history = %s, output = %s,
                       failure_code = %s, updated_at = %s
                   WHERE agent_run_id = %s AND state = 'ACCEPTED'
                   RETURNING agent_run_id, state, state_history, policy_version,
                             toolset_version, request_digest, output, failure_code""",
                (
                    state,
                    Jsonb(list(state_history)),
                    Jsonb(dict(output)) if output is not None else None,
                    failure_code,
                    now,
                    agent_run_id,
                ),
            )
            row = await cursor.fetchone()
        if row is None:
            raise AgentRunStoreError("RUN_IN_PROGRESS")
        return _record(row)

    async def get_authorized(
        self,
        *,
        agent_run_id: str,
        actor_subject: str,
        world_id: str,
        run_id: str,
        branch_id: str,
    ) -> AgentRunRecord | None:
        """Return only a run whose persisted actor and exact context all match."""
        async with await psycopg.AsyncConnection.connect(self._database_url) as conn:
            cursor = await conn.execute(
                """SELECT agent_run_id, state, state_history, policy_version,
                          toolset_version, request_digest, output, failure_code
                   FROM ai_intelligence.agent_runs
                   WHERE agent_run_id = %s
                     AND actor_subject = %s
                     AND world_id = %s
                     AND run_id = %s
                     AND branch_id = %s""",
                (agent_run_id, actor_subject, world_id, run_id, branch_id),
            )
            row = await cursor.fetchone()
        return _record(row) if row is not None else None


def _record(row: Any) -> AgentRunRecord:
    state_history = row[2]
    output = row[6]
    return AgentRunRecord(
        agent_run_id=str(row[0]),
        state=cast(str, row[1]),
        state_history=tuple(cast(list[str], state_history)),
        policy_version=cast(str, row[3]),
        toolset_version=cast(str, row[4]),
        request_digest=cast(str, row[5]).strip(),
        output=cast(dict[str, Any] | None, output),
        failure_code=cast(str | None, row[7]),
    )
