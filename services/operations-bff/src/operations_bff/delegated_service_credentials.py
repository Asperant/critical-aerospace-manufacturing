"""Exact Operations BFF client-credentials bindings for CHG-107.

Each provider requests one capability at a time. The browser never receives
these tokens, and the AI service identity is not reused for BFF calls.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from cap_service_auth import ClientCredentialsProvider

from .delegation import CANONICAL_IDP_ISSUER

CLIENT_ID = "cap-operations-bff"
TOKEN_URL = f"{CANONICAL_IDP_ISSUER}/protocol/openid-connect/token"
SECRET_ENV = "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET"
AI_RUN_SCOPE = "ai:agent-run:create"
AI_RUN_READ_SCOPE = "ai:agent-run:read"
HITL_READ_SCOPE = "hitl:approval:read"
HITL_DECIDE_SCOPE = "hitl:approval:decide"
AUTOMATION_HISTORY_SCOPE = "automation:workflow-history:read"


class DelegatedCredentialConfigurationError(ValueError):
    """Runtime settings do not match the owner-approved exact BFF grants."""


class BffScopedCredentials:
    """Present one service token provider as one exact audience/scope grant."""

    def __init__(
        self,
        *,
        audience: str,
        scope: str,
        provider: ClientCredentialsProvider,
    ) -> None:
        self._audience = audience
        self._scope = scope
        self._provider = provider

    def access_token(self, *, audience: str, scope: str) -> str:
        if audience != self._audience or scope != self._scope:
            raise DelegatedCredentialConfigurationError(
                "BFF_SERVICE_CAPABILITY_NOT_CONFIGURED"
            )
        return self._provider.token()


def _provider(scope: str, environ: Mapping[str, str]) -> BffScopedCredentials:
    if not environ.get(SECRET_ENV, "").strip():
        raise DelegatedCredentialConfigurationError("BFF_SERVICE_SECRET_REQUIRED")
    return BffScopedCredentials(
        audience={
            AI_RUN_SCOPE: "ai-intelligence-service",
            AI_RUN_READ_SCOPE: "ai-intelligence-service",
            HITL_READ_SCOPE: "hitl-approval-service",
            HITL_DECIDE_SCOPE: "hitl-approval-service",
            AUTOMATION_HISTORY_SCOPE: "automation-service",
        }[scope],
        scope=scope,
        provider=ClientCredentialsProvider(
            token_url=TOKEN_URL,
            client_id=CLIENT_ID,
            scopes=frozenset({scope}),
            secret_env=SECRET_ENV,
            environ=environ,
        ),
    )


def ai_run_credentials(
    environ: Mapping[str, str] = os.environ,
) -> BffScopedCredentials:
    return _provider(AI_RUN_SCOPE, environ)


def ai_run_read_credentials(
    environ: Mapping[str, str] = os.environ,
) -> BffScopedCredentials:
    """Bind the BFF to the exact persisted AI AgentRun read grant."""
    return _provider(AI_RUN_READ_SCOPE, environ)


def hitl_read_credentials(
    environ: Mapping[str, str] = os.environ,
) -> BffScopedCredentials:
    return _provider(HITL_READ_SCOPE, environ)


def hitl_decide_credentials(
    environ: Mapping[str, str] = os.environ,
) -> BffScopedCredentials:
    return _provider(HITL_DECIDE_SCOPE, environ)


def automation_history_read_credentials(
    environ: Mapping[str, str] = os.environ,
) -> BffScopedCredentials:
    """Build only CHG-141's exact BFF-to-Automation history read capability."""
    return _provider(AUTOMATION_HISTORY_SCOPE, environ)
