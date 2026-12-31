"""WP-SEC-002: demo-runtime service credential wiring (TEST-SEC-002-005)."""

from __future__ import annotations

import pytest
from cap_demo_runtime.service_auth import (
    CORE_AUDIENCE,
    CORE_EVENT_HISTORY_READ_SCOPE,
    CORE_SCHEDULING_FACTS_READ_SCOPE,
    DISPATCH_LOT_CLIENT_ID,
    DISPATCH_LOT_SCOPE,
    FACILITY_STATE_READ_SCOPE,
    KEYCLOAK_ISSUER,
    KEYCLOAK_JWKS_URL,
    KEYCLOAK_TOKEN_URL,
    SIMULATOR_HISTORY_CLIENT_ID,
    SIMULATOR_IDENTITY_READ_SCOPE,
    ServiceAuthConfigError,
    TwinCoreEventHistoryCredentials,
    TwinCoreFacilityQueryCredentials,
    TwinCoreSchedulingFactsCredentials,
    authenticate_service,
    automation_dispatch_core_credentials,
    core_schedule_activation_simulator_credentials,
    core_service_verifier,
    simulator_identity_core_credentials,
    twin_core_credentials,
    twin_core_event_history_credentials,
    twin_core_scheduling_facts_credentials,
)
from cap_service_auth import ServiceAuthError

ISSUER = KEYCLOAK_ISSUER
CORE_ENV = {
    "CAP_SERVICE_AUTH_ISSUER": ISSUER,
    "CAP_SERVICE_AUTH_JWKS_URL": KEYCLOAK_JWKS_URL,
    "CAP_SERVICE_AUTH_AUDIENCE": CORE_AUDIENCE,
    "CAP_SERVICE_AUTH_ALLOWED_CLIENTS": "cap-twin",
}
TWIN_ENV = {
    "CAP_CORE_TOKEN_URL": f"{ISSUER}/protocol/openid-connect/token",
    "CAP_CORE_CLIENT_ID": "cap-twin",
    "CAP_CORE_CLIENT_SCOPE": FACILITY_STATE_READ_SCOPE,
    "CAP_CORE_CLIENT_SECRET": "x",
}
TWIN_EVENT_HISTORY_ENV = {
    **TWIN_ENV,
    "CAP_CORE_EVENT_HISTORY_SCOPE": CORE_EVENT_HISTORY_READ_SCOPE,
}
AUTOMATION_ENV = {
    "CAP_AUTOMATION_CORE_TOKEN_URL": KEYCLOAK_TOKEN_URL,
    "CAP_AUTOMATION_CORE_CLIENT_ID": DISPATCH_LOT_CLIENT_ID,
    "CAP_AUTOMATION_CORE_CLIENT_SCOPE": DISPATCH_LOT_SCOPE,
    "CAP_AUTOMATION_CORE_CLIENT_SECRET": "x",
}
SIMULATOR_IDENTITY_ENV = {
    "CAP_CORE_IDENTITY_TOKEN_URL": KEYCLOAK_TOKEN_URL,
    "CAP_CORE_IDENTITY_CLIENT_ID": SIMULATOR_HISTORY_CLIENT_ID,
    "CAP_CORE_IDENTITY_SCOPE": SIMULATOR_IDENTITY_READ_SCOPE,
    "CAP_CORE_IDENTITY_CLIENT_SECRET": "x",
}


def test_factories_build_from_the_stack_environment() -> None:
    assert core_service_verifier(CORE_ENV) is not None
    assert twin_core_credentials(TWIN_ENV) is not None
    assert twin_core_event_history_credentials(TWIN_EVENT_HISTORY_ENV) is not None
    assert automation_dispatch_core_credentials(AUTOMATION_ENV) is not None
    assert simulator_identity_core_credentials(SIMULATOR_IDENTITY_ENV) is not None


def test_twin_core_query_credentials_enforce_exact_scope_and_audience() -> None:
    class Provider:
        def token(self) -> str:
            return "signed-service-token"

    adapter = TwinCoreFacilityQueryCredentials(Provider())
    assert (
        adapter.access_token(
            audience="manufacturing-core", scope=FACILITY_STATE_READ_SCOPE
        )
        == "signed-service-token"
    )
    with pytest.raises(
        ServiceAuthConfigError, match="CORE_FACILITY_QUERY_BINDING_REJECTED"
    ):
        adapter.access_token(audience="other-service", scope=FACILITY_STATE_READ_SCOPE)
    with pytest.raises(
        ServiceAuthConfigError, match="CORE_FACILITY_QUERY_BINDING_REJECTED"
    ):
        adapter.access_token(audience="manufacturing-core", scope="core:*")


def test_twin_scheduling_facts_credentials_request_only_the_separate_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import cap_demo_runtime.service_auth as service_auth

    captured = {}

    class Provider:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def token(self):
            return "scheduling-facts-token"

    monkeypatch.setattr(service_auth, "ClientCredentialsProvider", Provider)
    adapter = twin_core_scheduling_facts_credentials(TWIN_ENV)
    assert isinstance(adapter, TwinCoreSchedulingFactsCredentials)
    assert captured["client_id"] == "cap-twin"
    assert captured["token_url"] == KEYCLOAK_TOKEN_URL
    assert captured["scopes"] == frozenset({CORE_SCHEDULING_FACTS_READ_SCOPE})
    assert (
        adapter.access_token(
            audience=CORE_AUDIENCE, scope=CORE_SCHEDULING_FACTS_READ_SCOPE
        )
        == "scheduling-facts-token"
    )
    with pytest.raises(
        ServiceAuthConfigError, match="SCHEDULING_FACTS_BINDING_REJECTED"
    ):
        adapter.access_token(audience=CORE_AUDIENCE, scope=FACILITY_STATE_READ_SCOPE)


def test_twin_event_history_credentials_request_only_the_rebuild_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import cap_demo_runtime.service_auth as service_auth

    captured = {}

    class Provider:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def token(self):
            return "event-history-token"

    monkeypatch.setattr(service_auth, "ClientCredentialsProvider", Provider)
    adapter = twin_core_event_history_credentials(TWIN_EVENT_HISTORY_ENV)
    assert isinstance(adapter, TwinCoreEventHistoryCredentials)
    assert captured["client_id"] == "cap-twin"
    assert captured["token_url"] == KEYCLOAK_TOKEN_URL
    assert captured["scopes"] == frozenset({CORE_EVENT_HISTORY_READ_SCOPE})
    assert (
        adapter.access_token(
            audience=CORE_AUDIENCE, scope=CORE_EVENT_HISTORY_READ_SCOPE
        )
        == "event-history-token"
    )
    with pytest.raises(
        ServiceAuthConfigError, match="CORE_EVENT_HISTORY_BINDING_REJECTED"
    ):
        adapter.access_token(
            audience=CORE_AUDIENCE, scope=CORE_SCHEDULING_FACTS_READ_SCOPE
        )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CAP_CORE_CLIENT_ID", "cap-ai-intelligence"),
        ("CAP_CORE_EVENT_HISTORY_SCOPE", "core:lot:dispatch"),
        ("CAP_CORE_TOKEN_URL", "http://attacker/token"),
    ],
)
def test_twin_event_history_factory_fails_closed_on_broad_bindings(name, value):
    with pytest.raises(ServiceAuthConfigError):
        twin_core_event_history_credentials({**TWIN_EVENT_HISTORY_ENV, name: value})


@pytest.mark.parametrize("name", sorted(CORE_ENV))
def test_core_verifier_refuses_missing_configuration(name: str) -> None:
    with pytest.raises(ServiceAuthConfigError, match=name):
        core_service_verifier({**CORE_ENV, name: " "})


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CAP_SERVICE_AUTH_ISSUER", "http://attacker/realms/cap-platform"),
        ("CAP_SERVICE_AUTH_JWKS_URL", "http://attacker/jwks"),
        ("CAP_SERVICE_AUTH_AUDIENCE", "manufacturing-core-admin"),
    ],
)
def test_core_verifier_rejects_noncanonical_keycloak_binding(
    name: str, value: str
) -> None:
    with pytest.raises(ServiceAuthConfigError, match="canonical Keycloak"):
        core_service_verifier({**CORE_ENV, name: value})


@pytest.mark.parametrize("name", sorted(TWIN_ENV))
def test_twin_credentials_refuse_missing_configuration(name: str) -> None:
    env = {k: v for k, v in TWIN_ENV.items() if k != name}
    with pytest.raises(ServiceAuthConfigError, match=name):
        twin_core_credentials(env)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CAP_CORE_CLIENT_ID", "cap-automation-dispatch"),
        ("CAP_CORE_CLIENT_SCOPE", f"{FACILITY_STATE_READ_SCOPE} core:lot:dispatch"),
    ],
)
def test_twin_credentials_reject_widened_binding(name: str, value: str) -> None:
    with pytest.raises(ServiceAuthConfigError, match="not exact"):
        twin_core_credentials({**TWIN_ENV, name: value})


@pytest.mark.parametrize("name", sorted(AUTOMATION_ENV))
def test_automation_dispatch_credentials_refuse_missing_configuration(
    name: str,
) -> None:
    env = {k: v for k, v in AUTOMATION_ENV.items() if k != name}
    with pytest.raises(ServiceAuthConfigError, match=name):
        automation_dispatch_core_credentials(env)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CAP_AUTOMATION_CORE_CLIENT_ID", "cap-twin"),
        ("CAP_AUTOMATION_CORE_CLIENT_SCOPE", "core:facility-state:read"),
        ("CAP_AUTOMATION_CORE_CLIENT_SCOPE", "core:lot:dispatch wildcard"),
    ],
)
def test_automation_dispatch_credentials_reject_widened_binding(
    name: str, value: str
) -> None:
    with pytest.raises(ServiceAuthConfigError, match="not exact"):
        automation_dispatch_core_credentials({**AUTOMATION_ENV, name: value})


def test_automation_credentials_reject_noncanonical_token_endpoint() -> None:
    with pytest.raises(ServiceAuthConfigError, match="canonical Keycloak"):
        automation_dispatch_core_credentials(
            {**AUTOMATION_ENV, "CAP_AUTOMATION_CORE_TOKEN_URL": "http://attacker/token"}
        )


@pytest.mark.parametrize("name", sorted(SIMULATOR_IDENTITY_ENV))
def test_simulator_identity_credentials_refuse_missing_configuration(
    name: str,
) -> None:
    env = {k: v for k, v in SIMULATOR_IDENTITY_ENV.items() if k != name}
    with pytest.raises(ServiceAuthConfigError, match=name):
        simulator_identity_core_credentials(env)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CAP_CORE_IDENTITY_CLIENT_ID", "cap-ai-intelligence"),
        ("CAP_CORE_IDENTITY_SCOPE", "core:simulator-identity:read core:lot:dispatch"),
        ("CAP_CORE_IDENTITY_SCOPE", "core:simulator-identity:*"),
        ("CAP_CORE_IDENTITY_TOKEN_URL", "http://attacker/token"),
    ],
)
def test_simulator_identity_credentials_reject_widened_binding(
    name: str, value: str
) -> None:
    with pytest.raises(ServiceAuthConfigError, match="exact|canonical Keycloak"):
        simulator_identity_core_credentials({**SIMULATOR_IDENTITY_ENV, name: value})


@pytest.mark.parametrize("header", [None, "", "Basic x", "X-CAP-Service cap-twin"])
def test_requests_without_a_bearer_token_are_refused(header: str | None) -> None:
    with pytest.raises(ServiceAuthError, match="BEARER_TOKEN_REQUIRED"):
        authenticate_service(core_service_verifier(CORE_ENV), header)


def test_core_schedule_activation_simulator_credentials_exact_binding() -> None:
    env = {
        "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID": "cap-core-schedule-activation-facts-reader",
        "CAP_SCHEDULE_ACTIVATION_FACTS_TOKEN_URL": (
            "http://keycloak:8080/realms/cap-platform/protocol/openid-connect/token"
        ),
        "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET": "test-secret",
        "CAP_SCHEDULE_ACTIVATION_FACTS_SIMULATOR_SCOPE": "simulator:world-context:read",
    }
    provider = core_schedule_activation_simulator_credentials(env)
    assert provider is not None

    with pytest.raises(ServiceAuthConfigError):
        core_schedule_activation_simulator_credentials(
            {**env, "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID": "cap-ai-intelligence"}
        )
    with pytest.raises(ServiceAuthConfigError):
        core_schedule_activation_simulator_credentials(
            {
                **env,
                "CAP_SCHEDULE_ACTIVATION_FACTS_SIMULATOR_SCOPE": (
                    "simulator:world-context:read simulator:physical-state:read"
                ),
            }
        )
    with pytest.raises(ServiceAuthConfigError):
        core_schedule_activation_simulator_credentials(
            {
                k: v
                for k, v in env.items()
                if k != "CAP_SCHEDULE_ACTIVATION_FACTS_SIMULATOR_SCOPE"
            }
        )
