from pathlib import Path

from cap_demo_runtime import simulator_producer


def test_producer_publishes_before_signaling_readiness(
    monkeypatch, tmp_path: Path
) -> None:
    published: list[bool] = []
    monkeypatch.setattr(
        simulator_producer,
        "_publish_initial_physical_cut",
        lambda **kwargs: published.append(kwargs["force_refresh"]),
    )
    marker = tmp_path / "producer.ready"
    monkeypatch.setattr(simulator_producer, "READY_MARKER", marker)

    simulator_producer.produce_once()

    assert published == [True]
    assert marker.is_file()


def test_simulator_world_context_http_auth_and_contract() -> None:
    from datetime import UTC, datetime

    from cap_demo_runtime.simulator_api import create_simulator_app
    from cap_service_auth import ServicePrincipal
    from fastapi.testclient import TestClient
    from manufacturing_simulator.world_context import (
        SIMULATOR_WORLD_CONTEXT_READ_SCOPE,
        InMemoryWorldContextRegistry,
        SimulatorWorldKind,
        WorldContextRecord,
    )

    exp = datetime(2099, 1, 1, tzinfo=UTC)

    class _FakeVerifier:
        def verify(self, token: str) -> ServicePrincipal:
            if token == "good-sim-token":
                return ServicePrincipal(
                    client_id="cap-ai-intelligence",
                    subject="svc:ai",
                    audience="manufacturing-simulator",
                    scopes=frozenset({SIMULATOR_WORLD_CONTEXT_READ_SCOPE}),
                    expires_at=exp,
                )
            if token == "wrong-scope-token":
                return ServicePrincipal(
                    client_id="cap-ai-intelligence",
                    subject="svc:ai",
                    audience="manufacturing-simulator",
                    scopes=frozenset({"core:order-query:read"}),
                    expires_at=exp,
                )
            if token == "wrong-client-token":
                return ServicePrincipal(
                    client_id="cap-operations-bff",
                    subject="svc:other",
                    audience="manufacturing-simulator",
                    scopes=frozenset({SIMULATOR_WORLD_CONTEXT_READ_SCOPE}),
                    expires_at=exp,
                )
            raise ValueError("unexpected")

    registry = InMemoryWorldContextRegistry()
    registry.register_world(
        WorldContextRecord(
            world_id="DEMO-WORLD",
            world_kind=SimulatorWorldKind.PRIMARY,
            simulation_run_id="sim-run-1",
            branch_id="PRIMARY",
            parent_world_id=None,
        )
    )
    app = create_simulator_app(
        service_verifier=_FakeVerifier(),  # type: ignore[arg-type]
        registry=registry,
    )
    client = TestClient(app)

    payload = {
        "world_id": "DEMO-WORLD",
        "simulation_run_id": "sim-run-1",
        "branch_id": "PRIMARY",
    }

    assert (
        client.post("/internal/v1/worlds/context/query", json=payload).status_code
        == 401
    )
    assert (
        client.post(
            "/internal/v1/worlds/context/query",
            json=payload,
            headers={"Authorization": "Bearer wrong-scope-token"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/internal/v1/worlds/context/query",
            json=payload,
            headers={"Authorization": "Bearer wrong-client-token"},
        ).status_code
        == 403
    )

    ok = client.post(
        "/internal/v1/worlds/context/query",
        json=payload,
        headers={"Authorization": "Bearer good-sim-token"},
    )
    assert ok.status_code == 200
    assert ok.json() == {
        "world_id": "DEMO-WORLD",
        "world_kind": "PRIMARY",
        "simulation_run_id": "sim-run-1",
        "branch_id": "PRIMARY",
        "parent_world_id": None,
    }

    # Mismatched branch fails closed with 409
    assert (
        client.post(
            "/internal/v1/worlds/context/query",
            json={
                "world_id": "DEMO-WORLD",
                "simulation_run_id": "sim-run-1",
                "branch_id": "WHAT_IF",
            },
            headers={"Authorization": "Bearer good-sim-token"},
        ).status_code
        == 409
    )
