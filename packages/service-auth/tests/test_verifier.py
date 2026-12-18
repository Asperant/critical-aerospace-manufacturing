"""WP-SEC-002: service token verification negatives (TEST-SEC-002-003)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from typing import Any

import jwt
import pytest
from cap_service_auth import (
    JwksKeySource,
    ServiceAuthError,
    ServiceTokenVerifier,
    bearer_token,
)
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

ISSUER = "http://keycloak:8080/realms/cap-platform"
AUDIENCE = "manufacturing-core"
SCOPE = "core:facility-state:read"


class Keys:
    def __init__(self) -> None:
        self.private: dict[str, rsa.RSAPrivateKey] = {}
        self.fetches = 0
        self.add("k1")

    def add(self, kid: str) -> None:
        self.private[kid] = rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        )

    def jwks(self, _url: str) -> Mapping[str, Any]:
        self.fetches += 1
        keys = []
        for kid, key in self.private.items():
            jwk = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
            keys.append({**jwk, "kid": kid, "alg": "RS256", "use": "sig"})
        return {"keys": keys}

    def sign(self, kid: str = "k1", alg: str = "RS256", **overrides: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "azp": "cap-twin",
            "sub": "service-account-cap-twin",
            "typ": "Bearer",
            "scope": SCOPE,
            "iat": now,
            "exp": now + 300,
        }
        claims.update(overrides)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(
            claims, self.private[kid], algorithm=alg, headers={"kid": kid}
        )


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def keys() -> Keys:
    return Keys()


def verifier(keys: Keys, clock: Clock | None = None) -> ServiceTokenVerifier:
    return ServiceTokenVerifier(
        issuer=ISSUER,
        audience=AUDIENCE,
        allowed_clients=frozenset({"cap-twin"}),
        keys=JwksKeySource(
            "http://keycloak/certs", fetch=keys.jwks, clock=clock or Clock()
        ),
    )


def rejected(v: ServiceTokenVerifier, token: str) -> str:
    with pytest.raises(ServiceAuthError) as caught:
        v.verify(token)
    assert token not in str(caught.value)
    return caught.value.code


def test_valid_token_yields_principal_with_scopes(keys: Keys) -> None:
    principal = verifier(keys).verify(keys.sign(aud=AUDIENCE, scope=SCOPE))
    assert principal.client_id == "cap-twin" and principal.audience == AUDIENCE
    assert SCOPE in principal.scopes
    principal.require_scope(SCOPE)
    principal.require_exact_scopes(frozenset({SCOPE}))
    with pytest.raises(ServiceAuthError, match="SCOPE_REQUIRED"):
        principal.require_scope("core:commands:write")


def test_single_string_audience_is_accepted(keys: Keys) -> None:
    assert verifier(keys).verify(keys.sign(aud=AUDIENCE)).audience == AUDIENCE


def test_extra_audience_is_rejected(keys: Keys) -> None:
    assert (
        rejected(verifier(keys), keys.sign(aud=[AUDIENCE, "account"]))
        == "AUDIENCE_MISMATCH"
    )


def test_exact_scope_binding_rejects_extra_capabilities(keys: Keys) -> None:
    principal = verifier(keys).verify(keys.sign(aud=AUDIENCE, scope=f"{SCOPE} profile"))
    with pytest.raises(ServiceAuthError, match="SCOPE_SET_MISMATCH"):
        principal.require_exact_scopes(frozenset({SCOPE}))


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"aud": ["operational-twin"]}, "AUDIENCE_MISMATCH"),
        ({"aud": "manufacturing-core-shadow"}, "AUDIENCE_MISMATCH"),
        ({"aud": ["manufacturing"]}, "AUDIENCE_MISMATCH"),
        ({"aud": None}, "AUDIENCE_MISMATCH"),
        ({"iss": "http://keycloak:8080/realms/other"}, "ISSUER_MISMATCH"),
        ({"iss": ISSUER + "/"}, "ISSUER_MISMATCH"),
        ({"exp": int(time.time()) - 120}, "TOKEN_EXPIRED"),
        ({"exp": None}, "INVALID_TOKEN"),
        ({"iat": None}, "INVALID_TOKEN"),
        ({"typ": "ID"}, "NOT_AN_ACCESS_TOKEN"),
        ({"typ": None}, "NOT_AN_ACCESS_TOKEN"),
        ({"azp": "cap-platform-smoke"}, "CLIENT_NOT_ALLOWED"),
        ({"azp": None}, "CLIENT_NOT_ALLOWED"),
        ({"sub": None}, "INVALID_TOKEN"),
    ],
)
def test_claim_negatives(keys: Keys, overrides: dict[str, Any], code: str) -> None:
    assert rejected(verifier(keys), keys.sign(**overrides)) == code


def test_missing_scope_is_refused_by_capability_check(keys: Keys) -> None:
    principal = verifier(keys).verify(keys.sign(scope="profile email"))
    with pytest.raises(ServiceAuthError, match="SCOPE_REQUIRED"):
        principal.require_scope(SCOPE)


def test_tampered_signature_is_refused(keys: Keys) -> None:
    head, body, signature = keys.sign().split(".")
    forged = _segment(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "azp": "cap-twin",
            "typ": "Bearer",
            "scope": SCOPE,
        }
    )
    assert rejected(verifier(keys), f"{head}.{forged}.{signature}") == "INVALID_TOKEN"
    decoded_signature = base64.urlsafe_b64decode(
        signature + "=" * (-len(signature) % 4)
    )
    flipped = (
        base64.urlsafe_b64encode(
            bytes([decoded_signature[0] ^ 1]) + decoded_signature[1:]
        )
        .decode("ascii")
        .rstrip("=")
    )
    assert rejected(verifier(keys), f"{head}.{body}.{flipped}") == "INVALID_TOKEN"


def test_token_signed_by_a_foreign_key_with_a_known_kid_is_refused(keys: Keys) -> None:
    other = Keys()
    assert rejected(verifier(keys), other.sign()) == "INVALID_TOKEN"


def _segment(value: dict[str, Any]) -> str:
    raw = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def test_none_and_hmac_algorithms_are_refused(keys: Keys) -> None:
    body = _segment(
        {"iss": ISSUER, "aud": AUDIENCE, "azp": "cap-twin", "typ": "Bearer"}
    )
    unsigned = f"{_segment({'alg': 'none', 'kid': 'k1'})}.{body}."
    assert rejected(verifier(keys), unsigned) == "ALGORITHM_NOT_ALLOWED"
    # Key confusion: an HMAC signature keyed with the (public) RSA key material.
    public_pem = (
        keys.private["k1"]
        .public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    head = _segment({"alg": "HS256", "kid": "k1", "typ": "JWT"})
    mac = hmac.new(public_pem, f"{head}.{body}".encode(), hashlib.sha256).digest()
    confused = f"{head}.{body}.{base64.urlsafe_b64encode(mac).rstrip(b'=').decode()}"
    assert rejected(verifier(keys), confused) == "ALGORITHM_NOT_ALLOWED"


def test_algorithm_must_match_the_key(keys: Keys) -> None:
    assert rejected(verifier(keys), keys.sign(alg="PS256")) == "ALGORITHM_NOT_ALLOWED"


def test_malformed_and_missing_kid(keys: Keys) -> None:
    assert rejected(verifier(keys), "not-a-jwt") == "MALFORMED_TOKEN"
    no_kid = jwt.encode({"iss": ISSUER}, keys.private["k1"], algorithm="RS256")
    assert rejected(verifier(keys), no_kid) == "UNKNOWN_SIGNING_KEY"


def test_unknown_kid_refetch_rate_limit(keys: Keys) -> None:
    clock = Clock()
    v = verifier(keys, clock)
    v.verify(keys.sign())
    keys.add("k2")
    token = keys.sign(kid="k2")
    assert rejected(v, token) == "UNKNOWN_SIGNING_KEY"  # within min_refresh: no refetch
    assert keys.fetches == 1
    clock.now = 31.0
    assert v.verify(token).client_id == "cap-twin"  # rotated key picked up
    assert keys.fetches == 2


def test_unreachable_jwks_fails_closed(keys: Keys) -> None:
    def down(_url: str) -> Mapping[str, Any]:
        raise OSError("connection refused")

    v = ServiceTokenVerifier(
        issuer=ISSUER,
        audience=AUDIENCE,
        allowed_clients=frozenset({"cap-twin"}),
        keys=JwksKeySource("http://keycloak/certs", fetch=down),
    )
    assert rejected(v, keys.sign()) == "SIGNING_KEYS_UNAVAILABLE"


@pytest.mark.parametrize(
    "value", [None, "", "Basic abc", "Bearer", "Bearer ", "Bearer a b", "bearer"]
)
def test_bearer_header_parsing_refuses(value: str | None) -> None:
    with pytest.raises(ServiceAuthError, match="BEARER_TOKEN_REQUIRED"):
        bearer_token(value)


def test_bearer_header_parsing_accepts() -> None:
    assert bearer_token("Bearer abc.def.ghi") == "abc.def.ghi"
    assert bearer_token("bearer abc") == "abc"


def test_verifier_requires_configuration(keys: Keys) -> None:
    with pytest.raises(ValueError):
        ServiceTokenVerifier(
            issuer=ISSUER,
            audience=AUDIENCE,
            allowed_clients=frozenset(),
            keys=JwksKeySource("u", fetch=keys.jwks),
        )
