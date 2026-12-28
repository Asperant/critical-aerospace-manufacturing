"""WP-OBS-001 runtime telemetry, health, redaction, and OTLP export tests."""

from __future__ import annotations

import io
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from cap_observability.standard import check_health_report, check_log_record
from manufacturing_simulator import (
    EventSpec,
    ExecutionContext,
    HandlerExecutionError,
    Kernel,
    KernelScenarioConfig,
    ScenarioEngine,
    ScheduledEvent,
)
from manufacturing_simulator.observability import (
    configure_simulator_telemetry,
    correlation,
    simulator_health_report,
)


def _world(scenario_id: str, seed: int = 7, kind: str = "tick", horizon: int = 10):
    return ScenarioEngine([kind]).initialize(
        KernelScenarioConfig(
            scenario_id=scenario_id,
            scenario_version="1.0.0",
            seed=seed,
            simulator_version="0.1.0",
            horizon=horizon,
        )
    )


def test_simulator_correlation_rejects_invalid_values() -> None:
    with pytest.raises(ValueError):
        correlation("bad\nvalue")
    assert correlation("sim-run-1") == "sim-run-1"


def test_simulator_health_report_conforms_to_cap_health_v1() -> None:
    ready = simulator_health_report(environment="sim-test", correlation_id="sim-h1")
    assert check_health_report(ready) == []
    assert ready["service"] == "manufacturing-simulator"
    assert ready["status"] == "READY"

    degraded = simulator_health_report(
        environment="sim-test", kernel_failed=True, correlation_id="sim-h2"
    )
    assert check_health_report(degraded) == []
    assert degraded["status"] == "DEGRADED"

    unavail = simulator_health_report(
        environment="sim-test", registry_ready=False, correlation_id="sim-h3"
    )
    assert check_health_report(unavail) == []
    assert unavail["status"] == "UNAVAILABLE"


def test_kernel_run_emits_cap_log_v1_and_redacts_secrets() -> None:
    buf = io.StringIO()
    telemetry = configure_simulator_telemetry(
        environ={"CAP_ENVIRONMENT_CLASS": "LOCAL", "USER": "tester"},
        stream=buf,
    )
    try:
        world = _world("sim-run", seed=42)
        kernel = Kernel(world, handlers={"tick": lambda _e, _c: None})
        kernel.schedule(EventSpec(time=3, kind="tick"))
        res = kernel.run(until=10, max_events=5)
        assert res.processed == 1
        logging.getLogger("manufacturing_simulator").info(
            "secret Bearer super-secret-token-value",
            extra={
                "event_name": "simulator.audit_check",
                "correlation_id": "sim-run:1.0.0:seed-42",
                "attributes": {"api_key": "must-drop", "safe": "ok"},
            },
        )
    finally:
        telemetry.shutdown()

    lines = [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]
    for rec in lines:
        assert check_log_record(rec) == []
        assert rec["service"] == "manufacturing-simulator"
        assert rec["service_version"] == "0.1.0"
    sim_lines = [
        rec for rec in lines if str(rec.get("event_name", "")).startswith("simulator.")
    ]
    assert len(sim_lines) >= 2
    for rec in sim_lines:
        assert rec["correlation_id"] == "sim-run:1.0.0:seed-42"
    assert sim_lines[0]["event_name"] == "simulator.run"
    assert sim_lines[0]["simulation_run_id"] == "sim-run:1.0.0:seed-42"
    assert "super-secret-token-value" not in json.dumps(sim_lines[-1])
    assert "api_key" not in json.dumps(sim_lines[-1])


def test_kernel_failure_records_error_telemetry() -> None:
    buf = io.StringIO()
    telemetry = configure_simulator_telemetry(
        environ={"CAP_ENVIRONMENT_CLASS": "LOCAL", "USER": "tester"},
        stream=buf,
    )
    try:
        world = _world("sim-fail", seed=7, kind="boom")

        def boom(_ev: ScheduledEvent, _ctx: ExecutionContext) -> None:
            raise RuntimeError("handler boom")

        kernel = Kernel(world, handlers={"boom": boom})
        kernel.schedule(EventSpec(time=1, kind="boom"))
        with pytest.raises(HandlerExecutionError):
            kernel.run(until=10, max_events=5)
    finally:
        telemetry.shutdown()

    lines = [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]
    assert any(
        rec["event_name"] == "simulator.run_failed"
        and rec.get("error_code") == "SIMULATOR_RUN_FAILED"
        for rec in lines
    )


def test_simulator_otlp_runtime_shipping_to_collector() -> None:
    import subprocess
    import sys

    received: dict[str, list[bytes]] = {
        "/v1/logs": [],
        "/v1/traces": [],
        "/v1/metrics": [],
    }

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            received.setdefault(self.path, []).append(body)
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}"
    code = f"""
import io
from manufacturing_simulator import EventSpec, Kernel, KernelScenarioConfig, ScenarioEngine
from manufacturing_simulator.observability import configure_simulator_telemetry
t = configure_simulator_telemetry(
    environ={{
        "CAP_ENVIRONMENT_CLASS": "LOCAL",
        "USER": "tester",
        "OTEL_EXPORTER_OTLP_ENDPOINT": {endpoint!r},
    }},
    stream=io.StringIO(),
)
try:
    w = ScenarioEngine(["noop"]).initialize(
        KernelScenarioConfig("sim-otlp", "1.0.0", 11, "0.1.0", 5)
    )
    k = Kernel(w, handlers={{"noop": lambda _e, _c: None}})
    k.schedule(EventSpec(time=1, kind="noop"))
    k.run(until=5, max_events=5)
finally:
    t.shutdown()
"""
    try:
        res = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=False
        )
        assert res.returncode == 0, res.stderr
    finally:
        server.shutdown()
        server.server_close()

    assert received["/v1/logs"], "expected OTLP log export"
    assert received["/v1/traces"], "expected OTLP trace span export"
    assert received["/v1/metrics"], "expected OTLP metrics export"
