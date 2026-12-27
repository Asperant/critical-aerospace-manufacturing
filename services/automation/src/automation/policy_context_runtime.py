"""Authenticated producer transports and composition root for DispatchLot policy.

Each producer request obtains and verifies a separate Keycloak token with one exact
resource scope and audience. Producer payloads are strict internal projections of
CHG-101's versioned read contracts; missing/unavailable data is returned as no fact,
which leaves ``TrustedDispatchPolicyContext`` fail-closed.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import fields
from datetime import UTC, datetime
from typing import Any, get_type_hints
from urllib.parse import urlsplit

import httpx
from cap_authority_policy import AuthorityPolicy
from cap_service_auth import (
    ClientCredentialsProvider,
    JwksKeySource,
    ServiceAuthError,
    ServicePrincipal,
    ServiceTokenVerifier,
)

from automation.trusted_policy_context import (
    CoreDispatchFacts,
    DispatchFactPorts,
    PolicyDispatchFacts,
    ScheduleDispatchFacts,
    SimulatorDispatchFacts,
    TrustedDispatchPolicyContext,
    ValidationDispatchFacts,
)

ISSUER = "http://keycloak:8080/realms/cap-platform"
TOKEN_URL = f"{ISSUER}/protocol/openid-connect/token"
JWKS_URL = f"{ISSUER}/protocol/openid-connect/certs"
CLIENT_ID = "cap-automation-policy-reader"
_SECRET_ENV = "CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET"


class PolicyReaderConfigError(ValueError):
    """A runtime binding is missing or exceeds the exact CHG-101 grant."""


class AuthenticatedReadUnavailable(RuntimeError):
    """A producer returned no usable current read; callers must deny."""


class _TokenSource:
    def __init__(
        self,
        *,
        scope: str,
        audience: str,
        environ: Mapping[str, str],
        provider_factory: Callable[..., Any] = ClientCredentialsProvider,
        verifier_factory: Callable[..., Any] = ServiceTokenVerifier,
        jwks_factory: Callable[..., Any] = JwksKeySource,
    ) -> None:
        token_url = environ.get("CAP_AUTOMATION_POLICY_READER_TOKEN_URL", "").strip()
        client_id = environ.get("CAP_AUTOMATION_POLICY_READER_CLIENT_ID", "").strip()
        if token_url != TOKEN_URL or client_id != CLIENT_ID:
            raise PolicyReaderConfigError(
                "policy reader is not bound to canonical Keycloak"
            )
        if not environ.get(_SECRET_ENV, "").strip():
            raise PolicyReaderConfigError("policy reader client secret is unavailable")
        self._scope = scope
        self._audience = audience
        self._provider = provider_factory(
            token_url=token_url,
            client_id=client_id,
            scopes=frozenset({scope}),
            secret_env=_SECRET_ENV,
            environ=environ,
        )
        self._verifier = verifier_factory(
            issuer=ISSUER,
            audience=audience,
            allowed_clients=frozenset({CLIENT_ID}),
            keys=jwks_factory(JWKS_URL),
        )

    def authorization(self) -> str:
        try:
            token = self._provider.token()
            principal: ServicePrincipal = self._verifier.verify(token)
        except (ServiceAuthError, Exception) as exc:
            raise AuthenticatedReadUnavailable("resource token rejected") from exc
        if (
            principal.client_id != CLIENT_ID
            or principal.audience != self._audience
            or principal.scopes != frozenset({self._scope})
        ):
            raise AuthenticatedReadUnavailable("resource token binding rejected")
        return f"Bearer {token}"


class AuthenticatedFactReader:
    """GET one exact producer contract using a resource-specific verified token."""

    def __init__(
        self,
        *,
        endpoint: str,
        scope: str,
        audience: str,
        contract_version: str,
        fact_type: type,
        environ: Mapping[str, str],
        get: Callable[..., Any] = httpx.get,
        token_factory: Callable[..., _TokenSource] = _TokenSource,
    ) -> None:
        parsed = urlsplit(endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise PolicyReaderConfigError("producer endpoint is invalid")
        if not contract_version:
            raise PolicyReaderConfigError("producer contract is required")
        self._endpoint = endpoint
        self._contract = contract_version
        self._fact_type = fact_type
        self._get = get
        self._token = token_factory(scope=scope, audience=audience, environ=environ)

    def read(self, binding: Any) -> Any | None:
        selectors = {
            "world_id": binding.world_id,
            "environment_id": binding.environment_id,
            "proposal_id": binding.proposal_id,
            "proposal_revision": binding.proposal_revision,
            "plan_id": binding.plan_id,
            "plan_digest": binding.plan_digest,
            "lot_id": binding.target_id,
        }
        try:
            response = self._get(
                self._endpoint,
                params=selectors,
                headers={"Authorization": self._token.authorization()},
                timeout=5.0,
            )
            if response.status_code != 200:
                return None
            body = response.json()
            if (
                not isinstance(body, Mapping)
                or set(body) != {"contract_version", "query_binding", "facts"}
                or body["contract_version"] != self._contract
                or body["query_binding"] != selectors
            ):
                return None
            return _decode_fact(self._fact_type, body["facts"])
        except Exception:
            return None


def _decode_fact(fact_type: type, value: object) -> object | None:
    if not isinstance(value, Mapping):
        return None
    declared = fields(fact_type)
    names = {item.name for item in declared}
    if set(value) != names:
        return None
    hints = get_type_hints(fact_type)
    parsed: dict[str, object] = {}
    for name, item in ((field.name, value[field.name]) for field in declared):
        expected = hints[name]
        if expected is datetime:
            if not isinstance(item, str):
                return None
            try:
                instant = datetime.fromisoformat(item.replace("Z", "+00:00"))
            except ValueError:
                return None
            if instant.tzinfo is None or instant.utcoffset() != UTC.utcoffset(None):
                return None
            parsed[name] = instant
        elif expected is bool:
            if type(item) is not bool:
                return None
            parsed[name] = item
        elif expected is str:
            if not isinstance(item, str):
                return None
            parsed[name] = item
        else:
            return None
    try:
        return fact_type(**parsed)
    except (TypeError, ValueError):
        return None


class _CanonicalPolicyFacts:
    def __init__(self, policy: AuthorityPolicy) -> None:
        self._policy = policy
        actions = policy._actions  # pyright: ignore[reportPrivateUsage]
        action = actions.get("DispatchLot")
        if not isinstance(action, Mapping) or action.get("action_version") != 1:
            raise PolicyReaderConfigError("DispatchLot is absent from canonical policy")
        worlds = action.get("allowed_world_types")
        if (
            not isinstance(worlds, list)
            or not worlds
            or any(not isinstance(world, str) for world in worlds)
        ):
            raise PolicyReaderConfigError("DispatchLot world policy is malformed")
        self._worlds = frozenset(worlds)

    def read(self, binding: Any) -> PolicyDispatchFacts | None:
        if (binding.command_type, binding.command_version) != ("DispatchLot", 1):
            return None
        return PolicyDispatchFacts(
            policy_version=self._policy.policy_version,
            policy_revision=self._policy.policy_version,
            action_id="DispatchLot",
            action_version=1,
            allowed_world_types=self._worlds,
        )


def _required_endpoint(environ: Mapping[str, str], name: str) -> str:
    endpoint = environ.get(name, "").strip()
    if not endpoint:
        raise PolicyReaderConfigError(f"{name} is not set")
    return endpoint


def build_trusted_dispatch_policy_context(
    environ: Mapping[str, str] = os.environ,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    get: Callable[..., Any] = httpx.get,
    token_factory: Callable[..., _TokenSource] = _TokenSource,
) -> TrustedDispatchPolicyContext:
    """Build the production composition root; absent services fail at context time."""
    resources = (
        (
            "core",
            "CAP_AUTOMATION_POLICY_CORE_FACTS_URL",
            "core:dispatch-policy-facts:read",
            "manufacturing-core",
            "core.dispatch-policy-facts.v2",
            CoreDispatchFacts,
        ),
        (
            "scheduler",
            "CAP_AUTOMATION_POLICY_SCHEDULER_FACTS_URL",
            "scheduler:dispatch-facts:read",
            "manufacturing-scheduler",
            "scheduler.dispatch-facts-query.v1",
            ScheduleDispatchFacts,
        ),
        (
            "validator",
            "CAP_AUTOMATION_POLICY_VALIDATOR_FACTS_URL",
            "validator:schedule-evidence:read",
            "schedule-validator",
            "scheduler.schedule-validation-evidence.v1",
            ValidationDispatchFacts,
        ),
        (
            "simulator",
            "CAP_AUTOMATION_POLICY_SIMULATOR_FACTS_URL",
            "simulator:physical-state:read",
            "manufacturing-simulator",
            "simulator.physical-state-query.v1",
            SimulatorDispatchFacts,
        ),
    )
    readers = {
        key: AuthenticatedFactReader(
            endpoint=_required_endpoint(environ, url_env),
            scope=scope,
            audience=audience,
            contract_version=contract,
            fact_type=fact_type,
            environ=environ,
            get=get,
            token_factory=token_factory,
        )
        for key, url_env, scope, audience, contract, fact_type in resources
    }
    try:
        policy = AuthorityPolicy.load_default()
    except Exception as exc:
        raise PolicyReaderConfigError("canonical authority policy unavailable") from exc
    return TrustedDispatchPolicyContext(
        DispatchFactPorts(
            core=readers["core"],
            scheduler=readers["scheduler"],
            validator=readers["validator"],
            simulator=readers["simulator"],
            policy=_CanonicalPolicyFacts(policy),
        ),
        clock=clock,
    )


def canonical_transport_config(environ: Mapping[str, str]) -> dict[str, object]:
    """Expose non-secret exact bindings for diagnostics and deployment checks."""
    return {
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "token_url": TOKEN_URL,
        "jwks_url": JWKS_URL,
        "resource_urls": {
            resource: _required_endpoint(environ, env_name)
            for resource, env_name in (
                ("core", "CAP_AUTOMATION_POLICY_CORE_FACTS_URL"),
                ("scheduler", "CAP_AUTOMATION_POLICY_SCHEDULER_FACTS_URL"),
                ("validator", "CAP_AUTOMATION_POLICY_VALIDATOR_FACTS_URL"),
                ("simulator", "CAP_AUTOMATION_POLICY_SIMULATOR_FACTS_URL"),
            )
        },
    }
