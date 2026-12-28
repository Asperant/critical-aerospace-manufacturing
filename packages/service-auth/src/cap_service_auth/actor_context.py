"""Short-lived BFF-signed actor delegation for internal application calls.

The BFF supplies identity and roles only after its OIDC adapter has verified the
Keycloak principal and its server-side session. Resource services verify this
Ed25519 assertion and bind it to their exact audience and request context. The
application service must atomically record ``jti`` with request idempotency; this
stateless verifier does not claim replay protection by itself.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import jwt

from cap_service_auth.verifier import ServiceAuthError

_KEY_ID = "cap-actor-context-v1"
_SUBJECT = re.compile(r"^\S+$")


@dataclass(frozen=True, slots=True)
class VerifiedActorContext:
    """Identity claims accepted only after signature and request-scope checks."""

    subject: str
    roles: frozenset[str]
    audience: str
    world_id: str
    run_id: str
    branch_id: str
    correlation_id: str
    assertion_id: str
    authenticated_at: datetime
    expires_at: datetime


class ActorContextSigner:
    """Create a narrowly scoped assertion from verified BFF session values."""

    def __init__(
        self,
        *,
        issuer: str,
        idp_issuer: str,
        private_key: str | bytes,
        ttl: timedelta = timedelta(minutes=5),
    ) -> None:
        if not issuer or not idp_issuer or not private_key:
            raise ValueError(
                "assertion issuer, IdP issuer and private key are required"
            )
        if ttl <= timedelta(0) or ttl > timedelta(minutes=15):
            raise ValueError("actor assertion TTL must be in (0, 15 minutes]")
        self._issuer, self._idp_issuer = issuer, idp_issuer
        self._private_key, self._ttl = private_key, ttl

    def issue(
        self,
        *,
        subject: str,
        roles: Sequence[str],
        authenticated_at: datetime,
        audience: str,
        world_id: str,
        run_id: str,
        branch_id: str,
        correlation_id: str,
        now: datetime | None = None,
    ) -> str:
        """Sign an exact context; all actor fields must come from verified session."""
        instant = now or datetime.now(UTC)
        _aware(instant, "now")
        _aware(authenticated_at, "authenticated_at")
        clean_roles = tuple(sorted(set(roles)))
        if (
            not all(
                _identity(v)
                for v in (
                    subject,
                    audience,
                    world_id,
                    run_id,
                    branch_id,
                    correlation_id,
                )
            )
            or not clean_roles
            or not all(_identity(role) for role in clean_roles)
            or authenticated_at > instant
        ):
            raise ValueError("verified actor and request context must be explicit")
        claims = {
            "iss": self._issuer,
            "idp_iss": self._idp_issuer,
            "sub": subject,
            "actor_type": "HUMAN",
            "roles": list(clean_roles),
            "aud": audience,
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
            "correlation_id": correlation_id,
            "jti": str(uuid4()),
            "authenticated_at": int(authenticated_at.timestamp()),
            "iat": int(instant.timestamp()),
            "nbf": int(instant.timestamp()),
            "exp": int((instant + self._ttl).timestamp()),
        }
        try:
            return jwt.encode(
                claims,
                self._private_key,
                algorithm="EdDSA",
                headers={"kid": _KEY_ID, "typ": "cap.actor-context.v1"},
            )
        except jwt.PyJWTError as error:
            raise ServiceAuthError("ACTOR_ASSERTION_SIGNING_FAILED") from error


class ActorContextVerifier:
    """Verify the BFF signature and exact resource/request context."""

    def __init__(
        self,
        *,
        issuer: str,
        idp_issuer: str,
        audience: str,
        public_key: str | bytes,
        max_ttl: timedelta = timedelta(minutes=5),
        leeway_seconds: int = 15,
    ) -> None:
        if not issuer or not idp_issuer or not audience or not public_key:
            raise ValueError("actor assertion verification configuration is required")
        if max_ttl <= timedelta(0) or max_ttl > timedelta(minutes=15):
            raise ValueError("actor assertion maximum TTL must be in (0, 15 minutes]")
        self._issuer, self._idp_issuer = issuer, idp_issuer
        self._audience, self._public_key = audience, public_key
        self._max_ttl, self._leeway = max_ttl, leeway_seconds

    def verify(
        self,
        token: str,
        *,
        world_id: str,
        run_id: str,
        branch_id: str,
        correlation_id: str,
        now: datetime | None = None,
    ) -> VerifiedActorContext:
        if not token:
            raise ServiceAuthError("ACTOR_ASSERTION_REQUIRED")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as error:
            raise ServiceAuthError("ACTOR_ASSERTION_INVALID") from error
        if (
            header.get("alg") != "EdDSA"
            or header.get("kid") != _KEY_ID
            or header.get("typ") != "cap.actor-context.v1"
        ):
            raise ServiceAuthError("ACTOR_ASSERTION_HEADER_INVALID")
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=self._public_key,
                algorithms=["EdDSA"],
                audience=self._audience,
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["iss", "sub", "aud", "iat", "nbf", "exp", "jti"]},
            )
        except jwt.ExpiredSignatureError as error:
            raise ServiceAuthError("ACTOR_ASSERTION_EXPIRED") from error
        except jwt.PyJWTError as error:
            raise ServiceAuthError("ACTOR_ASSERTION_INVALID") from error
        instant = now or datetime.now(UTC)
        _aware(instant, "now")
        issued = _timestamp(claims.get("iat"), "iat")
        expiry = _timestamp(claims.get("exp"), "exp")
        authenticated_at = _timestamp(
            claims.get("authenticated_at"), "authenticated_at"
        )
        audience: object = claims.get("aud")
        roles_value: object = claims.get("roles")
        if expiry + timedelta(seconds=self._leeway) < instant:
            raise ServiceAuthError("ACTOR_ASSERTION_EXPIRED")
        if (
            not isinstance(roles_value, list)
            or not roles_value
            or not all(_identity(role) for role in cast(list[object], roles_value))
        ):
            raise ServiceAuthError("ACTOR_ASSERTION_CLAIMS_INVALID")
        roles = cast(list[str], roles_value)
        if len(roles) != len(set(roles)):
            raise ServiceAuthError("ACTOR_ASSERTION_CLAIMS_INVALID")
        if (
            claims.get("idp_iss") != self._idp_issuer
            or claims.get("actor_type") != "HUMAN"
            or audience != self._audience
            or expiry <= issued
            or (expiry - issued).total_seconds() > self._max_ttl.total_seconds()
            or issued > instant + timedelta(seconds=self._leeway)
            or authenticated_at > issued
        ):
            raise ServiceAuthError("ACTOR_ASSERTION_CLAIMS_INVALID")
        required_context = {
            "world_id": world_id,
            "run_id": run_id,
            "branch_id": branch_id,
            "correlation_id": correlation_id,
        }
        if any(claims.get(key) != value for key, value in required_context.items()):
            raise ServiceAuthError("ACTOR_ASSERTION_CONTEXT_MISMATCH")
        subject, assertion_id = claims.get("sub"), claims.get("jti")
        if not _identity(subject) or not _identity(assertion_id):
            raise ServiceAuthError("ACTOR_ASSERTION_CLAIMS_INVALID")
        return VerifiedActorContext(
            subject=cast(str, subject),
            roles=frozenset(cast(list[str], roles_value)),
            audience=self._audience,
            world_id=world_id,
            run_id=run_id,
            branch_id=branch_id,
            correlation_id=correlation_id,
            assertion_id=cast(str, assertion_id),
            authenticated_at=authenticated_at,
            expires_at=expiry,
        )


def _identity(value: object) -> bool:
    return isinstance(value, str) and bool(_SUBJECT.fullmatch(value))


def _aware(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


def _timestamp(value: object, field: str) -> datetime:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ServiceAuthError("ACTOR_ASSERTION_CLAIMS_INVALID")
    try:
        return datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError) as error:
        raise ServiceAuthError("ACTOR_ASSERTION_CLAIMS_INVALID") from error
