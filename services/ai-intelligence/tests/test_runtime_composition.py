from __future__ import annotations

import asyncio
import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from ai_intelligence.http_clients import (
    CORE_ORDER_QUERY_SCOPE,
    TWIN_SCHEDULING_SNAPSHOT_SCOPE,
)
from ai_intelligence.runtime_composition import (
    compose_ai_tool_runtime_from_environment,
    compose_authenticated_ai_tool_runtime,
)
from ai_intelligence.tool_registry import (
    ActorContext,
    ToolContext,
    ToolDispatchError,
    ToolResultStatus,
    WorldKind,
)
from ai_intelligence.world_context_v1 import (
    SimulatorWorldContextError,
    SimulatorWorldContextRequestV1,
    SimulatorWorldKindResolverV1,
    map_simulator_world_context_v1,
    parse_simulator_world_context_v1,
)
from cap_service_auth.actor_context import VerifiedActorContext

ROOT = Path(__file__).resolve().parents[3]
ORDER = json.loads(
    (
        ROOT / "services/manufacturing-core/contracts/v1/order-query.normal.json"
    ).read_text(encoding="utf-8")
)
SNAPSHOT = json.loads(
    (
        ROOT
        / "services/manufacturing-core/contracts/v1/scheduling-snapshot.normal.json"
    ).read_text(encoding="utf-8")
)
TRACE_HEADERS = {
    "traceparent": "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01"
}


def _verified_world_actor() -> VerifiedActorContext:
    now = datetime.now(UTC)
    return VerifiedActorContext(
        subject="operator-1",
        roles=frozenset(),
        audience="cap-ai-intelligence",
        world_id="world-1",
        run_id="run-1",
        branch_id="branch-1",
        correlation_id="corr-1",
        assertion_id="assertion-1",
        authenticated_at=now,
        expires_at=now + timedelta(minutes=1),
    )


def _simulator_world_record(world_kind: str, **updates: object) -> dict[str, object]:
    value: dict[str, object] = {
        "world_id": "world-1",
        "world_kind": world_kind,
        "simulation_run_id": "run-1",
        "branch_id": "branch-1",
        "parent_world_id": None,
    }
    value.update(updates)
    return value


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("PRIMARY", WorldKind.PRIMARY),
        ("WHAT_IF", WorldKind.WHAT_IF),
        ("REPLAY", WorldKind.REPLAY),
        ("EVALUATION", WorldKind.EVALUATION),
    ],
)
def test_simulator_world_context_kinds_map_explicitly(
    kind: str, expected: WorldKind
) -> None:
    context = parse_simulator_world_context_v1(_simulator_world_record(kind))
    assert (
        map_simulator_world_context_v1(
            context,
            expected_world_id="world-1",
            expected_simulation_run_id="run-1",
            expected_branch_id="branch-1",
        )
        is expected
    )


def test_simulator_replay_unknown_and_non_kind_classifications_fail_closed() -> None:
    replay = map_simulator_world_context_v1(
        parse_simulator_world_context_v1(_simulator_world_record("REPLAY")),
        expected_world_id="world-1",
        expected_simulation_run_id="run-1",
        expected_branch_id="branch-1",
    )
    assert replay is WorldKind.REPLAY
    for value in ("SYNTHETIC", "COUNTERFACTUAL"):
        with pytest.raises(SimulatorWorldContextError, match="WORLD_KIND_UNSUPPORTED"):
            map_simulator_world_context_v1(
                parse_simulator_world_context_v1(_simulator_world_record(value)),
                expected_world_id="world-1",
                expected_simulation_run_id="run-1",
                expected_branch_id="branch-1",
            )


def test_simulator_world_context_mismatch_and_inconsistent_parent_are_rejected() -> (
    None
):
    with pytest.raises(SimulatorWorldContextError, match="BINDING_MISMATCH"):
        map_simulator_world_context_v1(
            parse_simulator_world_context_v1(
                _simulator_world_record("PRIMARY", branch_id="branch-other")
            ),
            expected_world_id="world-1",
            expected_simulation_run_id="run-1",
            expected_branch_id="branch-1",
        )
    with pytest.raises(SimulatorWorldContextError, match="INCONSISTENT_PARENT"):
        map_simulator_world_context_v1(
            parse_simulator_world_context_v1(
                _simulator_world_record("PRIMARY", parent_world_id="parent-1")
            ),
            expected_world_id="world-1",
            expected_simulation_run_id="run-1",
            expected_branch_id="branch-1",
        )


def test_simulator_world_resolver_uses_only_verified_actor_fields() -> None:
    calls: list[SimulatorWorldContextRequestV1] = []

    def read(request: SimulatorWorldContextRequestV1) -> dict[str, object]:
        calls.append(request)
        return _simulator_world_record("REPLAY")

    assert (
        SimulatorWorldKindResolverV1(read)(_verified_world_actor()) is WorldKind.REPLAY
    )
    assert calls == [SimulatorWorldContextRequestV1("world-1", "run-1", "branch-1")]
    with pytest.raises(SimulatorWorldContextError, match="SCHEMA_MISMATCH"):
        parse_simulator_world_context_v1(
            {**_simulator_world_record("PRIMARY"), "provenance_class": "SYNTHETIC"}
        )


class _Tokens:
    def __init__(self, identity: str) -> None:
        self.identity = identity
        self.requests: list[tuple[str, str]] = []

    async def access_token(self, *, audience: str, scope: str) -> str:
        self.requests.append((audience, scope))
        return f"token-{self.identity}"


def _fresh_snapshot() -> dict[str, object]:
    snapshot = copy.deepcopy(SNAPSHOT)
    now = datetime.now(UTC)
    snapshot["generated_at"] = now.isoformat().replace("+00:00", "Z")
    snapshot["freshness"]["valid_until"] = (
        (now + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
    )
    return snapshot


def _context(world_id: str, allowed_tool: str) -> ToolContext:
    return ToolContext(
        world_id=world_id,
        world_kind=WorldKind.PRIMARY,
        task_type="RCA",
        allowed_tool_ids=frozenset({allowed_tool}),
        actor_context=ActorContext(
            initiated_by="trusted-user-123",
            service_identity="cap-ai-intelligence",
            delegated_actor=None,
            correlation_id="corr-runtime-001",
            agent_run_id="19e92f64-81ee-4e2e-b68f-91689ed21045",
        ),
    )


def test_composition_dispatches_only_through_injected_authenticated_read_adapters() -> (
    None
):
    async def scenario() -> None:
        core_tokens = _Tokens("core-reader")
        twin_tokens = _Tokens("twin-reader")
        seen: list[httpx.Request] = []
        snapshot = _fresh_snapshot()

        def route(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if request.url.host == "core":
                return httpx.Response(200, json=ORDER)
            return httpx.Response(200, json=snapshot)

        core_http = httpx.AsyncClient(transport=httpx.MockTransport(route))
        twin_http = httpx.AsyncClient(transport=httpx.MockTransport(route))
        authorized: list[str] = []
        authorization_enabled = [True]

        def authorize(definition, _context: ToolContext) -> bool:
            authorized.append(definition.tool_id)
            return authorization_enabled[0] and definition.authority.value == "READ"

        runtime = await compose_authenticated_ai_tool_runtime(
            ROOT,
            core_base_url="http://core:8081",
            twin_base_url="http://twin:8082",
            twin_audience="twin-runtime",
            core_credentials=core_tokens,
            twin_credentials=twin_tokens,
            trace_headers=lambda: TRACE_HEADERS,
            authorizer=authorize,
            core_http_client=core_http,
            twin_http_client=twin_http,
        )

        definitions = runtime.registry.definitions
        assert set(definitions) == {
            "core.order.read",
            "twin.scheduling_snapshot.read",
            "sim.recovery.counterfactual",
            "ai.recovery.propose",
        }
        assert definitions["core.order.read"].authority.value == "READ"
        assert definitions["twin.scheduling_snapshot.read"].authority.value == "READ"

        core_result = await runtime.registry.dispatch(
            {
                "tool_id": "core.order.read",
                "tool_version": 1,
                "invocation_id": "11111111-1111-4111-8111-111111111111",
                "world_id": "primary",
                "authority": "READ",
                "input": {"order_id": ORDER["order"]["id"]},
            },
            _context("primary", "core.order.read"),
        )
        twin_result = await runtime.registry.dispatch(
            {
                "tool_id": "twin.scheduling_snapshot.read",
                "tool_version": 1,
                "invocation_id": "22222222-2222-4222-8222-222222222222",
                "world_id": "PRIMARY",
                "authority": "READ",
                "input": {"snapshot_revision": snapshot["snapshot_revision"]},
            },
            _context("PRIMARY", "twin.scheduling_snapshot.read"),
        )

        assert core_result.status.value == "SUCCESS"
        assert core_result.payload == ORDER
        assert twin_result.status.value == "SUCCESS"
        assert twin_result.payload == snapshot
        assert authorized == ["core.order.read", "twin.scheduling_snapshot.read"]
        assert seen[0].headers["authorization"] == "Bearer token-core-reader"
        assert seen[1].headers["authorization"] == "Bearer token-twin-reader"
        assert {request.headers["x-correlation-id"] for request in seen} == {
            "corr-runtime-001"
        }
        assert seen[1].headers["traceparent"] == TRACE_HEADERS["traceparent"]
        assert core_tokens.requests == [
            ("manufacturing-core", CORE_ORDER_QUERY_SCOPE),
        ]
        assert twin_tokens.requests == [
            ("twin-runtime", TWIN_SCHEDULING_SNAPSHOT_SCOPE),
        ]

        authorization_enabled[0] = False
        token_count = len(core_tokens.requests)
        with pytest.raises(ToolDispatchError) as denied:
            await runtime.registry.dispatch(
                {
                    "tool_id": "core.order.read",
                    "tool_version": 1,
                    "invocation_id": "33333333-3333-4333-8333-333333333333",
                    "world_id": "primary",
                    "authority": "READ",
                    "input": {"order_id": ORDER["order"]["id"]},
                },
                _context("primary", "core.order.read"),
            )
        assert denied.value.status is ToolResultStatus.UNAUTHORIZED
        assert len(core_tokens.requests) == token_count
        assert len(seen) == 2

        await runtime.aclose()
        await core_http.aclose()
        await twin_http.aclose()

    asyncio.run(scenario())


def test_composition_closes_owned_clients_when_registry_loading_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        from ai_intelligence import runtime_composition

        created: list[httpx.AsyncClient] = []
        original_async_client = httpx.AsyncClient

        def track_client(*args: object, **kwargs: object) -> httpx.AsyncClient:
            client = original_async_client(*args, **kwargs)
            created.append(client)
            return client

        def fail_registry_load(*_args: object, **_kwargs: object) -> None:
            raise ValueError("invalid tool registry")

        monkeypatch.setattr(runtime_composition.httpx, "AsyncClient", track_client)
        monkeypatch.setattr(
            runtime_composition.ToolRegistry,
            "load",
            staticmethod(fail_registry_load),
        )

        with pytest.raises(ValueError, match="invalid tool registry"):
            await compose_authenticated_ai_tool_runtime(
                ROOT,
                core_base_url="http://core:8081",
                twin_base_url="http://twin:8082",
                twin_audience="twin-runtime",
                core_credentials=_Tokens("core-reader"),
                twin_credentials=_Tokens("twin-reader"),
                trace_headers=lambda: TRACE_HEADERS,
                authorizer=lambda _definition, _context: True,
            )

        assert len(created) == 2
        assert all(client.is_closed for client in created)

    asyncio.run(scenario())


def test_environment_composition_binds_chg118_core_reader_and_canonical_twin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        from ai_intelligence import runtime_composition

        captured: dict[str, object] = {}

        async def capture(_root: Path, **kwargs: object) -> object:
            captured.update(kwargs)
            return object()

        monkeypatch.setattr(
            runtime_composition,
            "compose_authenticated_ai_tool_runtime",
            capture,
        )
        with pytest.raises(
            ValueError, match="CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET"
        ):
            await compose_ai_tool_runtime_from_environment(
                ROOT,
                resolve_run_grant=lambda _context: None,
                trace_headers=lambda: TRACE_HEADERS,
                environ={
                    "CAP_AI_CORE_BASE_URL": "http://core:8081",
                    "CAP_AI_TWIN_BASE_URL": "http://twin:8082",
                    "CAP_KEYCLOAK_AI_CLIENT_SECRET": "opaque-test-value",
                },
            )
        await compose_ai_tool_runtime_from_environment(
            ROOT,
            resolve_run_grant=lambda _context: None,
            trace_headers=lambda: TRACE_HEADERS,
            environ={
                "CAP_AI_CORE_BASE_URL": "http://core:8081",
                "CAP_AI_TWIN_BASE_URL": "http://twin:8082",
                "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET": "opaque-test-value",
                "CAP_KEYCLOAK_AI_CLIENT_SECRET": "opaque-test-value",
            },
        )
        core = captured["core_credentials"]
        twin = captured["twin_credentials"]
        assert core._audience == "manufacturing-core"
        assert core._scope == CORE_ORDER_QUERY_SCOPE
        assert twin._audience == "digital-twin-service"
        assert twin._scope == TWIN_SCHEDULING_SNAPSHOT_SCOPE

    asyncio.run(scenario())


def test_rca_app_from_environment_fails_closed_on_missing_or_invalid_bindings() -> None:
    from ai_intelligence.application import _rca_app_from_environment

    with pytest.raises(ValueError, match="CAP_AI_SIMULATOR_BASE_URL"):
        _rca_app_from_environment(
            {"CAP_AI_CORE_BASE_URL": "http://core:8081"},
            repo_root=ROOT,
            service_verifier=object(),  # type: ignore[arg-type]
            actor_verifier=object(),  # type: ignore[arg-type]
            store=object(),  # type: ignore[arg-type]
            registry=object(),
            run_grant_broker=object(),  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="GROQ_API_KEY"):
        _rca_app_from_environment(
            {
                "CAP_AI_CORE_BASE_URL": "http://core:8081",
                "CAP_AI_SIMULATOR_BASE_URL": "http://sim:8085",
                "CAP_QDRANT_URL": "http://qdrant:6333",
                "CAP_QDRANT_READ_API_KEY": "read-key",
                "CAP_RAG_RUNTIME_DSN": "postgresql://rag:pw@pg:5432/cap",
                "CAP_RAG_COLLECTION_NAME": "rag-coll",
                "CAP_RAG_CORPUS_VERSION_ID": "cv_1",
                "CAP_RAG_RETRIEVAL_PROFILE_ID": "rp_1",
                "CAP_AI_PROVIDER_KIND": "groq",
            },
            repo_root=ROOT,
            service_verifier=object(),  # type: ignore[arg-type]
            actor_verifier=object(),  # type: ignore[arg-type]
            store=object(),  # type: ignore[arg-type]
            registry=object(),
            run_grant_broker=object(),  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError, match="UNSUPPORTED_AI_PROVIDER_KIND"):
        _rca_app_from_environment(
            {
                "CAP_AI_CORE_BASE_URL": "http://core:8081",
                "CAP_AI_SIMULATOR_BASE_URL": "http://sim:8085",
                "CAP_QDRANT_URL": "http://qdrant:6333",
                "CAP_QDRANT_READ_API_KEY": "read-key",
                "CAP_RAG_RUNTIME_DSN": "postgresql://rag:pw@pg:5432/cap",
                "CAP_RAG_COLLECTION_NAME": "rag-coll",
                "CAP_RAG_CORPUS_VERSION_ID": "cv_1",
                "CAP_RAG_RETRIEVAL_PROFILE_ID": "rp_1",
                "CAP_AI_PROVIDER_KIND": "paid-cloud",
            },
            repo_root=ROOT,
            service_verifier=object(),  # type: ignore[arg-type]
            actor_verifier=object(),  # type: ignore[arg-type]
            store=object(),  # type: ignore[arg-type]
            registry=object(),
            run_grant_broker=object(),  # type: ignore[arg-type]
        )
