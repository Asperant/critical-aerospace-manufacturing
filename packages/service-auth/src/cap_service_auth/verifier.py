"""Verify a Keycloak client-credentials access token at a resource service.

A token is accepted only when every one of these holds; otherwise a
``ServiceAuthError`` with a stable code is raised and nothing of the token is
echoed:

* signed with an asymmetric algorithm (RS256/PS256/ES256) by a key of the
  issuer's JWKS, selected by ``kid`` (``none`` and HMAC are refused, so a public
  key can never be used as a shared secret);
* ``iss`` equals the configured issuer exactly;
* ``aud`` is exactly the resource service's audience (no additional audiences);
* it is an access token (``typ`` is ``Bearer``), not an ID or refresh token;
* ``azp`` (the calling client) is one of the clients allowed for this resource;
* ``exp``/``iat`` are present and valid (bounded leeway).

The verified ``ServicePrincipal`` carries the granted scopes; a capability check
is ``require_scope``. Identity or permission headers are never consulted.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

import httpx
import jwt
from jwt.api_jwk import PyJWK, PyJWKSet

ASYMMETRIC_ALGORITHMS = frozenset({"RS256", "PS256", "ES256"})


class ServiceAuthError(Exception):
    """Stable, non-echoing rejection code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ServicePrincipal:
    client_id: str
    subject: str
    audience: str
    scopes: frozenset[str]
    expires_at: datetime

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            raise ServiceAuthError("SCOPE_REQUIRED")

    def require_exact_scopes(self, scopes: frozenset[str]) -> None:
        if self.scopes != scopes:
            raise ServiceAuthError("SCOPE_SET_MISMATCH")


def bearer_token(authorization: str | None) -> str:
    """The token of an ``Authorization: Bearer <token>`` header value."""
    if not authorization:
        raise ServiceAuthError("BEARER_TOKEN_REQUIRED")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token or " " in token.strip():
        raise ServiceAuthError("BEARER_TOKEN_REQUIRED")
    return token.strip()


JwksFetch = Callable[[str], Mapping[str, Any]]


def _http_jwks(url: str) -> Mapping[str, Any]:
    response = httpx.get(url, timeout=5.0)
    response.raise_for_status()
    return cast(Mapping[str, Any], response.json())


class JwksKeySource:
    """Signing keys of an issuer's JWKS, refetched at most every ``min_refresh`` s."""

    def __init__(
        self,
        jwks_url: str,
        *,
        fetch: JwksFetch = _http_jwks,
        clock: Callable[[], float] = time.monotonic,
        min_refresh: float = 30.0,
    ) -> None:
        self._url, self._fetch, self._clock = jwks_url, fetch, clock
        self._min_refresh = min_refresh
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at: float | None = None
        self._lock = threading.Lock()

    def _refresh(self) -> None:
        try:
            document = self._fetch(self._url)
            keys = PyJWKSet.from_dict(dict(document)).keys
        except Exception as error:  # network, HTTP status, JSON or JWK shape
            raise ServiceAuthError("SIGNING_KEYS_UNAVAILABLE") from error
        self._keys = {
            str(k.key_id): k
            for k in keys
            if k.key_id and k.public_key_use in (None, "sig")
        }
        self._fetched_at = self._clock()

    def key(self, kid: str) -> PyJWK:
        with self._lock:
            if kid not in self._keys and (
                self._fetched_at is None
                or self._clock() - self._fetched_at >= self._min_refresh
            ):
                self._refresh()  # first use, or a rotated key
            found = self._keys.get(kid)
        if found is None:
            raise ServiceAuthError("UNKNOWN_SIGNING_KEY")
        return found


class ServiceTokenVerifier:
    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        allowed_clients: frozenset[str],
        keys: JwksKeySource,
        leeway: float = 30.0,
    ) -> None:
        if not issuer or not audience or not allowed_clients:
            raise ValueError("issuer, audience and allowed clients are required")
        self._issuer, self._audience = issuer, audience
        self._allowed = allowed_clients
        self._keys, self._leeway = keys, leeway

    def verify(self, token: str) -> ServicePrincipal:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as error:
            raise ServiceAuthError("MALFORMED_TOKEN") from error
        algorithm, kid = header.get("alg"), header.get("kid")
        if algorithm not in ASYMMETRIC_ALGORITHMS:
            raise ServiceAuthError("ALGORITHM_NOT_ALLOWED")
        if not isinstance(kid, str) or not kid:
            raise ServiceAuthError("UNKNOWN_SIGNING_KEY")
        key = self._keys.key(kid)
        if key.algorithm_name != algorithm:
            raise ServiceAuthError("ALGORITHM_NOT_ALLOWED")
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=key.key,
                algorithms=[cast(str, algorithm)],
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["exp", "iat", "iss", "aud"], "verify_aud": False},
            )
        except jwt.ExpiredSignatureError as error:
            raise ServiceAuthError("TOKEN_EXPIRED") from error
        except jwt.InvalidIssuerError as error:
            raise ServiceAuthError("ISSUER_MISMATCH") from error
        except jwt.MissingRequiredClaimError as error:
            if error.claim == "aud":
                raise ServiceAuthError("AUDIENCE_MISMATCH") from error
            raise ServiceAuthError("INVALID_TOKEN") from error
        except jwt.PyJWTError as error:
            raise ServiceAuthError("INVALID_TOKEN") from error
        audience: object = claims["aud"]
        audiences = (
            cast(list[object], audience) if isinstance(audience, list) else [audience]
        )
        string_audiences = [a for a in audiences if isinstance(a, str)]
        if string_audiences != [self._audience]:
            raise ServiceAuthError("AUDIENCE_MISMATCH")
        if claims.get("typ") != "Bearer":
            raise ServiceAuthError("NOT_AN_ACCESS_TOKEN")
        client = claims.get("azp")
        if not isinstance(client, str) or client not in self._allowed:
            raise ServiceAuthError("CLIENT_NOT_ALLOWED")
        subject = claims.get("sub")
        scope = claims.get("scope", "")
        if not isinstance(subject, str) or not subject or not isinstance(scope, str):
            raise ServiceAuthError("INVALID_TOKEN")
        return ServicePrincipal(
            client_id=client,
            subject=subject,
            audience=self._audience,
            scopes=frozenset(scope.split()),
            expires_at=datetime.fromtimestamp(int(claims["exp"]), UTC),
        )
