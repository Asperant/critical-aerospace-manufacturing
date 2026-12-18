"""Obtain a client-credentials access token for a calling service.

The client secret comes either from a mounted file, read at every fetch (so a
rotated secret is picked up without a restart), or from one environment
variable of the process (Compose env files, where a container's non-root user
cannot read the host's 0600 state files). It is never logged or kept. A token is
reused until ``refresh_margin`` seconds before it expires. The token endpoint's
answer must be a Bearer token that grants every requested scope; anything else
fails closed with ``CredentialError``.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

import httpx

TokenPost = Callable[[str, Mapping[str, str]], Mapping[str, Any]]


class CredentialError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _http_post(url: str, form: Mapping[str, str]) -> Mapping[str, Any]:
    response = httpx.post(url, data=dict(form), timeout=5.0)
    if response.status_code != 200:
        raise CredentialError(f"TOKEN_ENDPOINT_HTTP_{response.status_code}")
    return cast(Mapping[str, Any], response.json())


class ClientCredentialsProvider:
    def __init__(
        self,
        *,
        token_url: str,
        client_id: str,
        scopes: frozenset[str],
        secret_file: Path | None = None,
        secret_env: str | None = None,
        environ: Mapping[str, str] = os.environ,
        post: TokenPost = _http_post,
        clock: Callable[[], float] = time.monotonic,
        refresh_margin: float = 30.0,
    ) -> None:
        if not token_url or not client_id or not scopes:
            raise ValueError("token URL, client id and scopes are required")
        if (secret_file is None) == (secret_env is None):
            raise ValueError("exactly one of secret_file and secret_env is required")
        self._url, self._client, self._secret_file = token_url, client_id, secret_file
        self._secret_env, self._environ = secret_env, environ
        self._scopes, self._post, self._clock = scopes, post, clock
        self._margin = refresh_margin
        self._token: str | None = None
        self._valid_until = 0.0
        self._lock = threading.Lock()

    def _secret(self) -> str:
        if self._secret_file is None:
            secret = self._environ.get(str(self._secret_env), "").strip()
        else:
            try:
                secret = self._secret_file.read_text(encoding="utf-8").strip()
            except OSError as error:
                raise CredentialError("CLIENT_SECRET_UNREADABLE") from error
        if not secret:
            raise CredentialError("CLIENT_SECRET_EMPTY")
        return secret

    def _fetch(self) -> tuple[str, float]:
        try:
            answer = self._post(
                self._url,
                {
                    "grant_type": "client_credentials",
                    "client_id": self._client,
                    "client_secret": self._secret(),
                    "scope": " ".join(sorted(self._scopes)),
                },
            )
        except CredentialError:
            raise
        except Exception as error:  # network or JSON
            raise CredentialError("TOKEN_ENDPOINT_UNAVAILABLE") from error
        token, kind = answer.get("access_token"), answer.get("token_type")
        lifetime, granted = answer.get("expires_in"), answer.get("scope")
        if (
            not isinstance(token, str)
            or not token
            or not isinstance(kind, str)
            or kind.lower() != "bearer"
        ):
            raise CredentialError("TOKEN_RESPONSE_INVALID")
        if type(lifetime) is not int or lifetime <= 0:
            raise CredentialError("TOKEN_RESPONSE_INVALID")
        if not isinstance(granted, str) or not self._scopes <= set(granted.split()):
            raise CredentialError("SCOPE_NOT_GRANTED")
        return token, self._clock() + lifetime - self._margin

    def token(self) -> str:
        with self._lock:
            if self._token is None or self._clock() >= self._valid_until:
                self._token, self._valid_until = self._fetch()
            return self._token

    def authorization(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token()}"}
