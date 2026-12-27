from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from cap_service_auth import ActorContextSigner, ActorContextVerifier, ServiceAuthError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)
from operations_bff.actor import Authenticated, derive_actor_context
from operations_bff.delegation import (
    ACTOR_ASSERTION_ISSUER,
    AI_AUDIENCE,
    HITL_AUDIENCE,
    issue_session_actor_assertion,
)
from operations_bff.session import AuthenticatedIdentity, SessionRecord


def _signer_pair() -> tuple[ActorContextSigner, ActorContextVerifier]:
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    public = key.public_key().public_bytes(
        Encoding.PEM, PublicFormat.SubjectPublicKeyInfo
    )
    issuer = "http://keycloak:8080/realms/cap-platform"
    return (
        ActorContextSigner(
            issuer=ACTOR_ASSERTION_ISSUER,
            idp_issuer=issuer,
            private_key=private,
            ttl=timedelta(minutes=2),
        ),
        ActorContextVerifier(
            issuer=ACTOR_ASSERTION_ISSUER,
            idp_issuer=issuer,
            audience=AI_AUDIENCE,
            public_key=public,
            max_ttl=timedelta(minutes=2),
        ),
    )


def _session(now: datetime) -> Authenticated:
    record = SessionRecord(
        session_id="opaque-server-session",
        identity=AuthenticatedIdentity(
            subject="user-17",
            display_name="Operator",
            roles=("ops-controller",),
            environment_id="env-primary",
        ),
        authenticated_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(minutes=10),
        issued_at=now - timedelta(minutes=1),
        last_seen_at=now,
        csrf_token="server-side-csrf",
    )
    return Authenticated(
        session=record,
        actor=derive_actor_context(record, None),
    )


def test_signed_assertion_binds_verified_session_and_exact_ai_scope() -> None:
    now = datetime.now(UTC)
    signer, verifier = _signer_pair()
    token = issue_session_actor_assertion(
        signer,
        _session(now),
        audience=AI_AUDIENCE,
        world_id="world-1",
        run_id="run-2",
        branch_id="branch-3",
        correlation_id="corr-4",
        now=now,
    )

    actor = verifier.verify(
        token,
        world_id="world-1",
        run_id="run-2",
        branch_id="branch-3",
        correlation_id="corr-4",
        now=now,
    )
    assert actor.subject == "user-17"
    assert actor.roles == frozenset({"ops-controller"})
    assert actor.audience == AI_AUDIENCE

    with pytest.raises(ServiceAuthError):
        verifier.verify(
            token,
            world_id="world-other",
            run_id="run-2",
            branch_id="branch-3",
            correlation_id="corr-4",
            now=now,
        )


def test_signer_rejects_unsupported_audience_and_expired_session() -> None:
    now = datetime.now(UTC)
    signer, _ = _signer_pair()
    session = _session(now)
    with pytest.raises(ValueError, match="audience"):
        issue_session_actor_assertion(
            signer,
            session,
            audience="manufacturing-core",
            world_id="world-1",
            run_id="run-2",
            branch_id="branch-3",
            correlation_id="corr-4",
            now=now,
        )
    expired = Authenticated(
        session=SessionRecord(
            **{
                **session.session.__dict__,
                "expires_at": now - timedelta(seconds=1),
            }
        ),
        actor=session.actor,
    )
    with pytest.raises(ValueError, match="currently valid"):
        issue_session_actor_assertion(
            signer,
            expired,
            audience=HITL_AUDIENCE,
            world_id="world-1",
            run_id="run-2",
            branch_id="branch-3",
            correlation_id="corr-4",
            now=now,
        )
