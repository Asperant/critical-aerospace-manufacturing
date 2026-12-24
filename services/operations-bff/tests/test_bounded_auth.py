"""Test-auth prohibition in formal environments (WP-SEC-006, TEST-SEC-006-001).

TEST-SEC-TESTAUTH-NEG: FR-SEC-008 / NFR-SEC-006.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from operations_bff.api import create_app
from operations_bff.bounded_auth import (
    FORMAL_CLASSES,
    MARKER_HEADER,
    PERMITTED_CLASSES,
    REQUEST_VARIABLE,
    BoundedTestAuth,
    TestAuthRefused,
    refuse_requested_test_auth,
)
from operations_bff.config import CookieSettings
from operations_bff.session import InMemorySessionStore, SessionManager

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
SRC = Path(__file__).resolve().parents[1] / "src"


def test_formal_and_permitted_classes_cover_every_environment_class() -> None:
    from cap_observability.standard import ENVIRONMENT_CLASSES

    assert set(ENVIRONMENT_CLASSES) == FORMAL_CLASSES | PERMITTED_CLASSES
    assert not FORMAL_CLASSES & PERMITTED_CLASSES


@pytest.mark.parametrize("environment_class", sorted(FORMAL_CLASSES) + ["", "PROD"])
def test_test_auth_cannot_be_constructed_in_formal_or_unknown_classes(
    environment_class: str,
) -> None:
    with pytest.raises(TestAuthRefused, match="prohibited"):
        BoundedTestAuth(environment_class, "component tests")


def test_test_auth_needs_a_purpose_and_counts_uses() -> None:
    with pytest.raises(TestAuthRefused, match="purpose"):
        BoundedTestAuth("CI_EPHEMERAL", " ")
    mode = BoundedTestAuth("CI_EPHEMERAL", "component tests")
    assert mode.uses == 0
    mode.record_use()
    mode.record_use()
    assert mode.uses == 2


@pytest.mark.parametrize("environment_class", sorted(FORMAL_CLASSES))
def test_startup_refuses_requested_test_auth_in_formal_runs(
    environment_class: str,
) -> None:
    for value in ("1", "0", ""):
        environ = {"CAP_ENVIRONMENT_CLASS": environment_class, REQUEST_VARIABLE: value}
        with pytest.raises(TestAuthRefused, match="formal"):
            refuse_requested_test_auth(environ)


def test_shipped_entrypoint_has_no_test_auth_anywhere() -> None:
    with pytest.raises(TestAuthRefused, match="no test-auth adapter"):
        refuse_requested_test_auth(
            {"CAP_ENVIRONMENT_CLASS": "LOCAL", REQUEST_VARIABLE: "1"}
        )
    refuse_requested_test_auth({"CAP_ENVIRONMENT_CLASS": "DEMO"})  # not requested: fine


def test_process_entrypoint_refuses_before_reading_configuration() -> None:
    """The real factory stops a formal process even with no other settings."""
    environ = {
        "PATH": os.environ.get("PATH", ""),
        "CAP_ENVIRONMENT_CLASS": "DEMO",
        REQUEST_VARIABLE: "1",
    }
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from operations_bff.main import create_app; create_app()"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe, str(SRC)],
        capture_output=True,
        text=True,
        env=environ,
        check=False,
    )
    assert result.returncode != 0
    assert "TestAuthRefused" in result.stderr and "formal DEMO" in result.stderr


def client(test_auth: BoundedTestAuth | None) -> TestClient:
    app = create_app(
        SessionManager(InMemorySessionStore()),
        cookie=CookieSettings(same_site="lax"),
        clock=lambda: NOW,
        health_environment_id="ci",
        test_auth=test_auth,
    )
    return TestClient(app, base_url="https://testserver")


def test_enabled_test_auth_is_visibly_marked_and_reported() -> None:
    mode = BoundedTestAuth("CI_EPHEMERAL", "component tests")
    mode.record_use()
    response = client(mode).get("/healthz")
    assert response.headers[MARKER_HEADER] == "ENABLED"
    assert client(mode).get("/v1/session").headers[MARKER_HEADER] == "ENABLED"
    check = {c["name"]: c for c in response.json()["checks"]}["test_auth"]
    assert check["status"] == "DEGRADED"
    assert check["detail"] == "ENABLED bounded test mode (CI_EPHEMERAL); uses=1"


def test_shipped_app_reports_zero_test_auth_uses() -> None:
    response = client(None).get("/healthz")
    assert MARKER_HEADER not in response.headers
    check = {c["name"]: c for c in response.json()["checks"]}["test_auth"]
    assert (check["status"], check["detail"]) == ("READY", "disabled; uses=0")
