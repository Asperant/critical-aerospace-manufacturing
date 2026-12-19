"""WP-SEC-002: client-credentials provider for a calling service (TEST-SEC-002-003)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from cap_service_auth import ClientCredentialsProvider, CredentialError

SCOPE = "core:facility-state:read"
URL = "http://keycloak:8080/realms/cap-platform/protocol/openid-connect/token"


class Endpoint:
    def __init__(self, **answer: Any) -> None:
        self.answer: dict[str, Any] = {
            "access_token": "tok-1",
            "token_type": "Bearer",
            "expires_in": 300,
            "scope": f"profile {SCOPE}",
            **answer,
        }
        self.forms: list[dict[str, str]] = []

    def __call__(self, url: str, form: Mapping[str, str]) -> Mapping[str, Any]:
        assert url == URL
        self.forms.append(dict(form))
        return {**self.answer, "access_token": f"tok-{len(self.forms)}"}


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def provider(
    tmp_path: Path,
    endpoint: Endpoint,
    clock: Clock | None = None,
    secret: str = "s3cret-value",
) -> ClientCredentialsProvider:
    path = tmp_path / "client-secret"
    path.write_text(secret + "\n", encoding="utf-8")
    return ClientCredentialsProvider(
        token_url=URL,
        client_id="cap-twin",
        secret_file=path,
        scopes=frozenset({SCOPE}),
        post=endpoint,
        clock=clock or Clock(),
    )


def test_token_is_fetched_with_client_credentials_and_reused(tmp_path: Path) -> None:
    endpoint, clock = Endpoint(), Clock()
    p = provider(tmp_path, endpoint, clock)
    assert p.authorization() == {"Authorization": "Bearer tok-1"}
    clock.now = 200.0
    assert p.token() == "tok-1"
    assert endpoint.forms == [
        {
            "grant_type": "client_credentials",
            "client_id": "cap-twin",
            "client_secret": "s3cret-value",
            "scope": SCOPE,
        }
    ]


def test_token_is_refreshed_before_expiry(tmp_path: Path) -> None:
    endpoint, clock = Endpoint(), Clock()
    p = provider(tmp_path, endpoint, clock)
    p.token()
    clock.now = 270.0  # 300 s lifetime minus the 30 s margin
    assert p.token() == "tok-2"


def test_rotated_secret_file_is_read_on_the_next_fetch(tmp_path: Path) -> None:
    endpoint, clock = Endpoint(), Clock()
    p = provider(tmp_path, endpoint, clock)
    p.token()
    (tmp_path / "client-secret").write_text("rotated-value", encoding="utf-8")
    clock.now = 1000.0
    p.token()
    assert endpoint.forms[-1]["client_secret"] == "rotated-value"


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ({"scope": "profile"}, "SCOPE_NOT_GRANTED"),
        ({"scope": None}, "SCOPE_NOT_GRANTED"),
        ({"token_type": "DPoP"}, "TOKEN_RESPONSE_INVALID"),
        ({"expires_in": 0}, "TOKEN_RESPONSE_INVALID"),
        ({"expires_in": "300"}, "TOKEN_RESPONSE_INVALID"),
        ({"expires_in": True}, "TOKEN_RESPONSE_INVALID"),
    ],
)
def test_unusable_token_responses_fail_closed(
    tmp_path: Path, answer: dict[str, Any], code: str
) -> None:
    with pytest.raises(CredentialError) as caught:
        provider(tmp_path, Endpoint(**answer)).token()
    assert caught.value.code == code


def test_missing_access_token_fails_closed(tmp_path: Path) -> None:
    def post(_url: str, _form: Mapping[str, str]) -> Mapping[str, Any]:
        return {"token_type": "Bearer", "expires_in": 300, "scope": SCOPE}

    p = ClientCredentialsProvider(
        token_url=URL,
        client_id="cap-twin",
        secret_file=tmp_path / "x",
        scopes=frozenset({SCOPE}),
        post=post,
    )
    (tmp_path / "x").write_text("v", encoding="utf-8")
    with pytest.raises(CredentialError, match="TOKEN_RESPONSE_INVALID"):
        p.token()


def test_secret_problems_never_reach_the_endpoint(tmp_path: Path) -> None:
    endpoint = Endpoint()
    with pytest.raises(CredentialError, match="CLIENT_SECRET_EMPTY"):
        provider(tmp_path, endpoint, secret="  ").token()
    p = ClientCredentialsProvider(
        token_url=URL,
        client_id="cap-twin",
        secret_file=tmp_path / "absent",
        scopes=frozenset({SCOPE}),
        post=endpoint,
    )
    with pytest.raises(CredentialError, match="CLIENT_SECRET_UNREADABLE"):
        p.token()
    assert endpoint.forms == []


def test_endpoint_failure_is_unavailable_and_does_not_leak_the_secret(
    tmp_path: Path,
) -> None:
    def down(_url: str, form: Mapping[str, str]) -> Mapping[str, Any]:
        raise OSError(f"refused {form['client_secret']}")

    path = tmp_path / "secret"
    path.write_text("s3cret-value", encoding="utf-8")
    p = ClientCredentialsProvider(
        token_url=URL,
        client_id="cap-twin",
        secret_file=path,
        scopes=frozenset({SCOPE}),
        post=down,
    )
    with pytest.raises(CredentialError) as caught:
        p.token()
    assert caught.value.code == "TOKEN_ENDPOINT_UNAVAILABLE"
    assert "s3cret" not in str(caught.value)


def test_secret_from_environment(tmp_path: Path) -> None:
    endpoint = Endpoint()
    p = ClientCredentialsProvider(
        token_url=URL,
        client_id="cap-twin",
        scopes=frozenset({SCOPE}),
        secret_env="CAP_CORE_CLIENT_SECRET",
        environ={"CAP_CORE_CLIENT_SECRET": "env-secret"},
        post=endpoint,
    )
    p.token()
    assert endpoint.forms[0]["client_secret"] == "env-secret"
    empty = ClientCredentialsProvider(
        token_url=URL,
        client_id="cap-twin",
        scopes=frozenset({SCOPE}),
        secret_env="X",
        environ={},
        post=endpoint,
    )
    with pytest.raises(CredentialError, match="CLIENT_SECRET_EMPTY"):
        empty.token()
    assert len(endpoint.forms) == 1


def test_exactly_one_secret_source(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        ClientCredentialsProvider(
            token_url=URL, client_id="c", scopes=frozenset({SCOPE})
        )
    with pytest.raises(ValueError):
        ClientCredentialsProvider(
            token_url=URL,
            client_id="c",
            scopes=frozenset({SCOPE}),
            secret_file=tmp_path / "s",
            secret_env="X",
        )
