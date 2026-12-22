"""Live Keycloak/Core acceptance for authenticated Twin event-history replay."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import psycopg
import pytest

pytestmark = pytest.mark.integration

SCOPE = "core:event-history:read"
WORLD_ID = "DEMO-WORLD"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.fail(f"{name} must come from infra/compose/stack.sh env")
    return value


def issue_twin_token(scope: str) -> tuple[int, dict[str, Any]]:
    form = {
        "grant_type": "client_credentials",
        "client_id": required("CAP_KEYCLOAK_TWIN_CLIENT_ID"),
        "client_secret": required("CAP_KEYCLOAK_TWIN_CLIENT_SECRET"),
        "scope": scope,
    }
    url = (
        f"{required('CAP_KEYCLOAK_URL')}/realms/{required('CAP_KEYCLOAK_REALM')}"
        "/protocol/openid-connect/token"
    )
    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(form).encode(),
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Host": "keycloak:8080",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, {}


def query_core(token: str, *, world_id: str = WORLD_ID, cursor=None):
    with psycopg.connect(required("CAP_PG_DSN")) as connection:
        source = connection.execute(
            "SELECT simulation_run_id, branch_id "
            "FROM simulator.physical_state_snapshot "
            "WHERE world_id=%s AND branch_id='PRIMARY' "
            "ORDER BY simulation_time DESC, captured_at DESC LIMIT 1",
            (WORLD_ID,),
        ).fetchone()
    assert (
        source is not None
    ), "full-platform Simulator seed did not publish a PRIMARY run"
    payload = {
        "contract_version": "core.event-history.v1",
        "world_id": world_id,
        "simulation_run_id": str(source[0]),
        "branch_id": str(source[1]),
        "limit": 1,
    }
    if cursor is not None:
        payload["cursor"] = cursor
    request = urllib.request.Request(
        f"{required('CAP_CORE_URL').rstrip('/')}/internal/v1/worlds/"
        f"{world_id}/event-history/query",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_live_twin_reads_a_bounded_core_event_history_page() -> None:
    token_status, token_body = issue_twin_token(SCOPE)
    assert token_status == 200
    assert token_body.get("scope", "").split() == [SCOPE]

    status, page = query_core(token_body["access_token"])
    assert status == 200
    assert page["contract_version"] == "core.event-history.v1"
    assert page["world_id"] == WORLD_ID
    assert page["simulation_run_id"] == "DEMO-RUN-1"
    assert page["branch_id"] == "PRIMARY"
    assert len(page["records"]) <= 1
    assert isinstance(page["has_more"], bool)
    if page["has_more"]:
        cursor = page["next_cursor"]
        next_status, next_page = query_core(token_body["access_token"], cursor=cursor)
        assert next_status == 200
        assert next_page["replay_boundary"] == page["replay_boundary"]
        assert next_page["world_id"] == page["world_id"]


def test_live_core_rejects_twin_token_with_unrelated_scope() -> None:
    token_status, token_body = issue_twin_token("core:facility-state:read")
    assert token_status == 200
    assert token_body.get("scope", "").split() == ["core:facility-state:read"]

    status, body = query_core(token_body["access_token"])
    assert status == 403
    assert body == {"detail": "event history query denied"}


def test_live_core_rejects_world_outside_runtime_binding() -> None:
    token_status, token_body = issue_twin_token(SCOPE)
    assert token_status == 200
    assert token_body.get("scope", "").split() == [SCOPE]

    status, body = query_core(token_body["access_token"], world_id="OTHER-WORLD")
    assert status == 409
    assert body == {"detail": "event history query denied"}
