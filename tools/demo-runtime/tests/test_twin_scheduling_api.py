from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import jwt
import pytest
from cap_demo_runtime.twin_scheduling_api import (
    CORRELATION_HEADER,
    create_twin_scheduling_snapshot_app,
)
from cap_service_auth import (
    JwksKeySource,
    ServiceAuthError,
    ServicePrincipal,
    ServiceTokenVerifier,
)
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm
from operational_twin.scheduling_snapshot import (
    SCHEDULING_SNAPSHOT_READ,
    SnapshotQueryError,
    TwinQueryAPI,
)

AUDIENCE = "twin-test-audience"
ISSUER = "http://keycloak:8080/realms/cap-platform"
_NOW = datetime.now(UTC)
SNAPSHOT = {
    "contract_version": "core.scheduling-snapshot.v1",
    "world_id": "PRIMARY",
    "snapshot_revision": "snapshot-r1",
    "generated_at": _NOW.isoformat().replace("+00:00", "Z"),
    "freshness": {
        "status": "FRESH",
        "valid_until": (_NOW + timedelta(minutes=5)).isoformat().replace("+00:00", "Z"),
    },
    "lots": [
        {
            "id": "LOT-1",
            "revision": "lot-r3",
            "route_position": {
                "route_id": "ROUTE-1",
                "visit_id": "VISIT-2",
                "position": 1,
                "operation_class_id": "FINISH-CNC",
            },
            "priority": 2,
            "due_at": "2026-12-20T12:00:00Z",
            "eligible_equipment_ids": ["CNC-1"],
        }
    ],
    "equipment": [
        {"id": "CNC-1", "revision": "equipment-r1", "maintenance_state": "AVAILABLE"}
    ],
    "current_schedule_version": None,
}


class StubVerifier:
    def __init__(self, principal: ServicePrincipal | None = None) -> None:
        self.principal = principal or ServicePrincipal(
            client_id="cap-ai-intelligence",
            subject="service-subject",
            audience=AUDIENCE,
            scopes=frozenset({SCHEDULING_SNAPSHOT_READ}),
            expires_at=datetime.now(UTC) + timedelta(minutes=1),
        )

    def verify(self, token: str) -> ServicePrincipal:
        if token != "valid-token":
            raise ServiceAuthError("INVALID_TOKEN")
        return self.principal


def _client(
    *,
    principal: ServicePrincipal | None = None,
    snapshot_provider=lambda world_id: {**SNAPSHOT, "world_id": world_id},
) -> TestClient:
    api = TwinQueryAPI(
        snapshot_provider,
        {"cap-ai-intelligence": frozenset({SCHEDULING_SNAPSHOT_READ})},
    )
    app = create_twin_scheduling_snapshot_app(
        api=api,
        token_verifier=cast(ServiceTokenVerifier, StubVerifier(principal)),
        expected_audience=AUDIENCE,
    )
    return TestClient(app)


class _SigningKeys:
    def __init__(self) -> None:
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwks(self, _url: str) -> dict[str, object]:
        jwk = RSAAlgorithm.to_jwk(self.private.public_key(), as_dict=True)
        return {"keys": [{**jwk, "kid": "twin-test-key", "alg": "RS256", "use": "sig"}]}

    def sign(self, **overrides: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "azp": "cap-ai-intelligence",
            "sub": "service-account-cap-ai-intelligence",
            "typ": "Bearer",
            "scope": SCHEDULING_SNAPSHOT_READ,
            "iat": now,
            "exp": now + 300,
        }
        claims.update(overrides)
        return jwt.encode(
            claims,
            self.private,
            algorithm="RS256",
            headers={"kid": "twin-test-key"},
        )


def _verified_client(keys: _SigningKeys) -> TestClient:
    verifier = ServiceTokenVerifier(
        issuer=ISSUER,
        audience=AUDIENCE,
        allowed_clients=frozenset({"cap-ai-intelligence"}),
        keys=JwksKeySource("http://keycloak:8080/certs", fetch=keys.jwks),
    )
    api = TwinQueryAPI(
        lambda world_id: {**SNAPSHOT, "world_id": world_id},
        {"cap-ai-intelligence": frozenset({SCHEDULING_SNAPSHOT_READ})},
    )
    app = create_twin_scheduling_snapshot_app(
        api=api,
        token_verifier=verifier,
        expected_audience=AUDIENCE,
    )
    return TestClient(app)


def _url(world_id: str = "PRIMARY") -> str:
    return f"/internal/v1/scheduling-snapshots/{world_id}"


def test_snapshot_route_uses_verified_identity_scope_and_bound_world() -> None:
    response = _client().get(
        _url(),
        headers={"Authorization": "Bearer valid-token", CORRELATION_HEADER: "req-1"},
    )

    assert response.status_code == 200
    assert response.json() == SNAPSHOT
    assert response.headers[CORRELATION_HEADER] == "req-1"
    assert response.headers["cache-control"] == "no-store"


def test_snapshot_request_emits_correlated_structured_completion_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    correlation_id = "request-correlation-17"
    with caplog.at_level(
        logging.INFO, logger="digital-twin-service.scheduling-snapshot"
    ):
        response = _client().get(
            _url(),
            headers={
                "Authorization": "Bearer valid-token",
                CORRELATION_HEADER: correlation_id,
            },
        )

    assert response.status_code == 200
    records = [
        record
        for record in caplog.records
        if getattr(record, "event_name", None)
        == "twin.scheduling_snapshot.http.completed"
    ]
    assert len(records) == 1
    record = records[0]
    assert getattr(record, "correlation_id", None) == correlation_id
    assert getattr(record, "trace_id", None) == correlation_id
    assert getattr(record, "operation", None) == "getTwinSchedulingSnapshotV1"
    assert getattr(record, "http_status", None) == 200
    duration = getattr(record, "duration_seconds", None)
    assert isinstance(duration, float) and duration >= 0
    assert not hasattr(record, "world_id")
    assert not hasattr(record, "authorization")


def test_snapshot_app_uses_fastapi_lifespan_for_resource_cleanup() -> None:
    closed = False

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        nonlocal closed
        try:
            yield
        finally:
            closed = True

    api = TwinQueryAPI(
        lambda world_id: {**SNAPSHOT, "world_id": world_id},
        {"cap-ai-intelligence": frozenset({SCHEDULING_SNAPSHOT_READ})},
    )
    app = create_twin_scheduling_snapshot_app(
        api=api,
        token_verifier=cast(ServiceTokenVerifier, StubVerifier()),
        expected_audience=AUDIENCE,
        lifespan=lifespan,
    )

    with TestClient(app):
        assert not closed

    assert closed


def test_snapshot_route_accepts_a_real_signed_client_credentials_token() -> None:
    keys = _SigningKeys()
    response = _verified_client(keys).get(
        _url(), headers={"Authorization": f"Bearer {keys.sign()}"}
    )

    assert response.status_code == 200
    assert response.json() == SNAPSHOT


@pytest.mark.parametrize(
    ("claims", "status"),
    [
        ({"iss": "http://keycloak:8080/realms/other"}, 401),
        ({"aud": "manufacturing-core"}, 401),
        ({"azp": "another-client"}, 401),
        ({"scope": "openid profile"}, 403),
        ({"scope": f"{SCHEDULING_SNAPSHOT_READ} core:lot:dispatch"}, 403),
        ({"exp": int(time.time()) - 120}, 401),
    ],
)
def test_snapshot_route_rejects_real_signed_tokens_with_invalid_bindings(
    claims: dict[str, Any], status: int
) -> None:
    keys = _SigningKeys()
    response = _verified_client(keys).get(
        _url(), headers={"Authorization": f"Bearer {keys.sign(**claims)}"}
    )

    assert response.status_code == status


@pytest.mark.parametrize(
    "headers, status",
    [
        (
            {
                "X-Service-Identity": "cap-ai-intelligence",
                "X-Scopes": SCHEDULING_SNAPSHOT_READ,
            },
            401,
        ),
        ({"Authorization": "Bearer invalid-token"}, 401),
    ],
)
def test_snapshot_route_does_not_trust_identity_or_scope_headers(
    headers: dict[str, str], status: int
) -> None:
    response = _client().get(_url(), headers=headers)

    assert response.status_code == status
    assert "SchedulingSnapshot" not in response.text


@pytest.mark.parametrize(
    "principal",
    [
        ServicePrincipal(
            "other-service",
            "sub",
            AUDIENCE,
            frozenset({SCHEDULING_SNAPSHOT_READ}),
            datetime.now(UTC) + timedelta(minutes=1),
        ),
        ServicePrincipal(
            "cap-ai-intelligence",
            "sub",
            AUDIENCE,
            frozenset(),
            datetime.now(UTC) + timedelta(minutes=1),
        ),
        ServicePrincipal(
            "cap-ai-intelligence",
            "sub",
            AUDIENCE,
            frozenset({SCHEDULING_SNAPSHOT_READ, "core:lot:dispatch"}),
            datetime.now(UTC) + timedelta(minutes=1),
        ),
        ServicePrincipal(
            "cap-ai-intelligence",
            "sub",
            "manufacturing-core",
            frozenset({SCHEDULING_SNAPSHOT_READ}),
            datetime.now(UTC) + timedelta(minutes=1),
        ),
    ],
)
def test_snapshot_route_requires_exact_client_audience_and_scope_set(
    principal: ServicePrincipal,
) -> None:
    response = _client(principal=principal).get(
        _url(), headers={"Authorization": "Bearer valid-token"}
    )

    assert response.status_code == 403


def test_snapshot_route_rejects_expired_verified_principal() -> None:
    expired = ServicePrincipal(
        "cap-ai-intelligence",
        "sub",
        AUDIENCE,
        frozenset({SCHEDULING_SNAPSHOT_READ}),
        datetime.now(UTC) - timedelta(seconds=1),
    )

    response = _client(principal=expired).get(
        _url(), headers={"Authorization": "Bearer valid-token"}
    )

    assert response.status_code == 401


def test_snapshot_route_rejects_cross_world_projection_response() -> None:
    def wrong_world(_world_id: str) -> dict[str, object]:
        return SNAPSHOT

    response = _client(snapshot_provider=wrong_world).get(
        _url("WHAT_IF"), headers={"Authorization": "Bearer valid-token"}
    )

    assert response.status_code == 503


@pytest.mark.parametrize(
    "freshness",
    [
        {"status": "STALE", "valid_until": (_NOW + timedelta(minutes=5)).isoformat()},
        {"status": "FRESH", "valid_until": "2020-01-01T00:00:00Z"},
    ],
)
def test_snapshot_route_does_not_return_stale_or_expired_projection(
    freshness: dict[str, str],
) -> None:
    def stale(_world_id: str) -> dict[str, object]:
        return {**SNAPSHOT, "freshness": freshness}

    response = _client(snapshot_provider=stale).get(
        _url(), headers={"Authorization": "Bearer valid-token"}
    )

    assert response.status_code == 503
    assert "snapshot-r1" not in response.text


def test_snapshot_route_fails_closed_when_snapshot_provider_is_unavailable() -> None:
    def unavailable(_world_id: str) -> dict[str, object]:
        raise SnapshotQueryError("producer is unavailable")

    response = _client(snapshot_provider=unavailable).get(
        _url(), headers={"Authorization": "Bearer valid-token"}
    )

    assert response.status_code == 503
