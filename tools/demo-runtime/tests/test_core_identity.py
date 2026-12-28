from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from cap_demo_runtime.core_identity import (
    CORE_IDENTITY_SNAPSHOT_PATH,
    CoreIdentitySnapshotError,
    CoreIdentitySnapshotHttpSource,
)
from manufacturing_core.identity_snapshot_v1 import SimulatorIdentitySnapshotRequestV1

CONTRACT = (
    Path(__file__).resolve().parents[3]
    / "services/manufacturing-core/contracts/v1/simulator-identity-snapshot.contract-test.json"
)
REQUEST = SimulatorIdentitySnapshotRequestV1(
    contract_version="core.simulator-identity-snapshot.v1",
    order_id="TEST-ORDER-1",
    world_id="TEST-SYNTHETIC-WORLD-1",
    simulation_run_id="TEST-SIMULATION-RUN-1",
    branch_id="PRIMARY",
)


class TokenSource:
    def token(self) -> str:
        return "service-access-token"


def test_http_source_uses_bearer_token_and_exact_versioned_query() -> None:
    observed: dict[str, object] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["authorization"] = request.headers.get("Authorization")
        observed["body"] = json.loads(request.content)
        return httpx.Response(200, json=json.loads(CONTRACT.read_text("utf-8")))

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        source = CoreIdentitySnapshotHttpSource(
            core_url="http://demo-core:8081", tokens=TokenSource(), client=client
        )
        result = source.query(REQUEST)

    assert observed["url"] == f"http://demo-core:8081{CORE_IDENTITY_SNAPSHOT_PATH}"
    assert observed["authorization"] == "Bearer service-access-token"
    assert observed["body"] == REQUEST.model_dump(mode="json")
    assert result.contract_version == "core.simulator-identity-snapshot.v1"
    assert result.components[0].id == "TEST-COMPONENT-1"


@pytest.mark.parametrize("status", [401, 403, 404, 503])
def test_non_success_core_response_is_not_used_as_identity_evidence(
    status: int,
) -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(status))
    )
    source = CoreIdentitySnapshotHttpSource(
        core_url="http://demo-core:8081", tokens=TokenSource(), client=client
    )

    with pytest.raises(CoreIdentitySnapshotError, match=f"HTTP_{status}"):
        source.query(REQUEST)


def test_invalid_response_and_untrusted_core_url_fail_closed() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={}))
    )
    source = CoreIdentitySnapshotHttpSource(
        core_url="http://demo-core:8081", tokens=TokenSource(), client=client
    )
    with pytest.raises(CoreIdentitySnapshotError, match="RESPONSE_INVALID"):
        source.query(REQUEST)

    with pytest.raises(ValueError, match="absolute HTTP"):
        CoreIdentitySnapshotHttpSource(
            core_url="http://user:secret@demo-core:8081", tokens=TokenSource()
        )
