"""Live Keycloak/Core acceptance for authenticated Twin event-history replay."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import httpx
import psycopg
import pytest
from cap_demo_runtime.config import Settings
from operational_twin.core_event_history_http import CoreEventHistoryHttpSource
from operational_twin.postgres_projection import PostgresProjectionStore
from operational_twin.rebuild import TwinRebuildJob
from psycopg import Connection
from psycopg.rows import DictRow, dict_row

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
    assert page["simulation_run_id"]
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


class _PublishedCoreTransport(httpx.BaseTransport):
    """Route the allowed Compose hostname to Core's host-published test port."""

    def __init__(self, published_url: str) -> None:
        self._published_url = httpx.URL(published_url)
        if self._published_url.host not in {"127.0.0.1", "localhost"}:
            raise ValueError("published Core endpoint must use loopback")
        self._client = httpx.Client(timeout=20.0, trust_env=False)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        mapped_url = request.url.copy_with(
            scheme=self._published_url.scheme,
            host=self._published_url.host,
            port=self._published_url.port,
        )
        mapped_request = httpx.Request(
            request.method,
            mapped_url,
            headers=request.headers,
            content=request.read(),
            extensions=request.extensions,
        )
        return self._client.send(mapped_request, stream=True)

    def close(self) -> None:
        self._client.close()


def test_live_full_and_partial_twin_rebuild_uses_authenticated_core_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAP_ENVIRONMENT_CLASS", "DEMO")
    monkeypatch.setenv("CAP_CORE_PRIVATE_INTERNAL_HTTP", "true")
    settings = Settings.from_env()
    assert settings.world_id == WORLD_ID
    with psycopg.connect(required("CAP_PG_DSN")) as connection:
        source_scope = connection.execute(
            "SELECT simulation_run_id, branch_id "
            "FROM simulator.physical_state_snapshot WHERE world_id=%s "
            "AND branch_id='PRIMARY' ORDER BY simulation_time DESC, captured_at DESC LIMIT 1",
            (WORLD_ID,),
        ).fetchone()
    assert source_scope is not None, "simulator seed did not publish a PRIMARY run"

    class _LiveTwinCredentials:
        def access_token(self, *, audience: str, scope: str) -> str:
            assert audience == "manufacturing-core"
            assert scope == SCOPE
            status, body = issue_twin_token(scope)
            assert status == 200
            token = body.get("access_token")
            assert isinstance(token, str) and token
            return token

    client = httpx.Client(
        base_url="http://demo-core:8081",
        transport=_PublishedCoreTransport(required("CAP_CORE_URL")),
        timeout=20.0,
    )
    source = CoreEventHistoryHttpSource(
        client=client,
        credentials=_LiveTwinCredentials(),
        core_audience="manufacturing-core",
        allow_private_internal_http=(
            settings.core_private_internal_http
            and os.environ.get("CAP_ENVIRONMENT_CLASS") == "DEMO"
        ),
    )

    def connect() -> Connection[DictRow]:
        return Connection[DictRow].connect(
            required("CAP_PG_DSN"), row_factory=dict_row, connect_timeout=10
        )

    store = PostgresProjectionStore(settings.consumer_scope)
    job = TwinRebuildJob(connect=connect, store=store, source=source)
    try:
        full = job.run(
            mode="FULL",
            world_id=WORLD_ID,
            simulation_run_id=str(source_scope[0]),
            branch_id=str(source_scope[1]),
            page_size=25,
        )
        assert full.events_seen > 0
        assert full.final_event_id is not None

        partial = job.run(
            mode="PARTIAL",
            world_id=WORLD_ID,
            simulation_run_id=str(source_scope[0]),
            branch_id=str(source_scope[1]),
            page_size=25,
        )
        assert partial.checkpoint_event_id == full.final_event_id
        assert partial.mode == "PARTIAL"

        with psycopg.connect(required("CAP_PG_DSN")) as connection:
            revision = connection.execute(
                "SELECT status FROM twin.projection_revision "
                "WHERE world_id=%s AND branch_id=%s",
                (WORLD_ID, str(source_scope[1])),
            ).fetchone()
            rebuilding = connection.execute(
                "SELECT 1 FROM twin.rebuild_state WHERE world_id=%s AND branch_id=%s",
                (WORLD_ID, str(source_scope[1])),
            ).fetchone()
        assert revision == ("FRESH",)
        assert rebuilding is None
    finally:
        client.close()
