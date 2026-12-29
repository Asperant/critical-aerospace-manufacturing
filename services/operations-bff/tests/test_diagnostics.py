"""Diagnostics view: identity and capability health (WP-UI-009, TEST-UI-009-001)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from cap_observability.system_health import Target
from fastapi.testclient import TestClient
from operations_bff.api import create_app
from operations_bff.config import COOKIE_NAME, CookieSettings
from operations_bff.diagnostics import DiagnosticsService
from operations_bff.session import (
    AuthenticatedIdentity,
    InMemorySessionStore,
    SessionManager,
)
from test_contract_v1 import validator_for

NOW = datetime(2026, 12, 11, 8, 0, 0, tzinfo=UTC)
IDENTITY = AuthenticatedIdentity("U-1", "Operator", ("ops-controller",), "ENV-1")
RESOURCE = {
    "service.name": "operations-bff",
    "deployment.environment.name": "integration-host",
    "cap.environment.class": "INTEGRATION",
    "cap.release.id": "0.1.0",
}


def report(status: str) -> bytes:
    return json.dumps(
        {
            "schema": "cap.health/v1",
            "service": "manufacturing-core",
            "environment": "integration-host",
            "status": status,
            "live": True,
            "checked_at": "2026-12-11T08:00:00.000Z",
            "checks": [
                {
                    "name": "database",
                    "kind": "dependency",
                    "criticality": "REQUIRED",
                    "status": status,
                }
            ],
        }
    ).encode()


def fetcher(responses: dict[str, tuple[int, bytes] | Exception]) -> Any:
    calls: list[str] = []

    def fetch(url: str, timeout: float) -> tuple[int, bytes]:
        calls.append(url)
        result = responses[url]
        if isinstance(result, Exception):
            raise result
        return result

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


CORE = Target("manufacturing-core", "REQUIRED", "http", url="http://core/healthz")
TWIN = Target("digital-twin-service", "REQUIRED", "docker", container="twin-1")
SCHED = Target("scheduler-service", "DEGRADABLE", "none")


def service(
    responses: dict[str, tuple[int, bytes] | Exception],
    targets: list[Target] | None = None,
    resource: dict[str, str] | None = None,
) -> DiagnosticsService:
    return DiagnosticsService(
        resource or RESOURCE,
        targets if targets is not None else [CORE, SCHED],
        fetch=fetcher(responses),
        clock=lambda: NOW,
    )


def statuses(view: dict[str, Any]) -> dict[str, str]:
    return {item["deployable"]: item["status"] for item in view["capabilities"]}


def test_view_reports_identity_and_capabilities() -> None:
    view = service({"http://core/healthz": (200, report("READY"))}).view()
    validator_for("diagnostics.schema.json").validate(view)
    assert view["environment"] == {
        "environment_id": "integration-host",
        "environment_class": "INTEGRATION",
    }
    assert view["release"] == {
        "status": "KNOWN",
        "release_id": "0.1.0",
        "bff_version": "0.1.0",
    }
    assert view["generated_at"] == "2026-12-11T08:00:00.000Z"
    assert statuses(view) == {
        "operations-bff": "READY",
        "manufacturing-core": "READY",
        "scheduler-service": "NO_DATA",
    }
    assert view["system_status"] == "DEGRADED"  # NO_DATA is never healthy


def test_missing_release_identity_is_unknown_not_guessed() -> None:
    resource = {k: v for k, v in RESOURCE.items() if k != "cap.release.id"}
    view = service(
        {"http://core/healthz": (200, report("READY"))}, resource=resource
    ).view()
    assert (
        view["release"]["status"] == "UNKNOWN" and view["release"]["release_id"] is None
    )
    validator_for("diagnostics.schema.json").validate(view)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ((503, report("UNAVAILABLE")), "UNAVAILABLE"),
        ((200, report("DEGRADED")), "DEGRADED"),
        ((200, b"not json"), "UNAVAILABLE"),
        (ConnectionRefusedError(), "UNAVAILABLE"),
    ],
)
def test_required_capability_loss_is_visible(
    response: tuple[int, bytes] | Exception, expected: str
) -> None:
    view = service({"http://core/healthz": response}, targets=[CORE]).view()
    assert statuses(view)["manufacturing-core"] == expected
    assert view["system_status"] == expected
    validator_for("diagnostics.schema.json").validate(view)


def test_bff_never_inspects_containers() -> None:
    view = service({}, targets=[TWIN]).view()
    twin = next(
        c for c in view["capabilities"] if c["deployable"] == "digital-twin-service"
    )
    assert twin["status"] == "NO_DATA" and "not observable" in twin["detail"]
    assert view["system_status"] == "NO_DATA"


def test_bff_does_not_list_itself_as_a_target() -> None:
    with pytest.raises(ValueError, match="reports itself"):
        service({}, targets=[Target("operations-bff", "REQUIRED", "none")])


def rig(diagnostics: DiagnosticsService | None) -> TestClient:
    manager = SessionManager(InMemorySessionStore())
    app = create_app(
        manager,
        cookie=CookieSettings(same_site="lax"),
        clock=lambda: NOW,
        diagnostics=diagnostics,
    )
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    client.cookies.set(COOKIE_NAME, manager.create(IDENTITY, NOW).session_id)
    return client


def test_route_requires_a_session_and_is_not_cached() -> None:
    client = rig(service({"http://core/healthz": (200, report("READY"))}))
    response = client.get("/v1/diagnostics")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    validator_for("diagnostics.schema.json").validate(response.json())
    client.cookies.clear()
    anonymous = client.get("/v1/diagnostics")
    assert anonymous.status_code == 401
    assert "capabilities" not in anonymous.text


def test_route_absent_without_targets() -> None:
    assert rig(None).get("/v1/diagnostics").status_code == 404
