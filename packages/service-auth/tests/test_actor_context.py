from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from cap_service_auth import (
    ActorContextSigner,
    ActorContextVerifier,
    ServiceAuthError,
)
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

NOW = datetime.now(UTC)


def keys() -> tuple[bytes, bytes]:
    private = Ed25519PrivateKey.generate()
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


def pair() -> tuple[ActorContextSigner, ActorContextVerifier]:
    private, public = keys()
    return (
        ActorContextSigner(
            issuer="operations-bff",
            idp_issuer="https://id.example/realms/cap",
            private_key=private,
        ),
        ActorContextVerifier(
            issuer="operations-bff",
            idp_issuer="https://id.example/realms/cap",
            audience="ai-intelligence",
            public_key=public,
        ),
    )


def issue(signer: ActorContextSigner) -> str:
    return signer.issue(
        subject="user-17",
        roles=("quality-engineer", "operations-user"),
        authenticated_at=NOW - timedelta(minutes=1),
        audience="ai-intelligence",
        world_id="primary",
        run_id="run-42",
        branch_id="main",
        correlation_id="corr-17",
        now=NOW,
    )


def verify(verifier: ActorContextVerifier, token: str):
    return verifier.verify(
        token,
        world_id="primary",
        run_id="run-42",
        branch_id="main",
        correlation_id="corr-17",
        now=NOW + timedelta(seconds=1),
    )


def test_verified_actor_context_is_derived_from_signed_principal_and_exact_scope() -> (
    None
):
    signer, verifier = pair()
    token = issue(signer)
    actor = verify(verifier, token)
    assert actor.subject == "user-17"
    assert actor.roles == frozenset({"quality-engineer", "operations-user"})
    assert actor.audience == "ai-intelligence"
    assert actor.world_id == "primary"
    assert actor.run_id == "run-42"
    assert actor.branch_id == "main"
    assert actor.correlation_id == "corr-17"
    assert actor.assertion_id
    assert verify(verifier, issue(signer)).assertion_id != actor.assertion_id


@pytest.mark.parametrize(
    "override",
    [
        {"world_id": "counterfactual"},
        {"run_id": "other-run"},
        {"branch_id": "other-branch"},
        {"correlation_id": "other-correlation"},
    ],
)
def test_actor_assertion_is_bound_to_the_exact_request_context(
    override: dict[str, str],
) -> None:
    signer, verifier = pair()
    token = issue(signer)
    context = {
        "world_id": "primary",
        "run_id": "run-42",
        "branch_id": "main",
        "correlation_id": "corr-17",
        "now": NOW,
    }
    context.update(override)
    with pytest.raises(ServiceAuthError, match="ACTOR_ASSERTION_CONTEXT_MISMATCH"):
        verifier.verify(token, **context)


def test_wrong_audience_wrong_key_and_tampering_fail_closed() -> None:
    signer, verifier = pair()
    token = issue(signer)
    _, wrong_public = keys()
    wrong_audience = ActorContextVerifier(
        issuer="operations-bff",
        idp_issuer="https://id.example/realms/cap",
        audience="hitl-approval-service",
        public_key=wrong_public,
    )
    with pytest.raises(ServiceAuthError):
        verify(wrong_audience, token)
    with pytest.raises(ServiceAuthError):
        verify(verifier, token[:-1] + ("A" if token[-1] != "A" else "B"))


def test_expiry_and_ttl_limits_are_enforced() -> None:
    signer, verifier = pair()
    token = issue(signer)
    with pytest.raises(ServiceAuthError, match="ACTOR_ASSERTION_EXPIRED"):
        verifier.verify(
            token,
            world_id="primary",
            run_id="run-42",
            branch_id="main",
            correlation_id="corr-17",
            now=NOW + timedelta(minutes=6),
        )
    with pytest.raises(ValueError):
        ActorContextSigner(
            issuer="operations-bff",
            idp_issuer="https://id.example/realms/cap",
            private_key=keys()[0],
            ttl=timedelta(minutes=16),
        )
