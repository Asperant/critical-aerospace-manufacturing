"""Exact service capability bindings for BFF outbound queries."""

from __future__ import annotations

from typing import Any

import pytest
from operations_bff import delegated_service_credentials as credentials


def test_automation_history_credentials_request_only_the_chg141_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    class Provider:
        def __init__(self, **kwargs: Any) -> None:
            calls.append(kwargs)

        def token(self) -> str:
            return "synthetic-token"

    monkeypatch.setattr(credentials, "ClientCredentialsProvider", Provider)
    bound = credentials.automation_history_read_credentials(
        {credentials.SECRET_ENV: "synthetic-secret"}
    )

    assert calls == [
        {
            "token_url": f"{credentials.CANONICAL_IDP_ISSUER}/protocol/openid-connect/token",
            "client_id": "cap-operations-bff",
            "scopes": frozenset({"automation:workflow-history:read"}),
            "secret_env": credentials.SECRET_ENV,
            "environ": {credentials.SECRET_ENV: "synthetic-secret"},
        }
    ]
    assert (
        bound.access_token(
            audience="automation-service",
            scope="automation:workflow-history:read",
        )
        == "synthetic-token"
    )
    with pytest.raises(credentials.DelegatedCredentialConfigurationError):
        bound.access_token(audience="manufacturing-core", scope="core:lot:dispatch")


def test_automation_history_credentials_fail_closed_without_secret() -> None:
    with pytest.raises(
        credentials.DelegatedCredentialConfigurationError,
        match="BFF_SERVICE_SECRET_REQUIRED",
    ):
        credentials.automation_history_read_credentials({})
