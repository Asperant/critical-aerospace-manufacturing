from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Literal, cast

import pytest
from cap_demo_runtime import core_api
from cap_demo_runtime.service_auth import (
    DISPATCH_LOT_CLIENT_ID,
    KEYCLOAK_ISSUER,
    KEYCLOAK_JWKS_URL,
)
from cap_observability.standard import check_health_report, check_log_lines
from cap_service_auth import ServicePrincipal
from fastapi.testclient import TestClient
from manufacturing_core.observability import CoreHealth


def _set_core_service_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAP_SERVICE_AUTH_ISSUER", KEYCLOAK_ISSUER)
    monkeypatch.setenv("CAP_SERVICE_AUTH_JWKS_URL", KEYCLOAK_JWKS_URL)
    monkeypatch.setenv("CAP_SERVICE_AUTH_AUDIENCE", "manufacturing-core")
    monkeypatch.setenv(
        "CAP_SERVICE_AUTH_ALLOWED_CLIENTS",
        f"cap-twin,{DISPATCH_LOT_CLIENT_ID}",
    )


@pytest.mark.parametrize(
    ("database_status", "http_status"),
    [("READY", 200), ("UNAVAILABLE", 503)],
)
def test_core_health_endpoint_reports_database_readiness_and_standard_logs(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    database_status: str,
    http_status: int,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_ENVIRONMENT", "core-demo-test")
    monkeypatch.setenv("CAP_ENVIRONMENT_CLASS", "DEMO")
    monkeypatch.setenv("CAP_RELEASE_ID", "test-0.1.0")
    _set_core_service_auth(monkeypatch)
    monkeypatch.setattr(
        core_api,
        "core_health",
        lambda _dsn, correlation_id: CoreHealth(
            cast(Literal["READY", "UNAVAILABLE"], database_status), correlation_id
        ),
    )

    with TestClient(core_api.create_app()) as client:
        response = client.get("/healthz")

    report = response.json()
    assert response.status_code == http_status
    assert check_health_report(report) == []
    assert report["schema"] == "cap.health/v1"
    assert report["service"] == "manufacturing-core"
    assert report["environment"] == "core-demo-test"
    assert report["status"] == database_status
    assert report["correlation_id"] == response.headers["X-Correlation-Id"]
    lines = capsys.readouterr().out.splitlines()
    assert check_log_lines(lines) == []
    access = next(
        record
        for record in map(json.loads, lines)
        if record["event_name"] == "http.request"
    )
    assert access["correlation_id"] == report["correlation_id"]
    assert access["attributes"]["route"] == "/healthz"


def test_facility_snapshot_route_requires_trusted_service_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_ENVIRONMENT", "core-demo-test")
    monkeypatch.setenv("CAP_ENVIRONMENT_CLASS", "DEMO")
    monkeypatch.setenv("CAP_RELEASE_ID", "test-0.1.0")
    _set_core_service_auth(monkeypatch)

    with TestClient(core_api.create_app()) as client:
        response = client.get(
            "/internal/v1/facility-state-snapshots/DEMO-WORLD",
            params={
                "simulation_run_id": "RUN-1",
                "branch_id": "PRIMARY",
                "as_of_mode": "CURRENT",
            },
            headers={
                "X-Core-Service-Identity": "operations-bff",
                "X-Core-Permissions": "core:facility-state:read",
                "X-Actor-Id": "operator-1",
            },
        )

    assert response.status_code == 401


def test_facility_snapshot_binds_only_verified_service_and_exact_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_ENVIRONMENT", "core-demo-test")
    monkeypatch.setenv("CAP_ENVIRONMENT_CLASS", "DEMO")
    monkeypatch.setenv("CAP_RELEASE_ID", "test-0.1.0")
    _set_core_service_auth(monkeypatch)
    principal = ServicePrincipal(
        client_id="cap-twin",
        subject="service-account-cap-twin",
        audience="manufacturing-core",
        scopes=frozenset({"core:facility-state:read"}),
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )

    class Verifier:
        def verify(self, token: str) -> ServicePrincipal:
            assert token == "valid-service-token"
            return principal

    observed: dict[str, object] = {}

    def query(bound: object, _connection: object) -> object:
        observed["context"] = bound.context  # type: ignore[attr-defined]
        return SimpleNamespace(as_contract=lambda: {"contract_version": "test"})

    class Connection:
        def __enter__(self) -> Connection:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def transaction(self) -> Connection:
            return self

    monkeypatch.setattr(core_api, "core_service_verifier", lambda: Verifier())
    monkeypatch.setattr(core_api, "query_core_facility_state_v1", query)
    monkeypatch.setattr(core_api, "_connect", lambda _settings: Connection())

    with TestClient(core_api.create_app()) as client:
        response = client.get(
            "/internal/v1/facility-state-snapshots/DEMO-WORLD",
            params={
                "simulation_run_id": "RUN-1",
                "branch_id": "PRIMARY",
                "as_of_mode": "CURRENT",
            },
            headers={"Authorization": "Bearer valid-service-token"},
        )

    assert response.status_code == 200
    context = observed["context"]
    assert context.service_identity == "cap-twin"  # type: ignore[attr-defined]
    assert context.authorized_scopes == frozenset(  # type: ignore[attr-defined]
        {"core:facility-state:read"}
    )
    assert context.world_id == "DEMO-WORLD"  # type: ignore[attr-defined]
    assert context.simulation_run_id == "RUN-1"  # type: ignore[attr-defined]
    assert context.branch_id == "PRIMARY"  # type: ignore[attr-defined]


def test_facility_snapshot_rejects_service_without_exact_capability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_ENVIRONMENT", "core-demo-test")
    monkeypatch.setenv("CAP_ENVIRONMENT_CLASS", "DEMO")
    monkeypatch.setenv("CAP_RELEASE_ID", "test-0.1.0")
    _set_core_service_auth(monkeypatch)
    principal = ServicePrincipal(
        client_id="cap-twin",
        subject="service-account-cap-twin",
        audience="manufacturing-core",
        scopes=frozenset({"core:other:read"}),
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )

    class Verifier:
        def verify(self, _token: str) -> ServicePrincipal:
            return principal

    monkeypatch.setattr(core_api, "core_service_verifier", lambda: Verifier())
    with TestClient(core_api.create_app()) as client:
        response = client.get(
            "/internal/v1/facility-state-snapshots/DEMO-WORLD",
            params={"as_of_mode": "CURRENT"},
            headers={"Authorization": "Bearer valid-service-token"},
        )

    assert response.status_code == 403


def test_core_continues_the_callers_w3c_trace(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """WP-OBS-002: Core is internal, so its request runs in the caller's trace."""
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider

    # A recording SDK, as in a service; scoped to this test so later tests in the
    # same process keep the no-op default.
    monkeypatch.setattr(trace, "_TRACER_PROVIDER", TracerProvider())  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setenv("CAP_ENVIRONMENT", "core-demo-test")
    monkeypatch.setenv("CAP_ENVIRONMENT_CLASS", "DEMO")
    monkeypatch.setenv("CAP_RELEASE_ID", "test-0.1.0")
    _set_core_service_auth(monkeypatch)
    monkeypatch.setattr(
        core_api,
        "core_health",
        lambda _dsn, correlation_id: CoreHealth("READY", correlation_id),
    )
    carried = "0af7651916cd43dd8448eb211c80319c"

    with TestClient(core_api.create_app()) as client:
        client.get(
            "/healthz",
            headers={"traceparent": f"00-{carried}-b7ad6b7169203331-01"},
        )

    access = next(
        record
        for record in map(json.loads, capsys.readouterr().out.splitlines())
        if record["event_name"] == "http.request"
    )
    assert access["trace_id"] == carried
    assert access["span_id"] != "b7ad6b7169203331"
