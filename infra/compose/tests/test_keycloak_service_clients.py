"""WP-SEC-002: service-principal reconciliation against a fake admin API (TEST-SEC-002-004)."""

from __future__ import annotations

import copy
import itertools
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from keycloak_service_clients import (  # noqa: E402
    HERE,
    SERVICE_FLAGS,
    Realm,
    ReconcileError,
    audience_mapper,
    load,
    reconcile,
)

DECLARATION = load(HERE / "service_clients.json")
SCOPE = "core:facility-state:read"
BFF_ORDER_QUERY_SCOPE = "core:order-query:read"
BFF_AUTOMATION_HISTORY_SCOPE = "automation:workflow-history:read"
AI_ORDER_QUERY_SCOPE = "core:order-query:read"
AI_RCA_CONTEXT_SCOPE = "core.rca-operational-context.read"
AI_CORE_READER_CLIENT = "cap-ai-core-reader"
BFF_AI_CREATE_SCOPE = "ai:agent-run:create"
BFF_AI_READ_SCOPE = "ai:agent-run:read"
BFF_HITL_READ_SCOPE = "hitl:approval:read"
BFF_HITL_CREATE_SCOPE = "hitl:approval:create"
BFF_HITL_DECIDE_SCOPE = "hitl:approval:decide"
BFF_AUTOMATION_HISTORY_SCOPE = "automation:workflow-history:read"
BFF_SCOPES = {
    BFF_ORDER_QUERY_SCOPE,
    BFF_AI_CREATE_SCOPE,
    BFF_AI_READ_SCOPE,
    BFF_HITL_READ_SCOPE,
    BFF_HITL_CREATE_SCOPE,
    BFF_HITL_DECIDE_SCOPE,
    BFF_AUTOMATION_HISTORY_SCOPE,
}
AI_TWIN_SCOPE = "twin:scheduling-snapshot:read"
AI_SIMULATOR_WORLD_CONTEXT_SCOPE = "simulator:world-context:read"
VISION_OBSERVATION_SCOPE = "vision:inspection-observation:read"
CORE_SCHEDULE_READER_SCOPES = {
    "scheduler:dispatch-facts:read",
    "validator:schedule-evidence:read",
    "hitl:approval:read",
    "simulator:world-context:read",
}
SCHEDULING_FACTS_SCOPE = "core:scheduling-facts:read"
EVENT_HISTORY_SCOPE = "core:event-history:read"
DISPATCH_SCOPE = "core:lot:dispatch"
SCHEDULE_ACTIVATION_SCOPE = "core:schedule:activate"
SIMULATOR_IDENTITY_SCOPE = "core:simulator-identity:read"
SIMULATOR_HISTORY_FACTS_SCOPE = "core:simulator-history-lifecycle:read"
POLICY_READER_SCOPES = {
    "core:dispatch-policy-facts:read",
    "scheduler:dispatch-facts:read",
    "validator:schedule-evidence:read",
    "simulator:physical-state:read",
}
ENV = {
    "CAP_KEYCLOAK_TWIN_CLIENT_SECRET": "twin-secret",
    "CAP_KEYCLOAK_AI_CLIENT_SECRET": "ai-secret",
    "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET": "ai-core-reader-secret",
    "CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET": "core-schedule-facts-secret",
    "CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET": "sim-history-vision-secret",
    "CAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET": "ai-vision-reader-secret",
    "CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET": "synthetic-credential-fixture",
    "CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET": "dispatch-secret",
    "CAP_KEYCLOAK_SCHEDULE_ACTIVATION_CLIENT_SECRET": "schedule-secret",
    "CAP_KEYCLOAK_SIMULATOR_HISTORY_CLIENT_SECRET": "sim-history-secret",
    "CAP_KEYCLOAK_AUTOMATION_POLICY_READER_CLIENT_SECRET": "policy-reader-secret",
    "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET": "fake-operations-bff-credential",
    "CAP_KEYCLOAK_CORE_APPROVAL_CLIENT_SECRET": "core-approval-secret",
}
BASE = "http://kc/admin/realms/cap-platform"


class FakeKeycloak:
    def __init__(self) -> None:
        ids = itertools.count(1)
        self.next_id = lambda: f"id-{next(ids)}"
        self.scopes: dict[str, dict[str, Any]] = {
            "profile": {
                "id": "s-profile",
                "name": "profile",
                "protocol": "openid-connect",
                "attributes": {},
            },
            "roles": {
                "id": "s-roles",
                "name": "roles",
                "protocol": "openid-connect",
                "attributes": {},
            },
            "email": {
                "id": "s-email",
                "name": "email",
                "protocol": "openid-connect",
                "attributes": {},
            },
        }
        self.clients: dict[str, dict[str, Any]] = {}
        self.secrets: dict[str, str] = {}
        self.optional: dict[str, set[str]] = {}
        self.default: dict[str, set[str]] = {}
        self.writes: list[str] = []
        self.calls: list[str] = []
        self.add_client(
            {"clientId": "cap-platform-smoke", "serviceAccountsEnabled": True},
            "smoke-secret",
        )

    def add_client(self, body: dict[str, Any], secret: str) -> str:
        internal = self.next_id()
        self.clients[internal] = {**copy.deepcopy(body), "id": internal}
        self.clients[internal].pop("secret", None)
        self.secrets[internal] = secret
        self.optional[internal], self.default[internal] = (
            set(),
            {"email", "profile", "roles"},
        )
        return internal

    def call(self, url: str, *, method: str = "GET", body: Any = None) -> Any:
        assert url.startswith(BASE)
        path = url[len(BASE) :]
        self.calls.append(f"{method} {path.split('?')[0]}")
        if method != "GET":
            self.writes.append(f"{method} {path.split('?')[0]}")
        parts = path.split("?")[0].strip("/").split("/")
        if parts == ["client-scopes"]:
            if method == "POST":
                scope = {**copy.deepcopy(body), "id": self.next_id()}
                self.scopes[scope["name"]] = scope
                return None
            return [copy.deepcopy(s) for s in self.scopes.values()]
        if parts == ["clients"]:
            if method == "POST":
                self.add_client(body, body["secret"])
                return None
            if "clientId=" in path:
                wanted = path.split("clientId=")[1].replace("%3A", ":")
                return [
                    copy.deepcopy(c)
                    for c in self.clients.values()
                    if c["clientId"] == wanted
                ]
            return [copy.deepcopy(c) for c in self.clients.values()]
        internal = parts[1]
        if len(parts) == 2 and method == "PUT":
            secret = body.pop("secret")
            self.clients[internal] = {**body, "id": internal}
            self.secrets[internal] = secret
            return None
        if parts[2] == "client-secret":
            return {"type": "secret", "value": self.secrets[internal]}
        kind = parts[2].split("-")[0]
        held = self.optional if kind == "optional" else self.default
        if len(parts) == 4 and method == "DELETE":
            name = next(n for n, s in self.scopes.items() if s["id"] == parts[3])
            held[internal].discard(name)
            return None
        if len(parts) == 4 and method == "PUT":
            name = next(n for n, s in self.scopes.items() if s["id"] == parts[3])
            held[internal].add(name)
            return None
        return [{"name": n} for n in sorted(held[internal])]

    def by_client_id(self, client_id: str) -> str:
        return next(i for i, c in self.clients.items() if c["clientId"] == client_id)


def run(kc: FakeKeycloak, env: dict[str, str] | None = None) -> list[str]:
    return reconcile(
        Realm("http://kc", "cap-platform", kc.call),
        DECLARATION,
        ENV if env is None else env,
    )


def test_fresh_realm_gets_scope_client_and_optional_grant() -> None:
    kc = FakeKeycloak()
    changes = run(kc)
    assert (
        f"client cap-ai-core-reader granted optional {AI_ORDER_QUERY_SCOPE}" in changes
    )
    assert f"client cap-ai-intelligence granted optional {AI_TWIN_SCOPE}" in changes
    assert f"client cap-twin granted optional {EVENT_HISTORY_SCOPE}" in changes
    assert (
        "client cap-core-schedule-activation-facts-reader granted optional hitl:approval:read"
        in changes
    )
    assert (
        f"client cap-operations-bff granted optional {BFF_AI_CREATE_SCOPE}" in changes
    )
    assert f"client cap-operations-bff granted optional {BFF_AI_READ_SCOPE}" in changes
    assert (
        f"client cap-operations-bff granted optional {BFF_HITL_READ_SCOPE}" in changes
    )
    assert (
        f"client cap-operations-bff granted optional {BFF_HITL_DECIDE_SCOPE}" in changes
    )
    assert (
        f"client cap-operations-bff granted optional {BFF_AUTOMATION_HISTORY_SCOPE}"
        in changes
    )
    assert not any("removed optional" in change for change in changes)
    scope = kc.scopes[SCOPE]
    assert scope["attributes"]["include.in.token.scope"] == "true"
    assert [
        m["config"]["included.custom.audience"] for m in scope["protocolMappers"]
    ] == ["manufacturing-core"]
    twin = kc.by_client_id("cap-twin")
    assert {k: kc.clients[twin][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[twin] == "twin-secret"
    assert kc.optional[twin] == {SCOPE, SCHEDULING_FACTS_SCOPE, EVENT_HISTORY_SCOPE}
    assert SCOPE not in kc.default[twin]
    assert SCHEDULING_FACTS_SCOPE not in kc.default[twin]
    assert EVENT_HISTORY_SCOPE not in kc.default[twin]
    assert not (kc.default[twin] & {"email", "profile", "roles"})
    schedule = kc.by_client_id("cap-automation-schedule-activation")
    assert {k: kc.clients[schedule][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[schedule] == "schedule-secret"
    assert kc.optional[schedule] == {SCHEDULE_ACTIVATION_SCOPE}
    assert not (kc.default[schedule] & {"email", "profile", "roles"})
    history = kc.by_client_id("cap-simulator-history")
    assert {k: kc.clients[history][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[history] == "sim-history-secret"
    assert kc.optional[history] == {SIMULATOR_IDENTITY_SCOPE}
    assert not (kc.default[history] & {"email", "profile", "roles"})
    policy_reader = kc.by_client_id("cap-automation-policy-reader")
    assert {k: kc.clients[policy_reader][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[policy_reader] == "policy-reader-secret"
    assert kc.optional[policy_reader] == POLICY_READER_SCOPES
    assert SCHEDULING_FACTS_SCOPE not in kc.optional[policy_reader]
    assert not (kc.default[policy_reader] & {"email", "profile", "roles"})
    operations_bff = kc.by_client_id("cap-operations-bff")
    assert {k: kc.clients[operations_bff][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[operations_bff] == "fake-operations-bff-credential"
    assert kc.optional[operations_bff] == BFF_SCOPES
    assert not (kc.default[operations_bff] & {"email", "profile", "roles"})
    ai = kc.by_client_id("cap-ai-intelligence")
    assert {k: kc.clients[ai][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[ai] == "ai-secret"
    assert kc.optional[ai] == {AI_TWIN_SCOPE, AI_SIMULATOR_WORLD_CONTEXT_SCOPE}
    ai_core = kc.by_client_id("cap-ai-core-reader")
    assert {k: kc.clients[ai_core][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[ai_core] == "ai-core-reader-secret"
    assert kc.optional[ai_core] == {AI_ORDER_QUERY_SCOPE, AI_RCA_CONTEXT_SCOPE}
    activation_facts = kc.by_client_id("cap-core-schedule-activation-facts-reader")
    assert {k: kc.clients[activation_facts][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[activation_facts] == "core-schedule-facts-secret"
    assert kc.optional[activation_facts] == CORE_SCHEDULE_READER_SCOPES
    vision_reader = kc.by_client_id("cap-simulator-history-vision-reader")
    assert {k: kc.clients[vision_reader][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[vision_reader] == "sim-history-vision-secret"
    assert kc.optional[vision_reader] == {VISION_OBSERVATION_SCOPE}
    ai_vision_reader = kc.by_client_id("cap-ai-vision-reader")
    assert {k: kc.clients[ai_vision_reader][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[ai_vision_reader] == "ai-vision-reader-secret"
    assert kc.optional[ai_vision_reader] == {VISION_OBSERVATION_SCOPE}
    history = kc.by_client_id("cap-simulator-history")
    assert kc.optional[history] == {SIMULATOR_IDENTITY_SCOPE}
    assert VISION_OBSERVATION_SCOPE not in kc.optional[history]
    assert not (kc.default[ai] & {"email", "profile", "roles"})
    assert not (kc.default[ai] & {"email", "profile"})
    automation = kc.by_client_id("cap-automation-dispatch")
    assert {k: kc.clients[automation][k] for k in SERVICE_FLAGS} == SERVICE_FLAGS
    assert kc.secrets[automation] == "dispatch-secret"
    assert kc.optional[automation] == {DISPATCH_SCOPE}
    assert DISPATCH_SCOPE not in kc.default[automation]
    assert not (kc.default[automation] & {"email", "profile", "roles"})
    assert not (kc.default[twin] & {"email", "profile", "roles"})


def test_second_run_is_unchanged_and_writes_nothing() -> None:
    kc = FakeKeycloak()
    run(kc)
    kc.writes.clear()
    assert run(kc) == [] and kc.writes == []


def test_drifted_client_flags_and_rotated_secret_are_restored() -> None:
    kc = FakeKeycloak()
    run(kc)
    twin = kc.by_client_id("cap-twin")
    kc.clients[twin]["directAccessGrantsEnabled"] = True
    assert run(
        kc,
        {
            **ENV,
            "CAP_KEYCLOAK_TWIN_CLIENT_SECRET": "rotated",
        },
    ) == ["client cap-twin updated"]
    assert (
        kc.clients[twin]["directAccessGrantsEnabled"] is False
        and kc.secrets[twin] == "rotated"
    )


def test_scope_on_a_foreign_client_fails_closed_without_touching_it() -> None:
    kc = FakeKeycloak()
    run(kc)
    smoke = kc.by_client_id("cap-platform-smoke")
    kc.optional[smoke].add(SCOPE)
    kc.writes.clear()
    with pytest.raises(
        ReconcileError, match="cap-platform-smoke holds capability scopes"
    ):
        run(kc)
    assert kc.writes == [] and SCOPE in kc.optional[smoke]


def test_capability_as_default_scope_fails_closed() -> None:
    kc = FakeKeycloak()
    run(kc)
    kc.default[kc.by_client_id("cap-twin")].add(SCOPE)
    with pytest.raises(ReconcileError, match="as a default scope"):
        run(kc)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda s: s.update(protocolMappers=[audience_mapper("operations-bff")]),
            "audience mappers",
        ),
        (
            lambda s: s.update(
                protocolMappers=[audience_mapper("manufacturing-core")] * 2
            ),
            "audience mappers",
        ),
        (lambda s: s.update(protocolMappers=[]), "audience mappers"),
        (
            lambda s: s["attributes"].update({"include.in.token.scope": "false"}),
            "scope claim",
        ),
    ],
)
def test_existing_scope_with_wrong_shape_fails_closed(
    mutate: Any, message: str
) -> None:
    kc = FakeKeycloak()
    run(kc)
    mutate(kc.scopes[SCOPE])
    with pytest.raises(ReconcileError, match=message):
        run(kc)


def test_missing_secret_fails_before_creating_the_client() -> None:
    kc = FakeKeycloak()
    with pytest.raises(
        ReconcileError, match="CAP_KEYCLOAK_TWIN_CLIENT_SECRET is not set"
    ):
        run(kc, {})
    assert all(c["clientId"] != "cap-twin" for c in kc.clients.values())


def test_missing_dispatch_secret_does_not_create_automation_principal() -> None:
    kc = FakeKeycloak()
    env = {
        "CAP_KEYCLOAK_TWIN_CLIENT_SECRET": "twin-secret",
        "CAP_KEYCLOAK_AI_CLIENT_SECRET": "ai-secret",
        "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET": "ai-core-reader-secret",
        "CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET": "core-schedule-facts-secret",
        "CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET": "sim-history-vision-secret",
        "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET": "fake-operations-bff-credential",
        "CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET": "synthetic-credential-fixture",
    }
    with pytest.raises(
        ReconcileError,
        match="CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET is not set",
    ):
        run(kc, env)
    assert all(
        client["clientId"] != "cap-automation-dispatch"
        for client in kc.clients.values()
    )


def test_missing_ai_secret_does_not_create_an_ai_principal() -> None:
    kc = FakeKeycloak()
    env = {
        "CAP_KEYCLOAK_TWIN_CLIENT_SECRET": "twin-secret",
        "CAP_KEYCLOAK_AUTOMATION_DISPATCH_CLIENT_SECRET": "dispatch-secret",
        "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET": "ai-core-reader-secret",
        "CAP_KEYCLOAK_CORE_SCHEDULE_ACTIVATION_FACTS_READER_CLIENT_SECRET": "core-schedule-facts-secret",
        "CAP_KEYCLOAK_SIMULATOR_HISTORY_VISION_READER_CLIENT_SECRET": "sim-history-vision-secret",
        "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET": "fake-operations-bff-credential",
        "CAP_KEYCLOAK_SIMULATOR_HISTORY_CORE_LIFECYCLE_READER_CLIENT_SECRET": "synthetic-credential-fixture",
    }
    with pytest.raises(
        ReconcileError, match="CAP_KEYCLOAK_AI_CLIENT_SECRET is not set"
    ):
        run(kc, env)
    assert all(
        client["clientId"] != "cap-ai-intelligence" for client in kc.clients.values()
    )


def test_missing_core_reader_secret_does_not_create_the_core_reader() -> None:
    kc = FakeKeycloak()
    env = {
        key: value
        for key, value in ENV.items()
        if key != "CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET"
    }
    with pytest.raises(
        ReconcileError,
        match="CAP_KEYCLOAK_AI_CORE_READER_CLIENT_SECRET is not set",
    ):
        run(kc, env)
    assert all(
        client["clientId"] != AI_CORE_READER_CLIENT for client in kc.clients.values()
    )


def test_authorized_service_clients_have_disjoint_exact_capabilities() -> None:
    declarations = {
        c["client_id"]: set(c["optional_scopes"]) for c in DECLARATION["clients"]
    }
    assert declarations["cap-automation-schedule-activation"] == {
        SCHEDULE_ACTIVATION_SCOPE
    }
    assert declarations["cap-simulator-history"] == {SIMULATOR_IDENTITY_SCOPE}
    assert declarations["cap-core-approval"] == {
        "hitl:approval:verify",
        "hitl:approval:consume",
    }
    assert SCHEDULE_ACTIVATION_SCOPE not in declarations["cap-simulator-history"]
    assert (
        SIMULATOR_IDENTITY_SCOPE
        not in declarations["cap-automation-schedule-activation"]
    )
    assert declarations["cap-automation-policy-reader"] == POLICY_READER_SCOPES
    assert "core:lot:dispatch" not in declarations["cap-automation-policy-reader"]
    assert "core:schedule:activate" not in declarations["cap-automation-policy-reader"]
    assert declarations["cap-automation-dispatch"] == {DISPATCH_SCOPE}
    assert declarations["cap-operations-bff"] == BFF_SCOPES
    assert BFF_AUTOMATION_HISTORY_SCOPE not in declarations["cap-automation-dispatch"]
    assert BFF_AUTOMATION_HISTORY_SCOPE not in declarations["cap-ai-intelligence"]
    assert declarations["cap-ai-core-reader"] == {
        AI_ORDER_QUERY_SCOPE,
        AI_RCA_CONTEXT_SCOPE,
    }
    assert declarations["cap-ai-intelligence"] == {
        AI_TWIN_SCOPE,
        AI_SIMULATOR_WORLD_CONTEXT_SCOPE,
    }
    assert (
        declarations["cap-core-schedule-activation-facts-reader"]
        == CORE_SCHEDULE_READER_SCOPES
    )
    assert declarations["cap-simulator-history-vision-reader"] == {
        VISION_OBSERVATION_SCOPE
    }
    assert declarations["cap-simulator-history-core-lifecycle-reader"] == {
        SIMULATOR_HISTORY_FACTS_SCOPE
    }
    assert declarations["cap-ai-vision-reader"] == {VISION_OBSERVATION_SCOPE}
    assert declarations["cap-simulator-history"] == {SIMULATOR_IDENTITY_SCOPE}
    assert declarations["cap-core-approval"] == {
        "hitl:approval:verify",
        "hitl:approval:consume",
    }
    assert VISION_OBSERVATION_SCOPE not in declarations["cap-simulator-history"]
    assert SIMULATOR_HISTORY_FACTS_SCOPE not in declarations["cap-simulator-history"]


def test_policy_reader_scopes_are_bound_to_their_resource_audiences() -> None:
    scopes = {scope["name"]: scope["audience"] for scope in DECLARATION["scopes"]}
    assert {name: scopes[name] for name in POLICY_READER_SCOPES} == {
        "core:dispatch-policy-facts:read": "manufacturing-core",
        "scheduler:dispatch-facts:read": "manufacturing-scheduler",
        "validator:schedule-evidence:read": "schedule-validator",
        "simulator:physical-state:read": "manufacturing-simulator",
    }
    assert scopes[BFF_ORDER_QUERY_SCOPE] == "manufacturing-core"
    assert scopes[BFF_AI_CREATE_SCOPE] == "ai-intelligence-service"
    assert scopes[BFF_AI_READ_SCOPE] == "ai-intelligence-service"
    assert scopes[BFF_HITL_READ_SCOPE] == "hitl-approval-service"
    assert scopes[BFF_HITL_DECIDE_SCOPE] == "hitl-approval-service"
    assert scopes[AI_ORDER_QUERY_SCOPE] == "manufacturing-core"
    assert scopes[AI_RCA_CONTEXT_SCOPE] == "manufacturing-core"
    assert scopes[AI_TWIN_SCOPE] == "digital-twin-service"
    assert scopes[AI_SIMULATOR_WORLD_CONTEXT_SCOPE] == "manufacturing-simulator"
    assert scopes[VISION_OBSERVATION_SCOPE] == "vision-service"
    assert scopes[BFF_AUTOMATION_HISTORY_SCOPE] == "automation-service"


def test_core_scope_is_removed_only_after_dedicated_reader_readback() -> None:
    kc = FakeKeycloak()
    run(kc)
    ai = kc.by_client_id("cap-ai-intelligence")
    core_reader = kc.by_client_id("cap-ai-core-reader")
    kc.optional[ai].add(AI_ORDER_QUERY_SCOPE)
    kc.writes.clear()

    changes = run(kc)

    assert AI_ORDER_QUERY_SCOPE not in kc.optional[ai]
    assert kc.optional[ai] == {AI_TWIN_SCOPE, AI_SIMULATOR_WORLD_CONTEXT_SCOPE}
    assert kc.optional[core_reader] == {AI_ORDER_QUERY_SCOPE, AI_RCA_CONTEXT_SCOPE}
    removal = f"DELETE /clients/{ai}/optional-client-scopes/"
    removal_index = next(
        index for index, call in enumerate(kc.calls) if call.startswith(removal)
    )
    assert any(
        call == f"GET /clients/{core_reader}/optional-client-scopes"
        for call in kc.calls[:removal_index]
    )
    assert any(
        "removed optional core:order-query:read after cap-ai-core-reader read-back" in c
        for c in changes
    )


def test_failed_dedicated_reader_readback_preserves_legacy_core_scope() -> None:
    kc = FakeKeycloak()
    run(kc)
    ai = kc.by_client_id("cap-ai-intelligence")
    core_reader = kc.by_client_id("cap-ai-core-reader")
    kc.optional[ai].add(AI_ORDER_QUERY_SCOPE)
    call = kc.call

    def missing_reader_scope(url: str, *, method: str = "GET", body: Any = None) -> Any:
        if f"/clients/{core_reader}/optional-client-scopes" in url and method == "GET":
            return []
        return call(url, method=method, body=body)

    with pytest.raises(ReconcileError, match="optional scopes missing after read-back"):
        reconcile(
            Realm("http://kc", "cap-platform", missing_reader_scope), DECLARATION, ENV
        )

    assert AI_ORDER_QUERY_SCOPE in kc.optional[ai]


def test_declaration_rejects_undeclared_scope(tmp_path: Path) -> None:
    bad = copy.deepcopy(DECLARATION)
    bad["clients"][0]["optional_scopes"] = ["core:commands:write"]
    path = tmp_path / "d.json"
    import json

    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ReconcileError, match="undeclared scopes"):
        load(path)


def test_scope_removal_barrier_allows_builtin_oidc_optional_scopes_and_rejects_extra_capability_scope() -> (
    None
):
    kc = FakeKeycloak()
    run(kc)
    core_reader = kc.by_client_id("cap-ai-core-reader")
    for builtin in (
        "address",
        "microprofile-jwt",
        "offline_access",
        "organization",
        "phone",
    ):
        kc.optional[core_reader].add(builtin)
    assert run(kc) == []

    # An extra undeclared capability scope must still fail closed on read-back
    kc.optional[core_reader].add("core:lot:dispatch")
    with pytest.raises(ReconcileError, match="scope read-back failed"):
        run(kc)


def test_missing_ai_vision_reader_secret_fails_closed() -> None:
    kc = FakeKeycloak()
    env = {
        key: value
        for key, value in ENV.items()
        if key != "CAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET"
    }
    with pytest.raises(
        ReconcileError,
        match="CAP_KEYCLOAK_AI_VISION_READER_CLIENT_SECRET is not set",
    ):
        run(kc, env)
    assert all(
        client["clientId"] != "cap-ai-vision-reader" for client in kc.clients.values()
    )
