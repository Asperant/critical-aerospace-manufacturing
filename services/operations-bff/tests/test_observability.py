"""Structured access logging, correlation propagation and the health surface."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from io import StringIO
from typing import Any

import pytest
from cap_observability.standard import check_health_report, check_log_lines
from cap_observability.telemetry import configure
from fakes_overview import from_fixture
from fastapi.testclient import TestClient
from operations_bff.api import create_app
from operations_bff.config import COOKIE_NAME, CSRF_HEADER, CookieSettings
from operations_bff.observability import (
    ACCESS_LOGGER,
    CORRELATION_HEADER,
    access_record,
    configure_access_log,
    health_body,
    health_environment,
    log_access,
    outcome_of,
)
from operations_bff.overview import OverviewService
from operations_bff.session import (
    AuthenticatedIdentity,
    InMemorySessionStore,
    SessionManager,
)
from test_contract_v1 import operations

NOW = datetime(2026, 10, 23, 9, 0, 5, tzinfo=UTC)
IDENTITY = AuthenticatedIdentity("U-1", "Operator", ("ops-controller",), "ENV-1")


class Rig:
    def __init__(self, *, overview: bool = True) -> None:
        self.core, self.twin, _ = from_fixture()
        self.manager = SessionManager(InMemorySessionStore())
        self.app = create_app(
            self.manager,
            cookie=CookieSettings(same_site="lax"),
            clock=lambda: NOW,
            overview=OverviewService(self.core, [self.twin]) if overview else None,
        )
        self.client = TestClient(
            self.app, base_url="https://testserver", follow_redirects=False
        )
        self.record = self.manager.create(IDENTITY, NOW)
        self.client.cookies.set(COOKIE_NAME, self.record.session_id)


class Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    @property
    def lines(self) -> list[str]:
        return [
            record.getMessage()
            + json.dumps(getattr(record, "attributes", {}), sort_keys=True)
            for record in self.records
        ]


@pytest.fixture
def caplog() -> Iterator[Capture]:
    """Shadows pytest's fixture: attach directly, independent of propagation."""
    handler = Capture()
    logger = logging.getLogger(ACCESS_LOGGER)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield handler
    logger.removeHandler(handler)


def records(captured: Capture) -> list[dict[str, Any]]:
    return [
        {
            "event": "http_request",
            "service": "operations-bff",
            **getattr(record, "attributes", {}),
            "correlation_id": getattr(record, "correlation_id", None),
        }
        for record in captured.records
    ]


def test_every_request_logs_one_structured_record(
    caplog: Capture,
) -> None:
    rig = Rig()
    ok = rig.client.get("/v1/session")
    denied = rig.client.post("/v1/session/logout")
    missing = rig.client.get("/nowhere?token=SECRET-QUERY")
    logged = records(caplog)
    assert [r["status"] for r in logged] == [200, 403, 404]
    assert [r["outcome"] for r in logged] == ["success", "client_error", "client_error"]
    assert [r["operation_id"] for r in logged] == ["getSession", "logout", None]
    assert [r["route"] for r in logged] == [
        "/v1/session",
        "/v1/session/logout",
        "unmatched",
    ]
    for record, response in zip(logged, (ok, denied, missing), strict=True):
        assert record["event"] == "http_request"
        assert record["service"] == "operations-bff"
        assert isinstance(record["duration_ms"], float) and record["duration_ms"] >= 0
        assert record["correlation_id"] == response.headers[CORRELATION_HEADER]
        assert re.fullmatch(r"[0-9a-f]{32}", record["correlation_id"])
    assert len({r["correlation_id"] for r in logged}) == 3


def test_logs_never_carry_secrets_queries_or_identity(
    caplog: Capture,
) -> None:
    rig = Rig()
    rig.client.get("/v1/overview?world_id=W-SECRET-WORLD")
    rig.client.post("/v1/session/logout", headers={CSRF_HEADER: rig.record.csrf_token})
    text = "\n".join(caplog.lines)
    for secret in (
        rig.record.session_id,
        rig.record.csrf_token,
        "W-SECRET-WORLD",
        "U-1",
        "Operator",
        "cap_session",
    ):
        assert secret not in text


def test_error_envelopes_and_headers_share_the_logged_correlation_id(
    caplog: Capture,
) -> None:
    rig = Rig()
    rig.client.cookies.clear()
    response = rig.client.get("/v1/session", headers={CORRELATION_HEADER: "mine"})
    assert response.status_code == 401
    (record,) = records(caplog)
    assert response.json()["correlation_id"] == record["correlation_id"]
    assert response.headers[CORRELATION_HEADER] == record["correlation_id"]
    assert record["correlation_id"] != "mine"  # never taken from the browser


def test_the_correlation_id_reaches_the_read_ports_and_the_overview_meta() -> None:
    rig = Rig()
    response = rig.client.get("/v1/overview?world_id=W-1")
    assert response.status_code == 200
    expected = response.headers[CORRELATION_HEADER]
    assert response.json()["meta"]["correlation_id"] == expected
    assert [q.correlation_id for q in rig.core.queries] == [expected]
    assert [q.correlation_id for q in rig.twin.queries] == [expected]


def test_a_server_error_is_logged_as_such(caplog: Capture) -> None:
    rig = Rig()
    rig.core.down = True
    assert rig.client.get("/v1/overview?world_id=W-1").status_code == 503
    (record,) = records(caplog)
    assert record["status"] == 503
    assert record["outcome"] == "server_error"
    assert record["operation_id"] == "getManufacturingOverview"


def test_health_surface_needs_no_session_and_makes_no_backend_call() -> None:
    rig = Rig()
    rig.client.cookies.clear()
    response = rig.client.get("/healthz")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    health = response.json()
    assert check_health_report(health) == []
    assert health["schema"] == "cap.health/v1"
    assert health["service"] == "operations-bff"
    assert health["environment"] == health_environment()
    assert health["status"] == "READY" and health["live"] is True
    assert health["correlation_id"] == response.headers[CORRELATION_HEADER]
    checks = {check["name"]: check for check in health["checks"]}
    assert checks["session"]["status"] == "READY"
    assert checks["login"]["status"] == "UNAVAILABLE"
    assert checks["overview"]["status"] == "READY"
    assert checks["facility_state"]["status"] == "UNAVAILABLE"
    assert checks["approval_center"]["status"] == "UNAVAILABLE"
    assert rig.core.queries == [] and rig.twin.queries == []
    assert rig.client.post("/healthz").status_code == 405


def test_health_reports_disabled_capabilities_truthfully() -> None:
    report = health_body(environment="test", login=True, overview=False)
    assert check_health_report(report) == []
    assert {check["name"]: check["status"] for check in report["checks"]} == {
        "session": "READY",
        "login": "READY",
        "overview": "UNAVAILABLE",
        "facility_state": "UNAVAILABLE",
        "test_auth": "READY",
        "approval_center": "UNAVAILABLE",
        "incident_timeline": "UNAVAILABLE",
        "diagnostics": "UNAVAILABLE",
    }
    bare = Rig(overview=False).client.get("/healthz").json()
    assert {check["name"]: check["status"] for check in bare["checks"]}[
        "overview"
    ] == "UNAVAILABLE"


def test_health_is_not_a_browser_contract_operation() -> None:
    paths = {path for path, _, _ in operations().values()}
    assert "/healthz" not in paths


def test_outcome_classification() -> None:
    assert [outcome_of(s) for s in (200, 204, 302, 400, 401, 404, 500, 503)] == [
        "success",
        "success",
        "success",
        "client_error",
        "client_error",
        "client_error",
        "server_error",
        "server_error",
    ]
    record = access_record(
        method="GET",
        route="/x",
        operation_id=None,
        status=204,
        duration_ms=1.23456,
        correlation_id="c",
    )
    assert record["duration_ms"] == 1.235


def test_access_log_configuration_is_idempotent() -> None:
    logger = logging.getLogger(ACCESS_LOGGER)
    logger.handlers[:] = []
    configure_access_log()
    configure_access_log()
    assert logger.handlers == []
    assert logger.propagate is True


def test_access_logs_use_the_shared_cap_log_standard() -> None:
    stream = StringIO()
    telemetry = configure(
        "operations-bff",
        "0.1.0",
        environ={"CAP_ENVIRONMENT": "bff-test", "CAP_ENVIRONMENT_CLASS": "LOCAL"},
        stream=stream,
    )
    try:
        log_access(
            access_record(
                method="GET",
                route="/v1/session",
                operation_id="getSession",
                status=200,
                duration_ms=1.5,
                correlation_id="0123456789abcdef0123456789abcdef",
            )
        )
    finally:
        telemetry.shutdown()
    (line,) = stream.getvalue().splitlines()
    assert check_log_lines([line]) == []
    record = json.loads(line)
    assert record["event_name"] == "http.request"
    assert record["service"] == "operations-bff"
    assert record["environment"] == "bff-test"
    assert record["correlation_id"] == "0123456789abcdef0123456789abcdef"
    assert record["attributes"] == {
        "method": "GET",
        "route": "/v1/session",
        "operation_id": "getSession",
        "status": 200,
        "outcome": "success",
        "duration_ms": 1.5,
    }


def test_the_browser_edge_never_adopts_a_browser_supplied_trace() -> None:
    """WP-OBS-002: every BFF request starts its own trace; backend calls carry it."""
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        trace.set_tracer_provider(TracerProvider())  # a recording SDK, as in a service
    from cap_observability.propagation import current_trace_id

    seen: list[str | None] = []

    class TraceCapture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(current_trace_id())

    handler = TraceCapture(logging.INFO)
    logger = logging.getLogger(ACCESS_LOGGER)
    logger.addHandler(handler)
    try:
        rig = Rig()
        forged = "0af7651916cd43dd8448eb211c80319c"
        rig.client.get(
            "/healthz", headers={"traceparent": f"00-{forged}-b7ad6b7169203331-01"}
        )
        rig.client.get("/healthz")
    finally:
        logger.removeHandler(handler)
    assert len(seen) == 2
    assert all(seen) and forged not in seen
    assert seen[0] != seen[1]
