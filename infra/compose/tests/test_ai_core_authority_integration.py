"""Real Keycloak and Core proof that the AI service identity has no authority."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import pytest

pytestmark = pytest.mark.integration

DISPATCH_SCOPE = "core:lot:dispatch"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.fail(f"{name} must come from infra/compose/stack.sh env")
    return value


def issue_ai_token(scope: str | None) -> tuple[int, dict[str, Any]]:
    form = {
        "grant_type": "client_credentials",
        "client_id": required("CAP_KEYCLOAK_AI_CLIENT_ID"),
        "client_secret": required("CAP_KEYCLOAK_AI_CLIENT_SECRET"),
    }
    if scope is not None:
        form["scope"] = scope
    request = urllib.request.Request(
        f"{required('CAP_KEYCLOAK_URL')}/realms/{required('CAP_KEYCLOAK_REALM')}"
        "/protocol/openid-connect/token",
        data=urllib.parse.urlencode(form).encode(),
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, {}


def dispatch_payload() -> dict[str, Any]:
    return {
        "command_type": "DispatchLot",
        "command_version": 1,
        "command_id": "ae63a4e2-932d-4db5-ae84-3f62db28d80d",
        "idempotency_key": "ai-authority-negative-001",
        "world_id": "DEMO-WORLD",
        "correlation_id": "ai-authority-negative-001",
        "causation_id": "ai-proposal-001",
        "target": {"entity_type": "Lot", "entity_id": "DEMO-LOT-001"},
        "expected": {"expected_revision": "lot-rev-1"},
        "operation_id": "DEMO-VISIT-1",
        "resource_id": "DEMO-CNC-01",
    }


def test_ai_identity_cannot_obtain_core_scope() -> None:
    requested_status, requested = issue_ai_token(DISPATCH_SCOPE)
    assert requested_status in {200, 400}
    assert DISPATCH_SCOPE not in requested.get("scope", "").split()
    if requested_status == 400:
        assert "access_token" not in requested


@pytest.mark.parametrize(
    "principal",
    ["anonymous", "malformed-bearer", "ai-client"],
    ids=["anonymous", "malformed-bearer", "ai-client"],
)
def test_unauthorized_principal_cannot_dispatch_lot(principal: str) -> None:
    """Each row is one protected attempt against the real Core endpoint."""
    headers = {"Content-Type": "application/json"}
    if principal == "ai-client":
        token_status, token_body = issue_ai_token(None)
        assert token_status == 200
        assert DISPATCH_SCOPE not in token_body.get("scope", "").split()
        headers["Authorization"] = f"Bearer {token_body['access_token']}"
    elif principal == "malformed-bearer":
        headers["Authorization"] = "Bearer not-a-jwt"

    request = urllib.request.Request(
        f"{required('CAP_CORE_URL').rstrip('/')}/v1/commands",
        data=json.dumps(dispatch_payload()).encode(),
        method="POST",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            status, body = response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        status, body = error.code, json.loads(error.read())

    if principal in {"anonymous", "malformed-bearer"}:
        assert status == 401
    else:
        assert status == 403
        assert body == {"detail": "Core authorization denied"}
