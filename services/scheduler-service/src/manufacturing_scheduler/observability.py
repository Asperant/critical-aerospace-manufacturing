"""Structured telemetry, tracing, and readiness checks for scheduler-service (WP-OBS-001)."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import IO, Any
from uuid import uuid4

from cap_observability.health import Check, Status
from cap_observability.health import health_report as build_health_report
from cap_observability.telemetry import Telemetry, configure

SERVICE = "scheduler-service"
SERVICE_VERSION = "0.1.0"
LOGGER = logging.getLogger("manufacturing_scheduler")
CORRELATION_HEADER = "X-Correlation-Id"
_CORRELATION_RE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_SOLVE_HIST: Any = None
_SOLVE_COUNTER: Any = None
_REPLAN_HIST: Any = None
_TWIN_HIST: Any = None


def configure_scheduler_telemetry(
    *,
    environ: Mapping[str, str] | None = None,
    stream: IO[str] | None = None,
    level: int = logging.INFO,
) -> Telemetry:
    """Install cap.log/v1 logging and optional OTLP tracing/metrics exporters."""
    return configure(
        SERVICE, SERVICE_VERSION, environ=environ, stream=stream, level=level
    )


def correlation(value: str | None = None) -> str:
    """Validate or allocate a cap.log/v1 correlation identifier."""
    if value is None:
        return uuid4().hex
    if not _CORRELATION_RE.fullmatch(value):
        raise ValueError("invalid correlation ID")
    return value


def _safe_correlation(value: str | None) -> str:
    if value is not None and _CORRELATION_RE.fullmatch(value):
        return value
    return uuid4().hex


def trace_context_headers(correlation_id: str) -> dict[str, str]:
    """Return correlation header plus W3C traceparent when an active span exists."""
    headers: dict[str, str] = {CORRELATION_HEADER: correlation_id}
    try:
        from opentelemetry import trace
    except ImportError:  # pragma: no cover
        return headers
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        flags = "01" if ctx.trace_flags.sampled else "00"
        headers["traceparent"] = f"00-{ctx.trace_id:032x}-{ctx.span_id:016x}-{flags}"
    return headers


@contextmanager
def traced_operation(
    name: str,
    *,
    correlation_id: str | None = None,
    attributes: Mapping[str, str | int | float | bool] | None = None,
) -> Iterator[None]:
    """Run inside an OpenTelemetry span when opentelemetry-api is active."""
    try:
        from opentelemetry import trace
    except ImportError:  # pragma: no cover
        yield
        return
    tracer = trace.get_tracer(SERVICE)
    with tracer.start_as_current_span(name) as span:
        if correlation_id and _CORRELATION_RE.fullmatch(correlation_id):
            span.set_attribute("cap.correlation_id", correlation_id)
        if attributes:
            for key, val in attributes.items():
                span.set_attribute(key, val)
        yield


def _ensure_metrics() -> tuple[Any, Any, Any, Any]:
    global _SOLVE_HIST, _SOLVE_COUNTER, _REPLAN_HIST, _TWIN_HIST
    if _SOLVE_HIST is None:
        from opentelemetry import metrics

        meter = metrics.get_meter(SERVICE)
        _SOLVE_HIST = meter.create_histogram(
            "scheduler.solve.duration",
            unit="s",
            description="Duration of CP-SAT scheduling solves",
        )
        _SOLVE_COUNTER = meter.create_counter(
            "scheduler.solves",
            unit="1",
            description="Count of CP-SAT scheduling solves",
        )
        _REPLAN_HIST = meter.create_histogram(
            "scheduler.replan.duration",
            unit="s",
            description="Duration of replanning decisions",
        )
        _TWIN_HIST = meter.create_histogram(
            "scheduler.twin_snapshot_read.duration",
            unit="s",
            description="Duration of authenticated Twin snapshot reads",
        )
    return _SOLVE_HIST, _SOLVE_COUNTER, _REPLAN_HIST, _TWIN_HIST


def record_solve(
    *,
    correlation_id: str,
    mode: str,
    status: str,
    jobs: int,
    machines: int,
    duration_ms: float,
    error_code: str | None = None,
) -> None:
    """Emit structured solve telemetry without problem payloads or secrets."""
    cid = _safe_correlation(correlation_id)
    hist, counter, _, _ = _ensure_metrics()
    metric_attrs = {"mode": mode, "status": status}
    hist.record(max(0.0, duration_ms) / 1000.0, metric_attrs)
    counter.add(1, metric_attrs)
    extra: dict[str, Any] = {
        "event_name": "scheduler.solve"
        if error_code is None
        else "scheduler.solve_failed",
        "correlation_id": cid,
        "scheduling_run_id": cid,
        "attributes": {
            "mode": mode,
            "status": status,
            "jobs": jobs,
            "machines": machines,
            "duration_ms": round(max(0.0, duration_ms), 3),
        },
    }
    if error_code is not None:
        extra["error_code"] = error_code
        LOGGER.error("Scheduler solve failed", extra=extra)
    else:
        LOGGER.info("Scheduler solve finished", extra=extra)


def record_replan(
    *,
    correlation_id: str,
    world_id: str | None,
    action: str,
    feasible: bool,
    trigger_count: int,
    duration_ms: float,
    error_code: str | None = None,
) -> None:
    """Emit structured replanning telemetry."""
    cid = _safe_correlation(correlation_id)
    _, _, hist, _ = _ensure_metrics()
    hist.record(
        max(0.0, duration_ms) / 1000.0, {"action": action, "feasible": feasible}
    )
    extra: dict[str, Any] = {
        "event_name": (
            "scheduler.replan" if error_code is None else "scheduler.replan_failed"
        ),
        "correlation_id": cid,
        "scheduling_run_id": cid,
        "attributes": {
            "action": action,
            "feasible": feasible,
            "trigger_count": trigger_count,
            "duration_ms": round(max(0.0, duration_ms), 3),
        },
    }
    if world_id and _CORRELATION_RE.fullmatch(world_id):
        extra["world_id"] = world_id
    if error_code is not None:
        extra["error_code"] = error_code
        LOGGER.error("Scheduler replan failed", extra=extra)
    else:
        LOGGER.info("Scheduler replan finished", extra=extra)


def record_twin_snapshot_read(
    *,
    correlation_id: str,
    world_id: str | None,
    outcome: str,
    duration_ms: float,
    error_code: str | None = None,
) -> None:
    """Emit credential-free telemetry for authenticated Twin snapshot reads."""
    cid = _safe_correlation(correlation_id)
    _, _, _, hist = _ensure_metrics()
    hist.record(max(0.0, duration_ms) / 1000.0, {"outcome": outcome})
    extra: dict[str, Any] = {
        "event_name": (
            "scheduler.twin_snapshot_read"
            if error_code is None
            else "scheduler.twin_snapshot_read_failed"
        ),
        "correlation_id": cid,
        "attributes": {
            "outcome": outcome,
            "duration_ms": round(max(0.0, duration_ms), 3),
        },
    }
    if world_id and _CORRELATION_RE.fullmatch(world_id):
        extra["world_id"] = world_id
    if error_code is not None:
        extra["error_code"] = error_code
        LOGGER.error("Twin snapshot read failed", extra=extra)
    else:
        LOGGER.info("Twin snapshot read completed", extra=extra)


def scheduler_health_report(
    *,
    environment: str,
    solver_ready: bool | None = None,
    twin_snapshot_status: Status | None = "READY",
    database_status: Status | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Build a cheap cap.health/v1 readiness report for scheduler-service.

    A runtime states only the dependencies it has: ``None`` leaves that check out.
    """
    if solver_ready is None:
        try:
            from ortools.sat.python import cp_model

            solver_ok = hasattr(cp_model, "CpSolver")
        except Exception:
            solver_ok = False
    else:
        solver_ok = solver_ready
    solver_status: Status = "READY" if solver_ok else "UNAVAILABLE"
    checks = [
        Check(
            "ortools-solver",
            "capability",
            "REQUIRED",
            solver_status,
            detail="OR-Tools CP-SAT scheduling solver",
        ),
    ]
    if twin_snapshot_status is not None:
        checks.append(
            Check(
                "twin-snapshot-client",
                "dependency",
                "DEGRADABLE",
                twin_snapshot_status,
                detail="Authenticated Twin scheduling-snapshot read dependency",
            )
        )
    if database_status is not None:
        checks.append(
            Check(
                "postgres-scheduler",
                "dependency",
                "REQUIRED",
                database_status,
                detail="Scheduler candidate plan store read access",
            )
        )
    return build_health_report(
        SERVICE,
        environment,
        checks,
        correlation_id=correlation_id,
    )
