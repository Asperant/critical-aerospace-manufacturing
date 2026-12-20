from __future__ import annotations

import json

import httpx
import pytest
from operational_twin.core_scheduling_facts_http import (
    CORE_SCHEDULING_FACTS_SCOPE,
    CoreSchedulingFactsHttpSource,
)
from operational_twin.scheduling_snapshot_provider import (
    SchedulingSnapshotProviderError,
)


class _Credentials:
    def __init__(self):
        self.requested = None

    def access_token(self, *, audience: str, scope: str) -> str:
        self.requested = (audience, scope)
        return "verified-test-token"


def test_transport_uses_exact_scope_and_explicit_entity_bindings():
    credentials = _Credentials()
    captured = {}

    def respond(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(
            200, json={"contract_version": "core.scheduling-facts.v1"}
        )

    with httpx.Client(
        base_url="http://demo-core:8081", transport=httpx.MockTransport(respond)
    ) as client:
        source = CoreSchedulingFactsHttpSource(
            client=client,
            credentials=credentials,
            core_audience="manufacturing-core",
            allow_private_internal_http=True,
        )
        result = source.read_current(
            world_id="world-1",
            branch_id="branch-1",
            simulation_run_id="run-1",
            lot_visit_ids={"lot-1": "visit-2"},
            equipment_ids=("machine-1",),
        )

    request = captured["request"]
    assert request.method == "POST"
    assert request.url.path == "/internal/v1/worlds/world-1/scheduling-facts"
    assert request.headers["authorization"] == "Bearer verified-test-token"
    assert json.loads(request.content) == {
        "contract_version": "core.scheduling-facts.v1",
        "world_id": "world-1",
        "branch_id": "branch-1",
        "simulation_run_id": "run-1",
        "lot_visit_ids": {"lot-1": "visit-2"},
        "equipment_ids": ["machine-1"],
    }
    assert credentials.requested == ("manufacturing-core", CORE_SCHEDULING_FACTS_SCOPE)
    assert result["contract_version"] == "core.scheduling-facts.v1"


def test_transport_rejects_nonprivate_http_and_unavailable_core_response():
    credentials = _Credentials()
    with (
        httpx.Client(base_url="http://example.invalid") as client,
        pytest.raises(SchedulingSnapshotProviderError, match="TRANSPORT_REJECTED"),
    ):
        CoreSchedulingFactsHttpSource(
            client=client,
            credentials=credentials,
            core_audience="manufacturing-core",
        )
    with httpx.Client(
        base_url="https://core.example",
        transport=httpx.MockTransport(lambda request: httpx.Response(503)),
    ) as client:
        source = CoreSchedulingFactsHttpSource(
            client=client,
            credentials=credentials,
            core_audience="manufacturing-core",
        )
        with pytest.raises(SchedulingSnapshotProviderError, match="NOT_ACCEPTED"):
            source.read_current(
                world_id="world-1",
                branch_id="branch-1",
                simulation_run_id="run-1",
                lot_visit_ids={"lot-1": "visit-2"},
                equipment_ids=("machine-1",),
            )
