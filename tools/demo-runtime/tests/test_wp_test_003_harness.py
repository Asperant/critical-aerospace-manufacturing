"""Tests for WP-TEST-003 execution harness, HTTP client, and evidence collector.

Component-level HTTP/TestClient verification only: uses in-process Core FastAPI
app with an isolated lot store to verify AV-SCEN-04 negative/fresh logic and
fail-closed partial evidence collection; does not claim live-stack acceptance.
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from typing import Any

import httpx
import pytest
from cap_demo_runtime import core_api
from cap_demo_runtime.wp_test_003 import evaluate_scenario_report
from cap_demo_runtime.wp_test_003_harness import (
    AuthenticatedHttpClient,
    ServiceEndpointConfig,
    collect_partial_scenario_evidence,
    evaluate_wp_test_003_bundle,
    execute_av_scen_04,
)
from fastapi.testclient import TestClient

MAIN_SHA = "052f7695edb5c3b9da6e52f11315a08c72cf4bc6"


def test_endpoint_config_from_env() -> None:
    cfg = ServiceEndpointConfig.from_env(
        {
            "CAP_CORE_URL": "http://core.local:8081/",
            "CAP_AI_TWIN_BASE_URL": "http://twin.local:8083/",
            "CAP_AI_SIMULATOR_BASE_URL": "http://sim.local:8085/",
            "CAP_AI_URL": "http://ai.local:8086/",
            "CAP_VISION_QUERY_URL": "http://vision.local:8084/",
            "CAP_SERVICE_AUTH_TOKEN_URL": "http://kc.local:8080/token",
            "CAP_WORLD_ID": "WORLD-X",
        }
    )
    assert cfg.core_url == "http://core.local:8081"
    assert cfg.twin_api_url == "http://twin.local:8083"
    assert cfg.simulator_api_url == "http://sim.local:8085"
    assert cfg.ai_url == "http://ai.local:8086"
    assert cfg.vision_query_url == "http://vision.local:8084"
    assert cfg.world_id == "WORLD-X"


def test_authenticated_http_client_caches_client_credentials_token() -> None:
    token_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        if request.url.path == "/token":
            token_calls += 1
            return httpx.Response(200, json={"access_token": "tok-abc"})
        if request.url.path == "/v1/check":
            assert request.headers["Authorization"] == "Bearer tok-abc"
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    with AuthenticatedHttpClient(
        keycloak_token_url="http://auth.test/token",
        transport=httpx.MockTransport(handler),
    ) as client:
        tok1 = client.fetch_client_credentials_token(
            client_id="c1", client_secret="s1", scope="core:read"
        )
        tok2 = client.fetch_client_credentials_token(
            client_id="c1", client_secret="s1", scope="core:read"
        )
        assert tok1 == tok2 == "tok-abc"
        assert token_calls == 1
        status, body, _ = client.request_json(
            "GET", "http://core.test/v1/check", bearer_token=tok1
        )
        assert status == 200
        assert body == {"ok": True}


class _MemoryCoreConnection:
    def __init__(self, lots: dict[str, dict[str, object]]) -> None:
        self._lots = lots
        self._last_lot: dict[str, object] | None = None

    def transaction(self):
        return nullcontext()

    def execute(self, sql: str, params: tuple[object, ...] = ()):
        if "SELECT l.id, l.revision" in sql:
            lot_id = str(params[0])
            self._last_lot = self._lots.get(lot_id)
            return self
        return self

    def fetchone(self):
        return self._last_lot


class _MemoryRepository:
    lots: dict[str, dict[str, object]] = {}

    def __init__(self, _conn: object) -> None:
        pass

    def get(self, _model: object, lot_id: str):
        return self.lots.get(lot_id)

    def insert(self, lot: Any) -> None:
        lot_id = str(lot.id)
        rev = str(lot.revision)
        self.lots[lot_id] = {
            "id": lot_id,
            "revision": rev,
            "lifecycle_state": "IN_PRODUCTION",
            "execution_state": "QUEUED",
            "held": False,
        }


class _FakeOutcome:
    def __init__(self, command, status_val: str, error_code: str | None) -> None:
        from manufacturing_core.commands import EffectVerificationStatus, OutcomeStatus

        self.command_id = command.command_id
        self.outcome_id = command.command_id
        self.status = OutcomeStatus(status_val)
        self.world_id = command.world_id
        self.correlation_id = command.correlation_id
        self.effect_verification = EffectVerificationStatus.NOT_VERIFIED
        self.error_code = error_code
        self.detail = error_code or "ok"


def test_execute_av_scen_04_with_core_app(monkeypatch: pytest.MonkeyPatch) -> None:
    _MemoryRepository.lots = {}

    class _MemoryService:
        def __init__(self, _conn: object) -> None:
            pass

        def place_lot_on_hold(
            self, _perms: object, cmd: Any, *, expected_world_id: str
        ):
            lot_id = cmd.target.entity_id
            lot = _MemoryRepository.lots.get(lot_id)
            expected_rev = cmd.expected.expected_revision
            if lot is None or lot["revision"] != expected_rev:
                return _FakeOutcome(cmd, "REJECTED", "REVISION_CONFLICT")
            lot["held"] = True
            return _FakeOutcome(cmd, "ACCEPTED", None)

    monkeypatch.setenv("CAP_PG_DSN", "postgresql://core.invalid/cap")
    monkeypatch.setattr(core_api, "core_service_verifier", lambda: object())
    monkeypatch.setattr(
        core_api,
        "_connect",
        lambda _s: nullcontext(_MemoryCoreConnection(_MemoryRepository.lots)),
    )
    monkeypatch.setattr(core_api, "CoreRepository", _MemoryRepository)
    monkeypatch.setattr(core_api, "CoreTransitionService", _MemoryService)
    monkeypatch.setattr(core_api, "_event_id", lambda _c, cid: f"evt-{cid}")

    app = core_api.create_app()
    test_client = TestClient(app)

    def _asgi_transport(request: httpx.Request) -> httpx.Response:
        resp = test_client.request(
            request.method,
            request.url.path,
            content=request.content,
            headers=dict(request.headers),
        )
        return httpx.Response(
            resp.status_code, content=resp.content, headers=resp.headers
        )

    cfg = ServiceEndpointConfig(
        core_url="http://testserver",
        twin_api_url="http://testserver",
        simulator_api_url="http://testserver",
        ai_url="http://testserver",
        vision_query_url=None,
        keycloak_token_url=None,
    )
    with AuthenticatedHttpClient(
        transport=httpx.MockTransport(_asgi_transport)
    ) as client:
        report = execute_av_scen_04(
            client=client,
            config=cfg,
            run_id="unit-av04-1",
            source_main_sha=MAIN_SHA,
            runtime_mode="REAL",
        )
    assert report["status"] == "PASS"
    assert report["full_scope"] is True
    evaluation = evaluate_scenario_report(
        "AV-SCEN-04", report, expected_main_sha=MAIN_SHA
    )
    assert evaluation.status == "PASS"
    assert evaluation.missing_checks == ()
    assert evaluation.failed_checks == ()


def test_partial_evidence_collector_never_fakes_full_scope() -> None:
    cfg = ServiceEndpointConfig.from_env({})
    partial = collect_partial_scenario_evidence(
        scenario_id="AV-SCEN-01",
        run_id="partial-1",
        source_main_sha=MAIN_SHA,
        config=cfg,
        observed_checks={
            "core_command": (True, "PlaceLotOnHold accepted", ["core:cmd/1"]),
            "ai_rca": (True, "RCA v2 completed", ["ai:run/1"]),
        },
        external_blockers={
            "scheduler_plan": "Batuhan (WP-SCH-*)",
            "vision_observation": "Selman (WP-VIS-*)",
        },
    )
    assert partial["full_scope"] is False
    assert partial["status"] == "PARTIAL"
    ev = evaluate_scenario_report("AV-SCEN-01", partial, expected_main_sha=MAIN_SHA)
    assert ev.status == "PARTIAL"
    assert "scheduler_plan" in ev.missing_checks
    assert "vision_observation" in ev.missing_checks

    bundle = evaluate_wp_test_003_bundle(
        expected_main_sha=MAIN_SHA,
        reports={"AV-SCEN-01": partial, "AV-SCEN-02": None},
    )
    assert bundle["overall_status"] == "INCOMPLETE"
    assert bundle["acceptance_claim"] == "NONE"
    assert (
        json.loads(json.dumps(bundle))["scenarios"][1]["status"] == "NOT_YET_EXECUTED"
    )
