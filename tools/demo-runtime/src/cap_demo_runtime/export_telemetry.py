"""Telemetry around the Core-bound history export CLIs (WP-SIM-007).

Only the correlation id, export path, contract version, outcome, duration and
event count are emitted: never arguments, URLs, Core payloads, records or
exception text.
"""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from manufacturing_simulator.observability import (
    configure_simulator_telemetry,
    correlation,
    record_history_export,
    traced_operation,
)
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

_CONTRACT_VERSION = "3"
# httpx logs every request URL at INFO, which the installed root handler would emit.
_URL_LOGGERS = ("httpx", "httpcore")


@dataclass
class ExportObservation:
    """Filled in by the export as soon as its event count is known."""

    event_count: int = 0


@contextmanager
def observed_export(export_path: str) -> Iterator[ExportObservation]:
    """Log, trace and measure one export; any failure propagates unchanged."""
    telemetry = configure_simulator_telemetry(stream=sys.stderr)
    url_loggers = [logging.getLogger(name) for name in _URL_LOGGERS]
    levels = [logger.level for logger in url_loggers]
    for logger in url_loggers:
        logger.setLevel(logging.WARNING)
    try:
        cid = correlation()
        observation = ExportObservation()
        failure: BaseException | None = None
        started = time.perf_counter()
        with traced_operation(
            "simulator.history_export",
            correlation_id=cid,
            attributes={
                "contract_version": _CONTRACT_VERSION,
                "export_path": export_path,
            },
        ):
            try:
                yield observation
            except BaseException as exc:
                # Held until the span closes: a span records exception messages.
                failure = exc
                trace.get_current_span().set_status(Status(StatusCode.ERROR))
            record_history_export(
                correlation_id=cid,
                contract_version=_CONTRACT_VERSION,
                export_path=export_path,
                outcome="SUCCEEDED" if failure is None else "FAILED",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                event_count=observation.event_count,
                error_code=(
                    None if failure is None else "SIMULATOR_HISTORY_EXPORT_ERROR"
                ),
            )
        if failure is not None:
            raise failure
    finally:
        for logger, level in zip(url_loggers, levels, strict=True):
            logger.setLevel(level)
        telemetry.shutdown()
