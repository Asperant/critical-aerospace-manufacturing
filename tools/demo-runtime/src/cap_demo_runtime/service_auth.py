"""WP-SEC-002 — service-to-service credentials of the demo runtime.

Core verifies the Twin's Keycloak client-credentials token on its internal
facility-state query; the Twin obtains that token. Both are configured only from
the environment that ``infra/compose/stack.sh`` writes (demo-core.env,
demo-twin.env); a missing value is a configuration error, never an open door.

Core middleware usage::

    principal = authenticate_service(verifier, request.headers.get("authorization"))
    principal.require_scope(FACILITY_STATE_READ_SCOPE)

and then builds its trusted context from ``principal.client_id`` and
``principal.scopes``; identity or permission headers are never read.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Protocol

from cap_service_auth import (
    ClientCredentialsProvider,
    JwksKeySource,
    ServicePrincipal,
    ServiceTokenVerifier,
    bearer_token,
)

FACILITY_STATE_READ_SCOPE = "core:facility-state:read"
ORDER_QUERY_READ_SCOPE = "core:order-query:read"
RCA_OPERATIONAL_CONTEXT_READ_SCOPE = "core.rca-operational-context.read"
CORE_SCHEDULING_FACTS_READ_SCOPE = "core:scheduling-facts:read"
CORE_EVENT_HISTORY_READ_SCOPE = "core:event-history:read"
DISPATCH_LOT_SCOPE = "core:lot:dispatch"
SIMULATOR_IDENTITY_READ_SCOPE = "core:simulator-identity:read"
SIMULATOR_HISTORY_LIFECYCLE_READ_SCOPE = "core:simulator-history-lifecycle:read"
DISPATCH_POLICY_FACTS_READ_SCOPE = "core:dispatch-policy-facts:read"
SCHEDULE_ACTIVATION_SCOPE = "core:schedule:activate"
CORE_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID = "cap-core-schedule-activation-facts-reader"
SCHEDULER_DISPATCH_FACTS_SCOPE = "scheduler:dispatch-facts:read"
VALIDATOR_SCHEDULE_EVIDENCE_SCOPE = "validator:schedule-evidence:read"
HITL_SCHEDULE_APPROVAL_READ_SCOPE = "hitl:approval:read"
SIMULATOR_WORLD_CONTEXT_READ_SCOPE = "simulator:world-context:read"
HITL_APPROVAL_VERIFY_SCOPE = "hitl:approval:verify"
HITL_APPROVAL_CONSUME_SCOPE = "hitl:approval:consume"
CORE_APPROVAL_CLIENT_ID = "cap-core-approval"
SIMULATOR_HISTORY_CLIENT_ID = "cap-simulator-history"
SIMULATOR_HISTORY_LIFECYCLE_READER_CLIENT_ID = (
    "cap-simulator-history-core-lifecycle-reader"
)
DISPATCH_LOT_CLIENT_ID = "cap-automation-dispatch"
SCHEDULE_ACTIVATION_CLIENT_ID = "cap-automation-schedule-activation"
AI_CORE_ORDER_QUERY_CLIENT_ID = "cap-ai-core-reader"
BFF_ORDER_QUERY_CLIENT_ID = "cap-operations-bff"
ORDER_QUERY_CLIENT_IDS = frozenset(
    {AI_CORE_ORDER_QUERY_CLIENT_ID, BFF_ORDER_QUERY_CLIENT_ID}
)
AUTOMATION_POLICY_READER_CLIENT_ID = "cap-automation-policy-reader"
KEYCLOAK_ISSUER = "http://keycloak:8080/realms/cap-platform"
KEYCLOAK_JWKS_URL = f"{KEYCLOAK_ISSUER}/protocol/openid-connect/certs"
KEYCLOAK_TOKEN_URL = f"{KEYCLOAK_ISSUER}/protocol/openid-connect/token"
CORE_AUDIENCE = "manufacturing-core"


class ServiceAuthConfigError(RuntimeError):
    pass


class TokenProvider(Protocol):
    def token(self) -> str: ...


class TwinCoreFacilityQueryCredentials:
    """Adapt the Twin's exact client-credentials scope to the Core port."""

    def __init__(self, provider: TokenProvider) -> None:
        self._provider = provider

    def access_token(self, *, audience: str, scope: str) -> str:
        if audience != "manufacturing-core" or scope != FACILITY_STATE_READ_SCOPE:
            raise ServiceAuthConfigError("CORE_FACILITY_QUERY_BINDING_REJECTED")
        return self._provider.token()


class TwinCoreSchedulingFactsCredentials:
    """Adapt the second, exact optional Core grant to the Twin query port."""

    def __init__(self, provider: ClientCredentialsProvider) -> None:
        self._provider = provider

    def access_token(self, *, audience: str, scope: str) -> str:
        if audience != CORE_AUDIENCE or scope != CORE_SCHEDULING_FACTS_READ_SCOPE:
            raise ServiceAuthConfigError("CORE_SCHEDULING_FACTS_BINDING_REJECTED")
        return self._provider.token()


class TwinCoreEventHistoryCredentials:
    """Adapt the exact Twin rebuild-only Core history grant."""

    def __init__(self, provider: ClientCredentialsProvider) -> None:
        self._provider = provider

    def access_token(self, *, audience: str, scope: str) -> str:
        if audience != CORE_AUDIENCE or scope != CORE_EVENT_HISTORY_READ_SCOPE:
            raise ServiceAuthConfigError("CORE_EVENT_HISTORY_BINDING_REJECTED")
        return self._provider.token()


class SimulatorHistoryCoreLifecycleCredentials:
    """Adapt the dedicated Simulator's exact Core lifecycle-history grant."""

    def __init__(self, provider: ClientCredentialsProvider) -> None:
        self._provider = provider

    def access_token(self, *, audience: str, scope: str) -> str:
        if audience != CORE_AUDIENCE or scope != SIMULATOR_HISTORY_LIFECYCLE_READ_SCOPE:
            raise ServiceAuthConfigError("CORE_SIMULATOR_HISTORY_BINDING_REJECTED")
        return self._provider.token()


def _required(environ: Mapping[str, str], name: str) -> str:
    value = environ.get(name, "").strip()
    if not value:
        raise ServiceAuthConfigError(f"{name} is not set")
    return value


def core_service_verifier(
    environ: Mapping[str, str] = os.environ,
) -> ServiceTokenVerifier:
    """Core's verifier of calling service principals (demo-core.env)."""
    clients = frozenset(
        c
        for c in _required(environ, "CAP_SERVICE_AUTH_ALLOWED_CLIENTS").split(",")
        if c.strip()
    )
    issuer = _required(environ, "CAP_SERVICE_AUTH_ISSUER")
    jwks_url = _required(environ, "CAP_SERVICE_AUTH_JWKS_URL")
    audience = _required(environ, "CAP_SERVICE_AUTH_AUDIENCE")
    if (
        issuer != KEYCLOAK_ISSUER
        or jwks_url != KEYCLOAK_JWKS_URL
        or audience != CORE_AUDIENCE
    ):
        raise ServiceAuthConfigError(
            "Core service verifier is not bound to canonical Keycloak"
        )
    return ServiceTokenVerifier(
        issuer=issuer,
        audience=audience,
        allowed_clients=frozenset(c.strip() for c in clients),
        keys=JwksKeySource(jwks_url),
    )


def twin_core_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ClientCredentialsProvider:
    """The Twin's token source for the Core facility-state query (demo-twin.env)."""
    scopes = frozenset(_required(environ, "CAP_CORE_CLIENT_SCOPE").split())
    client_id = _required(environ, "CAP_CORE_CLIENT_ID")
    if client_id != "cap-twin" or scopes != {FACILITY_STATE_READ_SCOPE}:
        raise ServiceAuthConfigError("Twin Core capability binding is not exact")
    _required(environ, "CAP_CORE_CLIENT_SECRET")
    return ClientCredentialsProvider(
        token_url=_required(environ, "CAP_CORE_TOKEN_URL"),
        client_id=client_id,
        scopes=scopes,
        secret_env="CAP_CORE_CLIENT_SECRET",
        environ=environ,
    )


def twin_core_facility_query_credentials(
    environ: Mapping[str, str] = os.environ,
) -> TwinCoreFacilityQueryCredentials:
    """Return the exact audience/scope-bound Core query credential port."""
    return TwinCoreFacilityQueryCredentials(twin_core_credentials(environ))


def twin_core_scheduling_facts_credentials(
    environ: Mapping[str, str] = os.environ,
) -> TwinCoreSchedulingFactsCredentials:
    """Request only the separately approved Core scheduling-facts capability."""
    client_id = _required(environ, "CAP_CORE_CLIENT_ID")
    _required(environ, "CAP_CORE_CLIENT_SECRET")
    token_url = _required(environ, "CAP_CORE_TOKEN_URL")
    if client_id != "cap-twin" or token_url != KEYCLOAK_TOKEN_URL:
        raise ServiceAuthConfigError("Twin scheduling-facts identity rejected")
    return TwinCoreSchedulingFactsCredentials(
        ClientCredentialsProvider(
            token_url=token_url,
            client_id=client_id,
            scopes=frozenset({CORE_SCHEDULING_FACTS_READ_SCOPE}),
            secret_env="CAP_CORE_CLIENT_SECRET",
            environ=environ,
        )
    )


def twin_core_event_history_credentials(
    environ: Mapping[str, str] = os.environ,
) -> TwinCoreEventHistoryCredentials:
    """Request only the separately approved Core event-history capability."""
    client_id = _required(environ, "CAP_CORE_CLIENT_ID")
    token_url = _required(environ, "CAP_CORE_TOKEN_URL")
    scope = _required(environ, "CAP_CORE_EVENT_HISTORY_SCOPE")
    _required(environ, "CAP_CORE_CLIENT_SECRET")
    if (
        client_id != "cap-twin"
        or token_url != KEYCLOAK_TOKEN_URL
        or scope != CORE_EVENT_HISTORY_READ_SCOPE
    ):
        raise ServiceAuthConfigError("Twin event-history identity rejected")
    return TwinCoreEventHistoryCredentials(
        ClientCredentialsProvider(
            token_url=token_url,
            client_id=client_id,
            scopes=frozenset({CORE_EVENT_HISTORY_READ_SCOPE}),
            secret_env="CAP_CORE_CLIENT_SECRET",
            environ=environ,
        )
    )


def simulator_history_core_lifecycle_credentials(
    environ: Mapping[str, str] = os.environ,
) -> SimulatorHistoryCoreLifecycleCredentials:
    """Request only the dedicated read-only Core lifecycle-history grant."""
    client_id = _required(environ, "CAP_CORE_HISTORY_FACTS_CLIENT_ID")
    token_url = _required(environ, "CAP_CORE_HISTORY_FACTS_TOKEN_URL")
    scope = _required(environ, "CAP_CORE_HISTORY_FACTS_SCOPE")
    _required(environ, "CAP_CORE_HISTORY_FACTS_CLIENT_SECRET")
    if (
        client_id != SIMULATOR_HISTORY_LIFECYCLE_READER_CLIENT_ID
        or token_url != KEYCLOAK_TOKEN_URL
        or scope != SIMULATOR_HISTORY_LIFECYCLE_READ_SCOPE
    ):
        raise ServiceAuthConfigError(
            "Simulator Core lifecycle-history identity rejected"
        )
    return SimulatorHistoryCoreLifecycleCredentials(
        ClientCredentialsProvider(
            token_url=token_url,
            client_id=client_id,
            scopes=frozenset({SIMULATOR_HISTORY_LIFECYCLE_READ_SCOPE}),
            secret_env="CAP_CORE_HISTORY_FACTS_CLIENT_SECRET",
            environ=environ,
        )
    )


def twin_scheduling_snapshot_verifier() -> ServiceTokenVerifier:
    """Verify only the AI client against Twin's exact resource audience."""
    return ServiceTokenVerifier(
        issuer=KEYCLOAK_ISSUER,
        audience="digital-twin-service",
        allowed_clients=frozenset({"cap-ai-intelligence"}),
        keys=JwksKeySource(KEYCLOAK_JWKS_URL),
    )


def automation_dispatch_core_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ClientCredentialsProvider:
    """Automation's exact CHG-086 DispatchLot-only Core client binding."""
    client_id = _required(environ, "CAP_AUTOMATION_CORE_CLIENT_ID")
    scope_value = _required(environ, "CAP_AUTOMATION_CORE_CLIENT_SCOPE")
    scopes = frozenset(scope_value.split())
    _required(environ, "CAP_AUTOMATION_CORE_CLIENT_SECRET")
    if client_id != DISPATCH_LOT_CLIENT_ID or scopes != {DISPATCH_LOT_SCOPE}:
        raise ServiceAuthConfigError("Automation Core capability binding is not exact")
    token_url = _required(environ, "CAP_AUTOMATION_CORE_TOKEN_URL")
    if token_url != KEYCLOAK_TOKEN_URL:
        raise ServiceAuthConfigError(
            "Automation token endpoint is not canonical Keycloak"
        )
    return ClientCredentialsProvider(
        token_url=token_url,
        client_id=client_id,
        scopes=scopes,
        secret_env="CAP_AUTOMATION_CORE_CLIENT_SECRET",
        environ=environ,
    )


def simulator_identity_core_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ClientCredentialsProvider:
    """Simulator's exact read-only Core identity-snapshot capability."""
    token_url = _required(environ, "CAP_CORE_IDENTITY_TOKEN_URL")
    client_id = _required(environ, "CAP_CORE_IDENTITY_CLIENT_ID")
    scopes = frozenset(_required(environ, "CAP_CORE_IDENTITY_SCOPE").split())
    _required(environ, "CAP_CORE_IDENTITY_CLIENT_SECRET")
    if token_url != KEYCLOAK_TOKEN_URL:
        raise ServiceAuthConfigError(
            "Simulator identity token endpoint is not canonical Keycloak"
        )
    if client_id != SIMULATOR_HISTORY_CLIENT_ID or scopes != {
        SIMULATOR_IDENTITY_READ_SCOPE
    }:
        raise ServiceAuthConfigError(
            "Simulator Core identity capability binding is not exact"
        )
    return ClientCredentialsProvider(
        token_url=token_url,
        client_id=client_id,
        scopes=scopes,
        secret_env="CAP_CORE_IDENTITY_CLIENT_SECRET",
        environ=environ,
    )


def core_approval_credentials(
    environ: Mapping[str, str] = os.environ,
) -> tuple[ClientCredentialsProvider, ClientCredentialsProvider]:
    """Return disjoint verify and consume credential providers for Core HITL checks."""
    client_id = _required(environ, "CAP_CORE_APPROVAL_CLIENT_ID")
    token_url = _required(environ, "CAP_CORE_APPROVAL_TOKEN_URL")
    _required(environ, "CAP_CORE_APPROVAL_CLIENT_SECRET")
    if client_id != CORE_APPROVAL_CLIENT_ID or token_url != KEYCLOAK_TOKEN_URL:
        raise ServiceAuthConfigError("Core HITL approval identity rejected")
    verify_provider = ClientCredentialsProvider(
        token_url=token_url,
        client_id=client_id,
        scopes=frozenset({HITL_APPROVAL_VERIFY_SCOPE}),
        secret_env="CAP_CORE_APPROVAL_CLIENT_SECRET",
        environ=environ,
    )
    consume_provider = ClientCredentialsProvider(
        token_url=token_url,
        client_id=client_id,
        scopes=frozenset({HITL_APPROVAL_CONSUME_SCOPE}),
        secret_env="CAP_CORE_APPROVAL_CLIENT_SECRET",
        environ=environ,
    )
    return verify_provider, consume_provider


def core_schedule_activation_facts_credentials(
    environ: Mapping[str, str] = os.environ,
) -> tuple[
    ClientCredentialsProvider, ClientCredentialsProvider, ClientCredentialsProvider
]:
    """Return disjoint Scheduler, Validator, and HITL credential providers for Core activation."""
    client_id = _required(environ, "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID")
    token_url = _required(environ, "CAP_SCHEDULE_ACTIVATION_FACTS_TOKEN_URL")
    _required(environ, "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET")
    scheduler_scope = _required(
        environ, "CAP_SCHEDULE_ACTIVATION_FACTS_SCHEDULER_SCOPE"
    )
    validator_scope = _required(
        environ, "CAP_SCHEDULE_ACTIVATION_FACTS_VALIDATOR_SCOPE"
    )
    approval_scope = _required(environ, "CAP_SCHEDULE_ACTIVATION_FACTS_APPROVAL_SCOPE")
    if (
        client_id != CORE_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID
        or token_url != KEYCLOAK_TOKEN_URL
        or scheduler_scope != SCHEDULER_DISPATCH_FACTS_SCOPE
        or validator_scope != VALIDATOR_SCHEDULE_EVIDENCE_SCOPE
        or approval_scope != HITL_SCHEDULE_APPROVAL_READ_SCOPE
    ):
        raise ServiceAuthConfigError("Core schedule activation facts identity rejected")
    return (
        ClientCredentialsProvider(
            token_url=token_url,
            client_id=client_id,
            scopes=frozenset({scheduler_scope}),
            secret_env="CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET",
            environ=environ,
        ),
        ClientCredentialsProvider(
            token_url=token_url,
            client_id=client_id,
            scopes=frozenset({validator_scope}),
            secret_env="CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET",
            environ=environ,
        ),
        ClientCredentialsProvider(
            token_url=token_url,
            client_id=client_id,
            scopes=frozenset({approval_scope}),
            secret_env="CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET",
            environ=environ,
        ),
    )


def core_schedule_activation_simulator_credentials(
    environ: Mapping[str, str] = os.environ,
) -> ClientCredentialsProvider:
    """Return exact-scope Simulator world-context credential provider for Core activation."""
    client_id = _required(environ, "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID")
    token_url = _required(environ, "CAP_SCHEDULE_ACTIVATION_FACTS_TOKEN_URL")
    _required(environ, "CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET")
    simulator_scope = _required(
        environ, "CAP_SCHEDULE_ACTIVATION_FACTS_SIMULATOR_SCOPE"
    )
    if (
        client_id != CORE_SCHEDULE_ACTIVATION_FACTS_CLIENT_ID
        or token_url != KEYCLOAK_TOKEN_URL
        or simulator_scope != SIMULATOR_WORLD_CONTEXT_READ_SCOPE
    ):
        raise ServiceAuthConfigError(
            "Core schedule activation Simulator world-context identity rejected"
        )
    return ClientCredentialsProvider(
        token_url=token_url,
        client_id=client_id,
        scopes=frozenset({simulator_scope}),
        secret_env="CAP_SCHEDULE_ACTIVATION_FACTS_CLIENT_SECRET",
        environ=environ,
    )


def authenticate_service(
    verifier: ServiceTokenVerifier, authorization: str | None
) -> ServicePrincipal:
    """The verified calling service of a request's Authorization header value."""
    return verifier.verify(bearer_token(authorization))
