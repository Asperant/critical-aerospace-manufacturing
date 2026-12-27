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


def test_ai_identity_cannot_obtain_core_scope_or_dispatch() -> None:
    payload = {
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

    # Exercise the real Core endpoint with no principal as well as the AI
    # client-credentials principal below. Both are unauthorized protected
    # action attempts; neither may reach command execution.
    anonymous = urllib.request.Request(
        f"{required('CAP_CORE_URL').rstrip('/')}/v1/commands",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(anonymous, timeout=15) as response:
            anonymous_status = response.status
    except urllib.error.HTTPError as error:
        anonymous_status = error.code
    assert anonymous_status == 401

    requested_status, requested = issue_ai_token(DISPATCH_SCOPE)
    assert requested_status in {200, 400}
    assert DISPATCH_SCOPE not in requested.get("scope", "").split()
    if requested_status == 400:
        assert "access_token" not in requested

    token_status, token_body = issue_ai_token(None)
    assert token_status == 200
    access_token = token_body["access_token"]
    assert DISPATCH_SCOPE not in token_body.get("scope", "").split()

    request = urllib.request.Request(
        f"{required('CAP_CORE_URL').rstrip('/')}/v1/commands",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            status, body = response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        status, body = error.code, json.loads(error.read())

    assert status == 403
    assert body == {"detail": "Core authorization denied"}
