from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from automation.policy_context_runtime import (
    ISSUER,
    TOKEN_URL,
    AuthenticatedFactReader,
    AuthenticatedReadUnavailable,
    PolicyReaderConfigError,
    _TokenSource,
    build_trusted_dispatch_policy_context,
)
from automation.trusted_policy_context import CoreDispatchFacts
from cap_service_auth import ServiceAuthError, ServicePrincipal
from doubles import binding_for, build

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
ENV = {
    "CAP_AUTOMATION_POLICY_READER_TOKEN_URL": TOKEN_URL,
    "CAP_AUTOMATION_POLICY_READER_CLIENT_ID": "cap-automation-policy-reader",
    "CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET": "test-secret",
}


class Provider:
    def __init__(self, token: str = "signed-token") -> None:
        self.value = token

    def token(self) -> str:
        return self.value


class Verifier:
    def __init__(self, principal: ServicePrincipal | None = None) -> None:
        self.principal = principal or ServicePrincipal(
            client_id="cap-automation-policy-reader",
            subject="cap-automation-policy-reader",
            audience="manufacturing-core",
            scopes=frozenset({"core:dispatch-policy-facts:read"}),
            expires_at=NOW + timedelta(minutes=3),
        )

    def verify(self, token: str) -> ServicePrincipal:
        if token == "bad-token":
            raise ServiceAuthError("ISSUER_MISMATCH")
        return self.principal


def token_source(
    *,
    principal: ServicePrincipal | None = None,
    scope: str = "core:dispatch-policy-facts:read",
    audience: str = "manufacturing-core",
) -> _TokenSource:
    return _TokenSource(
        scope=scope,
        audience=audience,
        environ=ENV,
        provider_factory=lambda **_: Provider(),
        verifier_factory=lambda **_: Verifier(principal),
        jwks_factory=lambda *_args, **_kwargs: object(),
    )


def test_policy_reader_token_request_is_bound_to_canonical_issuer_and_single_scope():
    seen: list[dict[str, object]] = []

    def provider_factory(**kwargs):
        seen.append(kwargs)
        return Provider()

    source = _TokenSource(
        scope="core:dispatch-policy-facts:read",
        audience="manufacturing-core",
        environ=ENV,
        provider_factory=provider_factory,
        verifier_factory=lambda **_: Verifier(),
        jwks_factory=lambda *_args, **_kwargs: object(),
    )
    assert source.authorization() == "Bearer signed-token"
    assert seen[0]["token_url"] == TOKEN_URL
    assert seen[0]["client_id"] == "cap-automation-policy-reader"
    assert seen[0]["scopes"] == frozenset({"core:dispatch-policy-facts:read"})
    assert (
        seen[0]["secret_env"] == "CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET"
    )


@pytest.mark.parametrize(
    "principal",
    [
        ServicePrincipal(
            "wrong-client",
            "sub",
            "manufacturing-core",
            frozenset({"core:dispatch-policy-facts:read"}),
            NOW + timedelta(minutes=1),
        ),
        ServicePrincipal(
            "cap-automation-policy-reader",
            "sub",
            "wrong-audience",
            frozenset({"core:dispatch-policy-facts:read"}),
            NOW + timedelta(minutes=1),
        ),
        ServicePrincipal(
            "cap-automation-policy-reader",
            "sub",
            "manufacturing-core",
            frozenset({"core:dispatch-policy-facts:read", "core:lot:dispatch"}),
            NOW + timedelta(minutes=1),
        ),
    ],
)
def test_reader_rejects_wrong_client_audience_or_scope_set(principal):
    source = token_source(principal=principal)
    with pytest.raises(AuthenticatedReadUnavailable):
        source.authorization()


def test_reader_rejects_noncanonical_issuer_or_missing_secret():
    with pytest.raises(PolicyReaderConfigError):
        _TokenSource(
            scope="core:dispatch-policy-facts:read",
            audience="manufacturing-core",
            environ={**ENV, "CAP_AUTOMATION_POLICY_READER_TOKEN_URL": "http://wrong"},
        )
    with pytest.raises(PolicyReaderConfigError):
        _TokenSource(
            scope="core:dispatch-policy-facts:read",
            audience="manufacturing-core",
            environ={k: v for k, v in ENV.items() if "CLIENT_SECRET" not in k},
        )
    assert ISSUER == "http://keycloak:8080/realms/cap-platform"


def test_fact_reader_rejects_contract_query_and_type_mismatch():
    binding = binding_for(build("dispatch").command)
    selectors = {
        "world_id": binding.world_id,
        "environment_id": binding.environment_id,
        "proposal_id": binding.proposal_id,
        "proposal_revision": binding.proposal_revision,
        "plan_id": binding.plan_id,
        "plan_digest": binding.plan_digest,
        "lot_id": binding.target_id,
    }
    facts = {
        "world_id": binding.world_id,
        "environment_id": binding.environment_id,
        "world_kind": "PRIMARY",
        "run_id": "run-1",
        "branch_id": "branch-1",
        "lot_id": binding.target_id,
        "lot_revision": "lot-r3",
        "lifecycle_state": "RELEASED",
        "execution_state": "QUEUED",
        "route_id": "route-7",
        "route_revision": "route-r8",
        "held": False,
        "captured_at": NOW.isoformat().replace("+00:00", "Z"),
        "active_schedule_status": "ACTIVE",
        "active_schedule_id": "schedule-1",
        "active_schedule_proposal_id": binding.proposal_id,
        "active_schedule_revision": "schedule-r4",
        "active_schedule_source_revision": "core-r11",
        "active_schedule_policy_revision": "1.2.0",
    }

    class Response:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    body = {
        "contract_version": "core.dispatch-policy-facts.v2",
        "query_binding": selectors,
        "facts": facts,
    }
    reader = AuthenticatedFactReader(
        endpoint="http://core/internal/policy-facts",
        scope="core:dispatch-policy-facts:read",
        audience="manufacturing-core",
        contract_version="core.dispatch-policy-facts.v2",
        fact_type=CoreDispatchFacts,
        environ=ENV,
        get=lambda *_args, **_kwargs: Response(body),
        token_factory=lambda **_: token_source(),
    )
    assert reader.read(binding) is not None
    mismatched = {**body, "query_binding": {**selectors, "world_id": "other"}}
    rejected = AuthenticatedFactReader(
        endpoint="http://core/internal/policy-facts",
        scope="core:dispatch-policy-facts:read",
        audience="manufacturing-core",
        contract_version="core.dispatch-policy-facts.v2",
        fact_type=CoreDispatchFacts,
        environ=ENV,
        get=lambda *_args, **_kwargs: Response(mismatched),
        token_factory=lambda **_: token_source(),
    )
    assert rejected.read(binding) is None
    wrong_type = {**body, "facts": {**facts, "held": "false"}}
    rejected_type = AuthenticatedFactReader(
        endpoint="http://core/internal/policy-facts",
        scope="core:dispatch-policy-facts:read",
        audience="manufacturing-core",
        contract_version="core.dispatch-policy-facts.v2",
        fact_type=CoreDispatchFacts,
        environ=ENV,
        get=lambda *_args, **_kwargs: Response(wrong_type),
        token_factory=lambda **_: token_source(),
    )
    assert rejected_type.read(binding) is None


def test_composition_root_fails_closed_without_all_authenticated_producers():
    missing = {**ENV}
    with pytest.raises(PolicyReaderConfigError):
        build_trusted_dispatch_policy_context(missing)


def test_production_guard_factory_wires_only_the_trusted_context_builder(
    monkeypatch: pytest.MonkeyPatch,
):
    import automation.activities as activities
    import automation.policy_context_runtime as runtime

    context = object()
    seen: dict[str, object] = {}

    class CapturingGuard:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    def build_context(environ, **kwargs):
        assert environ is ENV
        assert set(kwargs) == {"clock"}
        return context

    monkeypatch.setattr(runtime, "build_trusted_dispatch_policy_context", build_context)
    monkeypatch.setattr(activities, "GuardActivities", CapturingGuard)
    port = cast(Any, object())
    result = activities.build_production_guard_activities(
        gate=port,
        command_schema=port,
        state=port,
        approvals=port,
        validator=port,
        submitter=port,
        approval_requester=port,
        effects=port,
        ledger=port,
        environ=ENV,
        clock=lambda: NOW,
    )

    assert isinstance(result, CapturingGuard)
    assert seen["policy_contexts"] is context
    assert seen["ledger"] is port
