"""cap.log/v1 wiring for the workflow history API and worker (WP-AUTO-006)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import IO

from cap_observability.telemetry import Telemetry, configure

SERVICE = "automation-service"
SERVICE_VERSION = "0.1.0"


def configure_history_telemetry(
    *,
    environ: Mapping[str, str] | None = None,
    stream: IO[str] | None = None,
) -> Telemetry:
    """Install structured logging, plus OTLP export when an endpoint is set."""
    return configure(SERVICE, SERVICE_VERSION, environ=environ, stream=stream)
