"""WP-OBS-001 runtime telemetry, health, correlation propagation, and OTLP tests."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from cap_observability.standard import check_health_report, check_log_record
from manufacturing_scheduler.cpsat import ProfileMode, SolverProfile, solve
from manufacturing_scheduler.cpsat_problem import (
    Job,
    Machine,
    Operation,
    SchedulingProblem,
)
from manufacturing_scheduler.observability import (
    configure_scheduler_telemetry,
    correlation,
    scheduler_health_report,
)
from manufacturing_scheduler.replanning import (
    Observation,
    Progress,
    ProgressState,
    ReplanPolicy,
    TriggerClass,
    replan,
)
from manufacturing_scheduler.twin_snapshot_http import (
    TwinSchedulingSnapshotHttpClient,
    TwinSnapshotReadError,
)

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT = json.loads(
    (
        ROOT
        / "services/manufacturing-core/contracts/v1/scheduling-snapshot.normal.json"
    ).read_text(encoding="utf-8")
)
NOW = datetime(2026, 10, 27, 8, 1, tzinfo=UTC)


def _tiny_problem() -> SchedulingProblem:
    return SchedulingProblem(
        "tick",
        20,
        (Machine("M1", 1, ()),),
        (Job("J1", (Operation("OP1", 4, ("M1",)),), 0, 10, False),),
    )


def test_scheduler_correlation_and_health_report() -> None:
    with pytest.raises(ValueError):
        correlation("")
    ready = scheduler_health_report(environment="sch-test", correlation_id="sch-h1")
    assert check_health_report(ready) == []
    assert ready["service"] == "scheduler-service"
    assert ready["status"] == "READY"

    degraded = scheduler_health_report(
        environment="sch-test",
        twin_snapshot_status="UNAVAILABLE",
        correlation_id="sch-h2",
    )
    assert check_health_report(degraded) == []
    assert degraded["status"] == "DEGRADED"

    unavail = scheduler_health_report(
        environment="sch-test",
        solver_ready=False,
        correlation_id="sch-h3",
    )
    assert check_health_report(unavail) == []
    assert unavail["status"] == "UNAVAILABLE"


def test_solve_and_twin_client_emit_telemetry_and_propagate_correlation() -> None:
    buf = io.StringIO()
    telemetry = configure_scheduler_telemetry(
        environ={"CAP_ENVIRONMENT_CLASS": "LOCAL", "USER": "tester"},
        stream=buf,
    )
    seen_headers: dict[str, str] = {}

    class Creds:
        def token(self) -> str:
            return "secret-bearer-token-123"

    class Resp:
        def __init__(self, code: int, payload: object) -> None:
            self.status_code = code
            self._payload = payload

        def json(self) -> object:
            return self._payload

    def get(_url: str, **kwargs: Any) -> Resp:
        seen_headers.update(kwargs["headers"])
        return Resp(200, SNAPSHOT)

    try:
        profile = SolverProfile(
            mode=ProfileMode.OPERATIONAL,
            time_limit_seconds=2.0,
            num_workers=1,
            random_seed=7,
        )
        res = solve(_tiny_problem(), profile, correlation_id="sch-solve-1")
        assert res.placements

        client = TwinSchedulingSnapshotHttpClient(
            base_url="http://digital-twin:8082",
            credentials=Creds(),
            get=get,
            clock=lambda: NOW,
        )
        snap = client.read_snapshot("PRIMARY", correlation_id="sch-twin-1")
        assert snap.world_id == "PRIMARY"

        bad_client = TwinSchedulingSnapshotHttpClient(
            base_url="http://digital-twin:8082",
            credentials=Creds(),
            get=lambda *_a, **_k: Resp(403, {}),
            clock=lambda: NOW,
        )
        with pytest.raises(TwinSnapshotReadError):
            bad_client.read_snapshot("PRIMARY", correlation_id="sch-twin-fail")
    finally:
        telemetry.shutdown()

    assert seen_headers["X-Correlation-Id"] == "sch-twin-1"
    raw = buf.getvalue()
    assert "secret-bearer-token-123" not in raw
    records = [json.loads(line) for line in raw.splitlines() if line.strip()]
    for rec in records:
        assert check_log_record(rec) == []
        assert rec["service"] == "scheduler-service"
    assert any(r["event_name"] == "scheduler.solve" for r in records)
    assert any(r["event_name"] == "scheduler.twin_snapshot_read" for r in records)
    assert any(
        r["event_name"] == "scheduler.twin_snapshot_read_failed"
        and r.get("error_code") == "TWIN_SNAPSHOT_DENIED"
        for r in records
    )


def test_replan_and_its_solve_log_the_callers_correlation() -> None:
    buf = io.StringIO()
    telemetry = configure_scheduler_telemetry(
        environ={"CAP_ENVIRONMENT_CLASS": "LOCAL", "USER": "tester"},
        stream=buf,
    )
    policy = ReplanPolicy(
        policy_id="dev-replan",
        version="0.1",
        window_ticks=20,
        cadence_ticks=20,
        freeze_ticks=0,
        freeze_weight=0,
        tardiness_weight=1,
        shift_weight=1,
        machine_change_weight=1,
        accepted=frozenset(TriggerClass),
        solver=SolverProfile(ProfileMode.OPERATIONAL, 2.0, 1, 7),
    )
    progress = (Progress("J1", "OP1", ProgressState.NOT_STARTED),)
    try:
        replan(
            Observation("w1", "r1", 0, _tiny_problem(), progress),
            None,
            (),
            policy,
            correlation_id="sch-replan-1",
        )
    finally:
        telemetry.shutdown()

    records = [json.loads(line) for line in buf.getvalue().splitlines()]
    assert [
        (r["event_name"], r["correlation_id"], r["scheduling_run_id"]) for r in records
    ] == [
        ("scheduler.solve", "sch-replan-1", "sch-replan-1"),
        ("scheduler.replan", "sch-replan-1", "sch-replan-1"),
    ]


def test_scheduler_otlp_runtime_shipping_to_collector() -> None:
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
from manufacturing_scheduler.cpsat import ProfileMode, SolverProfile, solve
from manufacturing_scheduler.cpsat_problem import Job, Machine, Operation, SchedulingProblem
from manufacturing_scheduler.observability import configure_scheduler_telemetry
t = configure_scheduler_telemetry(
    environ={{
        "CAP_ENVIRONMENT_CLASS": "LOCAL",
        "USER": "tester",
        "OTEL_EXPORTER_OTLP_ENDPOINT": {endpoint!r},
    }},
    stream=io.StringIO(),
)
try:
    p = SchedulingProblem(
        "tick",
        20,
        (Machine("M1", 1, ()),),
        (Job("J1", (Operation("OP1", 4, ("M1",)),), 0, 10, False),),
    )
    solve(p, SolverProfile(ProfileMode.OPERATIONAL, 2.0, 1, 7), correlation_id="sch-otlp-1")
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
