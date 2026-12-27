"""Create audience-bound actor assertions from verified BFF sessions.

Browser request fields are never accepted here. Callers must pass the
``Authenticated`` value produced by the BFF session dependency and the exact
resource/request binding they are about to invoke.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from cap_service_auth import ActorContextSigner

from .actor import Authenticated

AI_AUDIENCE = "ai-intelligence-service"
HITL_AUDIENCE = "hitl-approval-service"
ALLOWED_AUDIENCES = frozenset({AI_AUDIENCE, HITL_AUDIENCE})
ACTOR_ASSERTION_ISSUER = "operations-bff"
KEY_FILE_ENV = "OPERATIONS_BFF_ACTOR_CONTEXT_PRIVATE_KEY_FILE"
CANONICAL_IDP_ISSUER = "http://keycloak:8080/realms/cap-platform"


class ActorContextSigningConfigurationError(ValueError):
    """Protected signing material is unavailable or has the wrong authority."""


class ActorContextIssuer(Protocol):
    def issue(
        self,
        *,
        subject: str,
        roles: tuple[str, ...],
        authenticated_at: datetime,
        audience: str,
        world_id: str,
        run_id: str,
        branch_id: str,
        correlation_id: str,
        now: datetime,
    ) -> str: ...


def actor_context_signer_from_environment(
    environ: Mapping[str, str] = os.environ,
) -> ActorContextSigner:
    """Load the mounted BFF-only Ed25519 key; never generate a runtime key."""
    path_text = environ.get(KEY_FILE_ENV, "").strip()
    idp_issuer = environ.get("OPERATIONS_BFF_OIDC_ISSUER", "").strip()
    if not path_text or not idp_issuer:
        raise ActorContextSigningConfigurationError("ACTOR_SIGNING_CONFIG_REQUIRED")
    if idp_issuer != CANONICAL_IDP_ISSUER:
        raise ActorContextSigningConfigurationError("ACTOR_SIGNING_IDP_NOT_CANONICAL")
    path = Path(path_text)
    try:
        if not path.is_file():
            raise ActorContextSigningConfigurationError("ACTOR_SIGNING_KEY_UNAVAILABLE")
        private_key = path.read_bytes()
    except OSError as error:
        raise ActorContextSigningConfigurationError(
            "ACTOR_SIGNING_KEY_UNAVAILABLE"
        ) from error
    try:
        return ActorContextSigner(
            issuer=ACTOR_ASSERTION_ISSUER,
            idp_issuer=idp_issuer,
            private_key=private_key,
        )
    except ValueError as error:
        raise ActorContextSigningConfigurationError(
            "ACTOR_SIGNING_KEY_INVALID"
        ) from error


def issue_session_actor_assertion(
    signer: ActorContextIssuer,
    authenticated: Authenticated,
    *,
    audience: str,
    world_id: str,
    run_id: str,
    branch_id: str,
    correlation_id: str,
    now: datetime,
) -> str:
    """Sign only the live, server-verified session identity and exact binding."""
    if audience not in ALLOWED_AUDIENCES:
        raise ValueError("actor assertion audience is not an approved BFF target")
    if not isinstance(authenticated, Authenticated):
        raise ValueError("a verified BFF session is required")
    session = authenticated.session
    identity = session.identity
    if (
        not identity.subject.strip()
        or not identity.roles
        or not session.session_id.strip()
        or session.expires_at <= now
        or session.authenticated_at > now
        or now.tzinfo is None
        or now.utcoffset() != UTC.utcoffset(now)
    ):
        raise ValueError("the BFF session is not currently valid")
    return signer.issue(
        subject=identity.subject,
        roles=identity.roles,
        authenticated_at=session.authenticated_at,
        audience=audience,
        world_id=world_id,
        run_id=run_id,
        branch_id=branch_id,
        correlation_id=correlation_id,
        now=now,
    )
