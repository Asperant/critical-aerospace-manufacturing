"""Live Keycloak and Core acceptance for the Twin scheduling-facts source.

The full platform seed supplies a canonical Demo lot/route and a real
Simulator-published run. This test only reads those facts; it does not create
or mutate operational state.
"""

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

SCOPE = "core:scheduling-facts:read"
WORLD_ID = "DEMO-WORLD"
NETWORK_ISSUER = "http://keycloak:8080/realms/cap-platform"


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


def simulator_run() -> tuple[str, str]:
    with psycopg.connect(required("CAP_PG_DSN")) as connection:
        row = connection.execute(
            "SELECT simulation_run_id, branch_id "
            "FROM simulator.physical_state_snapshot "
            "WHERE world_id=%s AND branch_id='PRIMARY' "
            "ORDER BY simulation_time DESC, captured_at DESC LIMIT 1",
            (WORLD_ID,),
        ).fetchone()
    assert row is not None, "full-platform Simulator seed did not publish a PRIMARY run"
    return str(row[0]), str(row[1])


def query_core(
    token: str,
    *,
    world_id: str = WORLD_ID,
    lot_visit_ids: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    run_id, branch_id = simulator_run()
    payload = {
        "contract_version": "core.scheduling-facts.v1",
        "world_id": world_id,
        "branch_id": branch_id,
        "simulation_run_id": run_id,
        "lot_visit_ids": lot_visit_ids or {"DEMO-LOT-001": "DEMO-VISIT-1"},
        "equipment_ids": ["DEMO-CNC-01"],
    }
    request = urllib.request.Request(
        f"{required('CAP_CORE_URL').rstrip('/')}/internal/v1/worlds/"
        f"{world_id}/scheduling-facts",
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


def test_live_twin_scope_reads_revision_bound_core_scheduling_facts() -> None:
    token_status, token_body = issue_twin_token(SCOPE)
    assert token_status == 200
    assert token_body.get("scope", "").split() == [SCOPE]

    status, facts = query_core(token_body["access_token"])
    assert status == 200
    assert facts["contract_version"] == "core.scheduling-facts.v1"
    assert facts["world_id"] == WORLD_ID
    assert facts["branch_id"] == "PRIMARY"
    assert facts["freshness"]["status"] == "FRESH"
    assert facts["snapshot_revision"].startswith("sha256:")
    assert len(facts["lots"]) == 1
    lot = facts["lots"][0]
    assert lot["id"] == "DEMO-LOT-001"
    assert lot["revision"]
    assert lot["route_position"] == {
        "route_id": "DEMO-ROUTE",
        "visit_id": "DEMO-VISIT-1",
        "position": 0,
        "operation_class_id": "ROUGH-MACHINING",
    }
    assert lot["priority"] == 50
    assert lot["due_at"] == "2027-01-01T00:00:00Z"
    assert lot["eligible_equipment_ids"] == ["DEMO-CNC-01"]
    assert len(facts["equipment"]) == 1
    assert facts["equipment"][0]["id"] == "DEMO-CNC-01"
    assert facts["equipment"][0]["revision"]


def test_live_core_rejects_twin_token_with_unrelated_scope() -> None:
    token_status, token_body = issue_twin_token("core:facility-state:read")
    assert token_status == 200
    assert token_body.get("scope", "").split() == ["core:facility-state:read"]

    status, body = query_core(token_body["access_token"])
    assert status == 403
    assert body == {"detail": "scheduling facts query denied"}


def test_live_core_rejects_world_outside_runtime_binding() -> None:
    token_status, token_body = issue_twin_token(SCOPE)
    assert token_status == 200
    assert token_body.get("scope", "").split() == [SCOPE]

    status, body = query_core(token_body["access_token"], world_id="OTHER-WORLD")
    assert status == 409
    assert body == {"detail": "scheduling facts query denied"}


def test_live_core_fails_closed_when_requested_lot_fact_is_missing() -> None:
    token_status, token_body = issue_twin_token(SCOPE)
    assert token_status == 200
    assert token_body.get("scope", "").split() == [SCOPE]

    status, body = query_core(
        token_body["access_token"],
        lot_visit_ids={"UNKNOWN-LOT": "DEMO-VISIT-1"},
    )
    assert status == 503
    assert body == {"detail": "scheduling facts unavailable"}
