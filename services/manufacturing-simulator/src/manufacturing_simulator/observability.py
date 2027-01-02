"""Structured telemetry and readiness checks for manufacturing-simulator (WP-OBS-001)."""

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

SERVICE = "manufacturing-simulator"
SERVICE_VERSION = "0.1.0"
LOGGER = logging.getLogger("manufacturing_simulator")
_CORRELATION_RE = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_SIM_RUN_HIST: Any = None
_SIM_RUN_COUNTER: Any = None
_SIM_EXPORT_HIST: Any = None
_SIM_EXPORT_COUNTER: Any = None


def configure_simulator_telemetry(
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
    if value is not None:
        normalized = value.replace("/", ":")
        if _CORRELATION_RE.fullmatch(normalized):
            return normalized
    return uuid4().hex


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
    global _SIM_RUN_HIST, _SIM_RUN_COUNTER, _SIM_EXPORT_HIST, _SIM_EXPORT_COUNTER
    if _SIM_RUN_HIST is None:
        from opentelemetry import metrics

        meter = metrics.get_meter(SERVICE)
        _SIM_RUN_HIST = meter.create_histogram(
            "simulator.run.duration",
            unit="s",
            description="Duration of deterministic simulator kernel runs",
        )
        _SIM_RUN_COUNTER = meter.create_counter(
            "simulator.runs",
            unit="1",
            description="Count of deterministic simulator kernel runs",
        )
        _SIM_EXPORT_HIST = meter.create_histogram(
            "simulator.history_export.duration",
            unit="s",
            description="Duration of synthetic operational history exports",
        )
        _SIM_EXPORT_COUNTER = meter.create_counter(
            "simulator.history_exports",
            unit="1",
            description="Count of synthetic operational history exports",
        )
    return _SIM_RUN_HIST, _SIM_RUN_COUNTER, _SIM_EXPORT_HIST, _SIM_EXPORT_COUNTER


def record_simulation_run(
    *,
    correlation_id: str,
    outcome: str,
    duration_ms: float,
    processed: int,
    termination: str | None = None,
    error_code: str | None = None,
) -> None:
    """Emit structured simulation lifecycle telemetry without domain payloads."""
    cid = _safe_correlation(correlation_id)
    hist, counter, _, _ = _ensure_metrics()
    metric_attrs = {"outcome": outcome}
    hist.record(max(0.0, duration_ms) / 1000.0, metric_attrs)
    counter.add(1, metric_attrs)
    extra: dict[str, Any] = {
        "event_name": "simulator.run" if error_code is None else "simulator.run_failed",
        "correlation_id": cid,
        "simulation_run_id": cid,
        "attributes": {
            "outcome": outcome,
            "processed_events": processed,
            "duration_ms": round(max(0.0, duration_ms), 3),
            **({"termination": termination} if termination is not None else {}),
        },
    }
    if error_code is not None:
        extra["error_code"] = error_code
        LOGGER.error("Simulator run failed", extra=extra)
    else:
        LOGGER.info("Simulator run finished", extra=extra)


def record_history_export(
    *,
    correlation_id: str,
    contract_version: str,
    outcome: str,
    duration_ms: float,
    event_count: int = 0,
    error_code: str | None = None,
    export_path: str | None = None,
) -> None:
    """Emit structured telemetry for synthetic operational-history exports."""
    cid = _safe_correlation(correlation_id)
    _, _, hist, counter = _ensure_metrics()
    metric_attrs = {"contract_version": contract_version, "outcome": outcome}
    hist.record(max(0.0, duration_ms) / 1000.0, metric_attrs)
    counter.add(1, metric_attrs)
    extra: dict[str, Any] = {
        "event_name": (
            "simulator.history_export"
            if error_code is None
            else "simulator.history_export_failed"
        ),
        "correlation_id": cid,
        "attributes": {
            "contract_version": contract_version,
            "outcome": outcome,
            "event_count": event_count,
            "duration_ms": round(max(0.0, duration_ms), 3),
            **({"export_path": export_path} if export_path is not None else {}),
        },
    }
    if error_code is not None:
        extra["error_code"] = error_code
        LOGGER.error("Simulator history export failed", extra=extra)
    else:
        LOGGER.info("Simulator history export completed", extra=extra)


def simulator_health_report(
    *,
    environment: str,
    registry_ready: bool | None = None,
    kernel_failed: bool = False,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Build a cheap cap.health/v1 readiness report for manufacturing-simulator."""
    if registry_ready is None:
        try:
            from manufacturing_simulator.scenario_library import (
                SCENARIO_REGISTRY,
                SEED_SET_REGISTRY,
            )

            reg_ok = bool(SCENARIO_REGISTRY.versions()) and bool(
                SEED_SET_REGISTRY.versions()
            )
        except Exception:
            reg_ok = False
    else:
        reg_ok = registry_ready
    reg_status: Status = "READY" if reg_ok else "UNAVAILABLE"
    kernel_status: Status = "UNAVAILABLE" if kernel_failed else "READY"
    checks = [
        Check(
            "scenario-registry",
            "capability",
            "REQUIRED",
            reg_status,
            detail="Immutable scenario and seed registry availability",
        ),
        Check(
            "simulation-kernel",
            "readiness",
            "DEGRADABLE",
            kernel_status,
            detail="Discrete-event simulation kernel state",
        ),
    ]
    return build_health_report(
        SERVICE,
        environment,
        checks,
        correlation_id=correlation_id,
    )
