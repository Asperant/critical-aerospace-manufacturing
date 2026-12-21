"""Exact client-credentials binding for BFF read-only Core Order Query."""

from __future__ import annotations

import os
from collections.abc import Mapping

from cap_service_auth import ClientCredentialsProvider

from .core_order_query import (
    CORE_ORDER_QUERY_CLIENT_ID,
    CORE_ORDER_QUERY_SCOPE,
)

ENV_PREFIX = "OPERATIONS_BFF_CORE_"
CORE_ORDER_QUERY_ISSUER = "http://keycloak:8080/realms/cap-platform"


class CoreCredentialsConfigurationError(ValueError):
    pass


def core_order_query_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ClientCredentialsProvider:
    """Build only the approved BFF → Core client credential and scope."""
    token_url = environ.get(ENV_PREFIX + "TOKEN_URL", "").strip()
    client_id = environ.get(ENV_PREFIX + "CLIENT_ID", "").strip()
    scope_text = environ.get(ENV_PREFIX + "SCOPE", "").strip()
    secret = environ.get(ENV_PREFIX + "CLIENT_SECRET", "").strip()
    if token_url != f"{CORE_ORDER_QUERY_ISSUER}/protocol/openid-connect/token":
        raise CoreCredentialsConfigurationError("CORE_TOKEN_ENDPOINT_NOT_CANONICAL")
    if client_id != CORE_ORDER_QUERY_CLIENT_ID:
        raise CoreCredentialsConfigurationError("CORE_CLIENT_ID_NOT_AUTHORIZED")
    if frozenset(scope_text.split()) != {CORE_ORDER_QUERY_SCOPE}:
        raise CoreCredentialsConfigurationError("CORE_SCOPE_NOT_EXACT")
    if not secret:
        raise CoreCredentialsConfigurationError("CORE_CLIENT_SECRET_REQUIRED")
    return ClientCredentialsProvider(
        token_url=token_url,
        client_id=client_id,
        scopes=frozenset({CORE_ORDER_QUERY_SCOPE}),
        secret_env=ENV_PREFIX + "CLIENT_SECRET",
        environ=environ,
    )
