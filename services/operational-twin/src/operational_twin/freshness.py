"""Persist recoverable Twin freshness changes observed at the broker boundary."""

from __future__ import annotations

from threading import RLock
from typing import Any

from .postgres_projection import PostgresProjectionStore
from .projector import Projector


class ProjectionFreshnessMonitor:
    """Translate connection and JetStream backlog observations into freshness.

    A recoverable disconnect or pending delivery is ``DEGRADED``. The store
    keeps unresolved sequence gaps ``STALE`` until reconciliation completes.
    """

    def __init__(
        self,
        *,
        connect: Any,
        projection_store: PostgresProjectionStore,
        projector: Projector,
    ) -> None:
        self._connect = connect
        self._projection_store = projection_store
        self._projector = projector
        self._lock = RLock()
        self._degraded = False
        self._pending = 0
        self._ack_pending = 0

    def is_degraded(self) -> bool:
        with self._lock:
            return self._degraded

    @property
    def event_lag(self) -> int:
        """Return the last observed JetStream pending plus unacknowledged count."""
        with self._lock:
            return self._pending + self._ack_pending

    def observe(
        self,
        *,
        connected: bool,
        pending: int | None = None,
        ack_pending: int | None = None,
    ) -> None:
        """Persist current transport freshness from a JetStream observation."""
        if type(connected) is not bool:
            raise ValueError("connected must be a boolean")
        if pending is not None and (type(pending) is not int or pending < 0):
            raise ValueError("pending must be a nonnegative integer or None")
        if ack_pending is not None and (
            type(ack_pending) is not int or ack_pending < 0
        ):
            raise ValueError("ack_pending must be a nonnegative integer or None")

        lag_known = pending is not None and ack_pending is not None
        degraded = (
            not connected
            or not lag_known
            or (pending or 0) > 0
            or (ack_pending or 0) > 0
        )
        with self._lock:
            if connected and lag_known:
                assert pending is not None and ack_pending is not None
                self._pending = pending
                self._ack_pending = ack_pending
            self._degraded = degraded
            world_id = self._projector.state.world_id
            branch_id = self._projector.state.branch_id
            with self._connect() as connection, connection.transaction():
                if degraded:
                    self._projection_store.mark_degraded(
                        connection, world_id=world_id, branch_id=branch_id
                    )
                else:
                    self._projection_store.mark_fresh(
                        connection, world_id=world_id, branch_id=branch_id
                    )
