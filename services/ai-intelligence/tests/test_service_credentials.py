from __future__ import annotations

import asyncio

import pytest
from ai_intelligence import service_credentials


class _Provider:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.calls = 0

    def token(self) -> str:
        self.calls += 1
        return "service-token"


def test_core_reader_provider_has_exact_identity_audience_scope_and_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[_Provider] = []

    def provider(**kwargs: object) -> _Provider:
        instance = _Provider(**kwargs)
        created.append(instance)
        return instance

    monkeypatch.setattr(service_credentials, "ClientCredentialsProvider", provider)
    credentials = service_credentials.ai_core_query_credentials(
        {service_credentials.CORE_SECRET_ENV: "test-secret"}
    )

    token = asyncio.run(
        credentials.access_token(
            audience="manufacturing-core", scope="core:order-query:read"
        )
    )
    assert token == "service-token"
    assert created[0].kwargs == {
        "token_url": "http://keycloak:8080/realms/cap-platform/protocol/openid-connect/token",
        "client_id": "cap-ai-core-reader",
        "scopes": frozenset({"core:order-query:read"}),
        "secret_env": service_credentials.CORE_SECRET_ENV,
        "environ": {service_credentials.CORE_SECRET_ENV: "test-secret"},
    }

    with pytest.raises(ValueError, match="not configured"):
        asyncio.run(
            credentials.access_token(
                audience="digital-twin-service",
                scope="twin:scheduling-snapshot:read",
            )
        )
    assert created[0].calls == 1


def test_twin_reader_stays_bound_to_chg100_identity_and_scope() -> None:
    with pytest.raises(ValueError, match="CAP_KEYCLOAK_AI_CLIENT_SECRET"):
        service_credentials.ai_twin_snapshot_credentials({})
    credentials = service_credentials.ai_twin_snapshot_credentials(
        {service_credentials.TWIN_SECRET_ENV: "test-secret"}
    )
    assert credentials._audience == "digital-twin-service"
    assert credentials._scope == "twin:scheduling-snapshot:read"
