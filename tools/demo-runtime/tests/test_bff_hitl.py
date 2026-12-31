"""Tests for optional HITL routing in demo-runtime BFF."""

from __future__ import annotations

import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from fastapi.testclient import TestClient

_ROOT = Path(__file__).resolve().parents[3]
for _rel in (
    "services/operations-bff/src",
    "services/operational-twin/src",
    "services/manufacturing-core/src",
    "services/scheduler-service/src",
    "services/manufacturing-simulator/src",
    "services/vision-service/src",
    "packages/observability/src",
    "packages/service-auth/src",
    "packages/contracts/src",
    "packages/event-consumer/src",
    "packages/artifacts/src",
    "packages/scheduler-store/src",
    "packages/approval-audit/src",
    "packages/approval-binding/src",
    "packages/authority-policy/src",
):
    _path = str(_ROOT / _rel)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from cap_demo_runtime import bff  # noqa: E402


def _base_env(monkeypatch, tmp_path) -> None:
    key = ed25519.Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key_file = tmp_path / "actor-context-private.pem"
    key_file.write_bytes(pem)
    monkeypatch.setenv("CAP_PG_HOST", "localhost")
    monkeypatch.setenv("CAP_PG_USER", "cap")
    monkeypatch.setenv("CAP_PG_PASSWORD", "cap")
    monkeypatch.setenv("CAP_PG_DATABASE", "cap")
    monkeypatch.setenv("CAP_WORLD_ID", "DEMO-WORLD")
    monkeypatch.setenv("CAP_CORE_URL", "http://demo-core:8081")
    monkeypatch.setenv("OPERATIONS_BFF_CORE_URL", "http://demo-core:8081")
    monkeypatch.setenv("OPERATIONS_BFF_CORE_WORLD_ID", "DEMO-WORLD")
    monkeypatch.setenv(
        "OPERATIONS_BFF_CORE_TOKEN_URL",
        "http://keycloak:8080/realms/cap-platform/protocol/openid-connect/token",
    )
    monkeypatch.setenv("OPERATIONS_BFF_CORE_CLIENT_ID", "cap-operations-bff")
    monkeypatch.setenv("OPERATIONS_BFF_CORE_SCOPE", "core:order-query:read")
    monkeypatch.setenv("OPERATIONS_BFF_CORE_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv(
        "OPERATIONS_BFF_OIDC_ISSUER", "http://keycloak:8080/realms/cap-platform"
    )
    monkeypatch.setenv("OPERATIONS_BFF_OIDC_ALLOW_INSECURE_HTTP", "1")
    monkeypatch.setenv("OPERATIONS_BFF_OIDC_CLIENT_ID", "command-center-web")
    monkeypatch.setenv(
        "OPERATIONS_BFF_OIDC_REDIRECT_URI",
        "http://localhost:29080/v1/session/callback",
    )
    monkeypatch.setenv("OPERATIONS_BFF_ACTOR_CONTEXT_PRIVATE_KEY_FILE", str(key_file))
    monkeypatch.setenv("CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET", "test-secret")


def test_demo_bff_mounts_approvals_only_when_hitl_url_configured(
    monkeypatch, tmp_path
) -> None:
    _base_env(monkeypatch, tmp_path)
    monkeypatch.delenv("OPERATIONS_BFF_HITL_URL", raising=False)
    app_without_hitl = bff.create_app()
    assert TestClient(app_without_hitl).get("/v1/approvals").status_code == 404

    monkeypatch.setenv("OPERATIONS_BFF_HITL_URL", "http://hitl-approval:8087")
    monkeypatch.setenv("OPERATIONS_BFF_HITL_RUN_ID", "DEMO-RUN-001")
    app_with_hitl = bff.create_app()
    # Route is mounted and protected by session auth (401 without session, not 404).
    assert TestClient(app_with_hitl).get("/v1/approvals").status_code == 401


def _install_fake_session(app, roles: tuple[str, ...]):
    from datetime import UTC, datetime, timedelta

    from operations_bff.actor import ActorContext, Authenticated
    from operations_bff.api import require_session
    from operations_bff.oidc import AuthenticatedIdentity
    from operations_bff.session import SessionRecord

    now = datetime.now(UTC)
    identity = AuthenticatedIdentity(
        subject="user-1",
        display_name="Test User",
        roles=roles,
        environment_id="DEMO",
    )
    session = SessionRecord(
        session_id="sess-test-1",
        identity=identity,
        authenticated_at=now,
        expires_at=now + timedelta(hours=1),
        issued_at=now,
        last_seen_at=now,
        csrf_token="csrf-test",
    )
    fake_auth = Authenticated(
        session=session,
        actor=ActorContext(
            actor_id="user-1",
            roles=roles,
            environment_id="DEMO",
            world_id="DEMO-WORLD",
        ),
    )
    app.dependency_overrides[require_session] = lambda: fake_auth


def test_planning_overview_and_activate_auth_and_role_enforcement(
    monkeypatch, tmp_path
) -> None:
    _base_env(monkeypatch, tmp_path)
    app = bff.create_app()
    client = TestClient(app)

    # Unauthenticated fails closed with 401
    assert client.get("/v1/planning/overview?world_id=DEMO-WORLD").status_code == 401
    assert client.post("/v1/planning/schedules/activate", json={}).status_code == 401

    # Authenticated demo-operator can read planning overview (empty when no scheduler/validator URL)
    _install_fake_session(app, ("demo-operator",))
    ok_overview = client.get("/v1/planning/overview?world_id=DEMO-WORLD")
    assert ok_overview.status_code == 200
    assert ok_overview.json()["world_id"] == "DEMO-WORLD"
    assert client.get("/v1/planning/overview?world_id=OTHER").status_code == 409

    # demo-operator lacks MANUFACTURING_OPERATIONS role -> 403 fail-closed
    denied = client.post(
        "/v1/planning/schedules/activate",
        json={"world_id": "DEMO-WORLD"},
    )
    assert denied.status_code == 403
    assert denied.json()["error_code"] == "APPROVAL_ROLE_REQUIRED"

    # MANUFACTURING_OPERATIONS actor cannot pass browser-supplied authority fields
    _install_fake_session(app, ("MANUFACTURING_OPERATIONS",))
    forged = client.post(
        "/v1/planning/schedules/activate",
        json={"world_id": "DEMO-WORLD", "actor_id": "spoofed"},
    )
    assert forged.status_code == 400


def test_request_planning_approval_auth_and_forgery_rejection(
    monkeypatch, tmp_path
) -> None:
    _base_env(monkeypatch, tmp_path)
    app = bff.create_app()
    client = TestClient(app)

    # Unauthenticated fails closed with 401
    assert (
        client.post(
            "/v1/planning/approval-requests", json={"world_id": "DEMO-WORLD"}
        ).status_code
        == 401
    )

    _install_fake_session(app, ("demo-operator",))
    # Forged actor/role fails closed
    forged_actor = client.post(
        "/v1/planning/approval-requests",
        json={"world_id": "DEMO-WORLD", "actor_id": "spoofed"},
    )
    assert forged_actor.status_code == 400

    # Forged binding/authority fails closed
    forged_binding = client.post(
        "/v1/planning/approval-requests",
        json={"world_id": "DEMO-WORLD", "binding": {"world_id": "DEMO-WORLD"}},
    )
    assert forged_binding.status_code == 400
    assert forged_binding.json()["error_code"] == "AUTHORITY_FIELDS_FORBIDDEN"

    # Wrong world rejected
    wrong_world = client.post(
        "/v1/planning/approval-requests",
        json={"world_id": "OTHER-WORLD"},
    )
    assert wrong_world.status_code == 409
