"""Exact AI Core-reader and Twin-reader OAuth client credential providers."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping
from typing import Protocol

from cap_service_auth import ClientCredentialsProvider

from .http_clients import (
    CORE_AUDIENCE,
    CORE_CLIENT_ID,
    CORE_ORDER_QUERY_SCOPE,
    CORE_RCA_OPERATIONAL_CONTEXT_SCOPE,
    SIMULATOR_AUDIENCE,
    SIMULATOR_WORLD_CONTEXT_SCOPE,
    TWIN_CLIENT_ID,
    TWIN_SCHEDULING_SNAPSHOT_SCOPE,
)

ISSUER = "http://keycloak:8080/realms/cap-platform"
CORE_SECRET_ENV = "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET"
TWIN_SECRET_ENV = "CAP_KEYCLOAK_AI_CLIENT_SECRET"
TWIN_AUDIENCE = "digital-twin-service"


class TokenProvider(Protocol):
    def token(self) -> str: ...


class ScopedAsyncCredentials:
    """Expose one pre-bound sync client provider through the async AI port."""

    def __init__(self, *, audience: str, scope: str, provider: TokenProvider) -> None:
        self._audience = audience
        self._scope = scope
        self._provider = provider

    def token(self) -> str:
        return self._provider.token()

    async def access_token(self, *, audience: str, scope: str) -> str:
        if audience != self._audience or scope != self._scope:
            raise ValueError("requested AI service capability is not configured")
        return await asyncio.to_thread(self._provider.token)


def _provider(
    *,
    client_id: str,
    audience: str,
    scope: str,
    secret_env: str,
    environ: Mapping[str, str],
) -> ScopedAsyncCredentials:
    if not environ.get(secret_env, "").strip():
        raise ValueError(f"{secret_env} is required")
    provider = ClientCredentialsProvider(
        token_url=f"{ISSUER}/protocol/openid-connect/token",
        client_id=client_id,
        scopes=frozenset({scope}),
        secret_env=secret_env,
        environ=environ,
    )
    return ScopedAsyncCredentials(
        audience=audience,
        scope=scope,
        provider=provider,
    )


def ai_core_query_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ScopedAsyncCredentials:
    """Build only cap-ai-core-reader → manufacturing-core read permission."""
    return _provider(
        client_id=CORE_CLIENT_ID,
        audience=CORE_AUDIENCE,
        scope=CORE_ORDER_QUERY_SCOPE,
        secret_env=CORE_SECRET_ENV,
        environ=environ,
    )


def ai_core_rca_context_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ScopedAsyncCredentials:
    """Build cap-ai-core-reader → manufacturing-core RCA context permission."""
    return _provider(
        client_id=CORE_CLIENT_ID,
        audience=CORE_AUDIENCE,
        scope=CORE_RCA_OPERATIONAL_CONTEXT_SCOPE,
        secret_env=CORE_SECRET_ENV,
        environ=environ,
    )


def ai_twin_snapshot_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ScopedAsyncCredentials:
    """Build only CHG-100 cap-ai-intelligence → Twin snapshot permission."""
    return _provider(
        client_id=TWIN_CLIENT_ID,
        audience=TWIN_AUDIENCE,
        scope=TWIN_SCHEDULING_SNAPSHOT_SCOPE,
        secret_env=TWIN_SECRET_ENV,
        environ=environ,
    )


def ai_simulator_world_context_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ScopedAsyncCredentials:
    """Build cap-ai-intelligence → manufacturing-simulator world-context permission."""
    return _provider(
        client_id=TWIN_CLIENT_ID,
        audience=SIMULATOR_AUDIENCE,
        scope=SIMULATOR_WORLD_CONTEXT_SCOPE,
        secret_env=TWIN_SECRET_ENV,
        environ=environ,
    )
