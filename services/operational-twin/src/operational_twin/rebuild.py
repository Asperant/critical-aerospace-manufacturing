"""Full rebuild and checkpoint catch-up for one explicit Twin projection scope."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from .nats_consumer import decode_projection_event
from .projector import ApplyResult, Projector

RebuildMode = Literal["FULL", "PARTIAL"]


class RebuildStore(Protocol):
    consumer_scope: str

    def begin_rebuild(
        self, _connection: Any, *, world_id: str, branch_id: str, full: bool
    ) -> str | None: ...

    def restore_projector(
        self, _connection: Any, *, world_id: str, branch_id: str
    ) -> Projector: ...

    def apply(
        self, _connection: Any, _projector: Projector, event: Any, *, keep_stale: bool
    ) -> ApplyResult: ...

    def finish_rebuild(
        self, _connection: Any, *, world_id: str, branch_id: str
    ) -> None: ...


class RebuildSource(Protocol):
    def pages(
        self,
        *,
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
        limit: int,
        after_event_id: str | None,
    ) -> Iterator[Mapping[str, Any]]: ...


class TwinRebuildError(RuntimeError):
    """A replay could not prove complete, ordered reconstruction."""


@dataclass(frozen=True)
class RebuildReport:
    mode: RebuildMode
    world_id: str
    simulation_run_id: str
    branch_id: str
    events_seen: int
    events_applied: int
    checkpoint_event_id: str | None
    final_event_id: str | None
    elapsed_seconds: float


class TwinRebuildJob:
    """Replay only Core history into the existing scoped Twin projection.

    A session advisory lock serializes live Twin delivery against replay for the
    exact projection scope. The persistent projection is marked STALE until all
    pages up to Core's fixed replay boundary have been applied and checked.
    """

    def __init__(
        self,
        *,
        connect: Callable[[], Any],
        store: RebuildStore,
        source: RebuildSource,
    ) -> None:
        self._connect = connect
        self._store = store
        self._source = source

    def run(
        self,
        *,
        mode: RebuildMode,
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
        page_size: int = 100,
    ) -> RebuildReport:
        if mode not in {"FULL", "PARTIAL"}:
            raise TwinRebuildError("REBUILD_MODE_INVALID")
        if any(
            not isinstance(value, str) or not value.strip()
            for value in (world_id, simulation_run_id, branch_id)
        ):
            raise TwinRebuildError("REBUILD_SCOPE_REQUIRED")
        if type(page_size) is not int or not 1 <= page_size <= 250:
            raise TwinRebuildError("REBUILD_PAGE_SIZE_INVALID")

        started = datetime.now(UTC)
        connection = self._connect()
        lock_key = json.dumps(
            [self._store.consumer_scope, world_id, branch_id],
            ensure_ascii=True,
            separators=(",", ":"),
        )
        try:
            connection.autocommit = True
            connection.execute(
                "SELECT pg_advisory_lock(hashtextextended(%s, 0))", (lock_key,)
            )
            with connection.transaction():
                checkpoint = self._store.begin_rebuild(
                    connection,
                    world_id=world_id,
                    branch_id=branch_id,
                    full=(mode == "FULL"),
                )
                if mode == "PARTIAL" and checkpoint is None:
                    raise TwinRebuildError("PARTIAL_REBUILD_CHECKPOINT_REQUIRED")
                projector = self._store.restore_projector(
                    connection, world_id=world_id, branch_id=branch_id
                )

            events_seen = 0
            events_applied = 0
            final_event_id: str | None = checkpoint
            for page in self._source.pages(
                world_id=world_id,
                simulation_run_id=simulation_run_id,
                branch_id=branch_id,
                limit=page_size,
                after_event_id=checkpoint,
            ):
                for record in page["records"]:
                    event_id = record["event"].get("event_id")
                    if not isinstance(event_id, str) or not event_id.strip():
                        raise TwinRebuildError("CORE_EVENT_ID_REQUIRED")
                    source_event = record["event"]
                    payload = source_event.get("payload")
                    if not isinstance(payload, dict):
                        raise TwinRebuildError("CORE_EVENT_PAYLOAD_REQUIRED")
                    envelope = {
                        name: value
                        for name, value in source_event.items()
                        if name != "payload"
                    }
                    event = decode_projection_event(
                        json.dumps(
                            {"envelope": envelope, "payload": payload},
                            separators=(",", ":"),
                        ).encode(),
                        expected_world_id=world_id,
                        expected_branch_id=branch_id,
                    )
                    with connection.transaction():
                        outcome = self._store.apply(
                            connection, projector, event, keep_stale=True
                        )
                    events_seen += 1
                    if outcome.outcome == "PROCESSED":
                        events_applied += 1
                    final_event_id = event_id

            with connection.transaction():
                self._store.finish_rebuild(
                    connection, world_id=world_id, branch_id=branch_id
                )
            elapsed = (datetime.now(UTC) - started).total_seconds()
            return RebuildReport(
                mode=mode,
                world_id=world_id,
                simulation_run_id=simulation_run_id,
                branch_id=branch_id,
                events_seen=events_seen,
                events_applied=events_applied,
                checkpoint_event_id=checkpoint,
                final_event_id=final_event_id,
                elapsed_seconds=elapsed,
            )
        except TwinRebuildError:
            raise
        except Exception as exc:
            # The scoped projection remains marked STALE; an operator can retry
            # partial catch-up from its durable checkpoint or run a full rebuild.
            raise TwinRebuildError("REBUILD_INCOMPLETE") from exc
        finally:
            try:
                connection.execute(
                    "SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (lock_key,)
                )
            finally:
                connection.close()
