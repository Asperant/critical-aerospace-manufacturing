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


def test_ai_service_credentials_remain_read_only_and_exactly_scoped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[_Provider] = []

    def provider(**kwargs: object) -> _Provider:
        instance = _Provider(**kwargs)
        created.append(instance)
        return instance

    monkeypatch.setattr(service_credentials, "ClientCredentialsProvider", provider)
    environ = {
        service_credentials.CORE_SECRET_ENV: "core-reader-test-secret",
        service_credentials.TWIN_SECRET_ENV: "ai-reader-test-secret",
    }
    built = [
        service_credentials.ai_core_query_credentials(environ),
        service_credentials.ai_core_rca_context_credentials(environ),
        service_credentials.ai_twin_snapshot_credentials(environ),
        service_credentials.ai_simulator_world_context_credentials(environ),
    ]

    assert [(item.kwargs["client_id"], item.kwargs["scopes"]) for item in created] == [
        ("cap-ai-core-reader", frozenset({"core:order-query:read"})),
        ("cap-ai-core-reader", frozenset({"core.rca-operational-context.read"})),
        ("cap-ai-intelligence", frozenset({"twin:scheduling-snapshot:read"})),
        ("cap-ai-intelligence", frozenset({"simulator:world-context:read"})),
    ]
    assert [(item._audience, item._scope) for item in built] == [
        ("manufacturing-core", "core:order-query:read"),
        ("manufacturing-core", "core.rca-operational-context.read"),
        ("digital-twin-service", "twin:scheduling-snapshot:read"),
        ("manufacturing-simulator", "simulator:world-context:read"),
    ]
    assert all(
        all(
            scope.endswith(".read") or scope.endswith(":read")
            for scope in item.kwargs["scopes"]
        )
        for item in created
    )
    for credential in built:
        with pytest.raises(ValueError, match="not configured"):
            asyncio.run(
                credential.access_token(
                    audience=credential._audience,
                    scope="core.lot.dispatch",
                )
            )
    assert all(provider.calls == 0 for provider in created)
