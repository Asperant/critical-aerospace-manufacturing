from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from ai_intelligence.application import (
    CLIENT_ID,
    POLICY_VERSION,
    SERVICE_AUDIENCE,
    SERVICE_READ_SCOPE,
    SERVICE_SCOPE,
    TOOLSET_VERSION,
    AgentRunApplication,
    AgentRunRecord,
    AgentRunStoreError,
    create_app,
)
from ai_intelligence.orchestrator import DeterministicOrchestrator
from ai_intelligence.root_cause_assessment import build_assessment, build_assessment_v2
from ai_intelligence.runtime_composition import AuthenticatedAiToolRuntime
from ai_intelligence.tool_registry import ToolRegistry
from cap_service_auth import (
    ActorContextSigner,
    ActorContextVerifier,
    ServicePrincipal,
)
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).parents[3]
SCHEMA = (
    ROOT
    / "services/ai-intelligence/contracts/v1/ai.application-invocation.v1.schema.json"
)
TRACEPARENT = "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01"


class ServiceVerifier:
    def __init__(self, *, client: str = CLIENT_ID, scopes=frozenset({SERVICE_SCOPE})):
        self.client = client
        self.scopes = scopes

    def verify(self, _token: str) -> ServicePrincipal:
        return ServicePrincipal(
            client_id=self.client,
            subject="service-account",
            audience=SERVICE_AUDIENCE,
            scopes=self.scopes,
            expires_at=datetime.now(UTC) + timedelta(minutes=1),
        )


class MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[str, AgentRunRecord] = {}
        self.key_to_run: dict[str, str] = {}
        self.last_binding: dict[str, Any] = {}

    async def check(self) -> None:
        return None

    async def reserve(self, **values: Any) -> tuple[AgentRunRecord, bool]:
        self.last_binding = values
        key = values["idempotency_key"]
        existing_id = self.key_to_run.get(key)
        if existing_id is not None:
            existing = self.rows[existing_id]
            if existing.request_digest != values["request_digest"]:
                raise AgentRunStoreError("IDEMPOTENCY_CONFLICT")
            return existing, False
        record = AgentRunRecord(
            agent_run_id=values["agent_run_id"],
            state="ACCEPTED",
            state_history=("CREATED", "AUTHENTICATED", "CONTEXT_BOUND", "ACCEPTED"),
            policy_version=POLICY_VERSION,
            toolset_version=TOOLSET_VERSION,
            request_digest=values["request_digest"],
            output=None,
            failure_code=None,
        )
        self.rows[record.agent_run_id] = record
        self.key_to_run[key] = record.agent_run_id
        return record, True

    async def finish(self, **values: Any) -> AgentRunRecord:
        old = self.rows[values["agent_run_id"]]
        record = AgentRunRecord(
            agent_run_id=old.agent_run_id,
            state=values["state"],
            state_history=values["state_history"],
            policy_version=old.policy_version,
            toolset_version=old.toolset_version,
            request_digest=old.request_digest,
            output=values["output"],
            failure_code=values["failure_code"],
        )
        self.rows[record.agent_run_id] = record
        return record

    async def get_authorized(self, **values: Any) -> AgentRunRecord | None:
        record = self.rows.get(values["agent_run_id"])
        if record is None:
            return None
        binding = self.last_binding
        if any(
            binding.get(key) != value
            for key, value in values.items()
            if key != "agent_run_id"
        ):
            return None
        return record


class NoProvider:
    def estimate_input_tokens(self, _request: object) -> int:
        raise AssertionError("deterministic triage must not use a model provider")

    async def generate(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("deterministic triage must not use a model provider")


def invocation() -> dict[str, Any]:
    return {
        "schema_version": "ai.application-invocation.v1",
        "agent_run_id": str(uuid4()),
        "world_id": "WORLD-1",
        "run_id": "RUN-1",
        "branch_id": "BRANCH-1",
        "correlation_id": "CORR-1",
        "idempotency_key": "idempotency-key-0001",
        "task_type": "SIGNAL_TRIAGE",
        "input_context": {
            "case_id": "CASE-1",
            "observations": [{"evidence_id": "OBS-1", "signal": "ANOMALOUS"}],
        },
    }


def application(
    *,
    service_verifier: ServiceVerifier | None = None,
    actor_verifier: ActorContextVerifier | None = None,
) -> tuple[AgentRunApplication, MemoryStore, ActorContextSigner]:
    store = MemoryStore()
    registry = ToolRegistry.load(ROOT, authorizer=lambda *_args: False)
    orchestrator = DeterministicOrchestrator(registry, NoProvider(), lambda _r: True)
    validator = Draft202012Validator(
        json.loads(SCHEMA.read_text(encoding="utf-8")),
        format_checker=FormatChecker(),
    )
    verifier, signer = _actor_pair()
    return (
        AgentRunApplication(
            service_verifier=service_verifier or ServiceVerifier(),  # type: ignore[arg-type]
            actor_verifier=actor_verifier or verifier,
            store=store,
            orchestrator=orchestrator,
            request_validator=validator,
        ),
        store,
        signer,
    )


def _actor_pair() -> tuple[ActorContextVerifier, ActorContextSigner]:
    private_key = Ed25519PrivateKey.generate()
    private_bytes = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_bytes = private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    signer = ActorContextSigner(
        issuer="operations-bff",
        idp_issuer="http://keycloak.test/realms/cap-platform",
        private_key=private_bytes,
    )
    verifier = ActorContextVerifier(
        issuer="operations-bff",
        idp_issuer="http://keycloak.test/realms/cap-platform",
        audience="ai-intelligence-service",
        public_key=public_bytes,
    )
    return verifier, signer


def _actor_assertion(signer: ActorContextSigner, body: dict[str, Any]) -> str:
    return signer.issue(
        subject="operator-1",
        roles=("MAINTENANCE_READ_ONLY",),
        authenticated_at=datetime.now(UTC) - timedelta(seconds=1),
        audience="ai-intelligence-service",
        world_id=body["world_id"],
        run_id=body["run_id"],
        branch_id=body["branch_id"],
        correlation_id=body["correlation_id"],
    )


def _invoke(
    app: AgentRunApplication,
    body: dict[str, Any],
    *,
    actor_assertion: str | None = None,
    signer: ActorContextSigner,
) -> AgentRunRecord:
    return asyncio.run(
        app.invoke(
            body,
            authorization="Bearer valid-service-token",
            actor_assertion=actor_assertion or _actor_assertion(signer, body),
            traceparent=TRACEPARENT,
            causation_id="CAUSE-1",
        )
    )


def test_authenticated_application_runs_deterministic_baseline_and_persists_provenance() -> (
    None
):
    app, store, signer = application()

    result = _invoke(app, invocation(), signer=signer)

    assert result.state == "COMPLETED"
    assert result.output is not None
    assert result.output["status"] == "REVIEW_REQUIRED"
    assert result.output["evidence_ids"] == ["OBS-1"]
    assert result.output["behavior_mode"] == "DETERMINISTIC_NON_LLM"
    assert result.policy_version == "signal-triage-v1"
    assert result.toolset_version == "ai.tool-interface.v1"
    assert len(result.request_digest) == 64
    assert store.last_binding["world_id"] == "WORLD-1"
    assert store.last_binding["run_id"] == "RUN-1"
    assert store.last_binding["branch_id"] == "BRANCH-1"
    assert store.last_binding["actor_subject"] == "operator-1"
    assert store.last_binding["traceparent"] == TRACEPARENT
    assert store.last_binding["causation_id"] == "CAUSE-1"


def test_exact_idempotent_replay_returns_durable_result_without_running_again() -> None:
    app, _store, signer = application()
    body = invocation()

    first = _invoke(app, body, signer=signer)
    second = _invoke(app, body, signer=signer)

    assert first.agent_run_id == second.agent_run_id
    assert second.idempotent_replay is True
    assert second.output == first.output


def test_changed_request_under_same_idempotency_key_is_rejected() -> None:
    app, _store, signer = application()
    body = invocation()
    _invoke(app, body, signer=signer)
    changed = dict(body)
    changed["input_context"] = {
        "case_id": "CASE-1",
        "observations": [{"evidence_id": "OBS-2", "signal": "NORMAL"}],
    }

    with pytest.raises(AgentRunStoreError, match="IDEMPOTENCY_CONFLICT"):
        _invoke(app, changed, signer=signer)


def test_untrusted_actor_body_fields_are_rejected_by_schema() -> None:
    app, _store, signer = application()
    body = invocation()
    body["actor_id"] = "spoofed-operator"

    with pytest.raises(AgentRunStoreError, match="INVALID_REQUEST"):
        _invoke(app, body, signer=signer)


def test_unapproved_task_and_tool_authority_are_not_exposed() -> None:
    app, store, signer = application()
    body = invocation()
    body["task_type"] = "PROPOSE_RECOVERY"

    with pytest.raises(AgentRunStoreError, match="INVALID_REQUEST"):
        _invoke(app, body, signer=signer)
    assert store.rows == {}

    client = TestClient(create_app(app))
    response = client.post(
        "/v1/protected-actions/execute",
        headers={"Authorization": "Bearer valid-service-token"},
    )
    assert response.status_code == 404


def test_application_owns_and_closes_the_composed_tool_runtime() -> None:
    app_model, _store, _signer = application()

    class Client:
        closed = False

        async def aclose(self) -> None:
            self.closed = True

    client_resource = Client()
    runtime = AuthenticatedAiToolRuntime(
        registry=app_model.orchestrator._registry,
        _clients=(client_resource,),  # type: ignore[arg-type]
    )
    app = create_app(app_model, tool_runtime=runtime)
    assert app.state.ai_tool_runtime is runtime
    with TestClient(app) as client:
        assert client.get("/health/live").json() == {"status": "live"}
    assert client_resource.closed


def test_actor_assertion_scope_mismatch_fails_closed_before_storage() -> None:
    app, store, signer = application()
    body = invocation()
    assertion = _actor_assertion(signer, body)
    body["world_id"] = "WORLD-2"

    with pytest.raises(AgentRunStoreError, match="AUTHORIZATION_DENIED"):
        _invoke(app, body, actor_assertion=assertion, signer=signer)
    assert store.rows == {}


def test_wrong_service_client_or_extra_scope_is_denied() -> None:
    wrong_client, _, signer = application(
        service_verifier=ServiceVerifier(client="cap-ai-intelligence")
    )
    with pytest.raises(AgentRunStoreError, match="AUTHORIZATION_DENIED"):
        _invoke(wrong_client, invocation(), signer=signer)
    extra_scope, _, signer = application(
        service_verifier=ServiceVerifier(
            scopes=frozenset({SERVICE_SCOPE, "core:order-query:read"})
        )
    )
    with pytest.raises(AgentRunStoreError, match="AUTHORIZATION_DENIED"):
        _invoke(extra_scope, invocation(), signer=signer)


def test_http_surface_returns_safe_error_and_accepts_authenticated_baseline() -> None:
    app, _store, signer = application()
    client = TestClient(create_app(app))
    body = invocation()

    denied = client.post(
        "/v1/agent-runs",
        json=body,
        headers={
            "Authorization": "Bearer valid-service-token",
            "traceparent": TRACEPARENT,
        },
    )
    assert denied.status_code == 403
    assert denied.json() == {
        "schema_version": "ai.application-error.v1",
        "code": "AUTHORIZATION_DENIED",
    }

    accepted = client.post(
        "/v1/agent-runs",
        json=body,
        headers={
            "Authorization": "Bearer valid-service-token",
            "X-Cap-Actor-Context": _actor_assertion(signer, body),
            "traceparent": TRACEPARENT,
        },
    )
    assert accepted.status_code == 200
    result = accepted.json()
    assert result["schema_version"] == "ai.application-run.v1"
    assert result["state"] == "COMPLETED"
    assert result["output"]["behavior_mode"] == "DETERMINISTIC_NON_LLM"


def test_persisted_read_requires_exact_scope_and_actor_world_run_branch_binding() -> (
    None
):
    app, _store, signer = application()
    body = invocation()
    result = _invoke(app, body, signer=signer)
    # Invocation itself needs create; replace the verifier with the read-only exact scope.
    object.__setattr__(
        app, "service_verifier", ServiceVerifier(scopes=frozenset({SERVICE_READ_SCOPE}))
    )
    assertion = _actor_assertion(signer, body)

    record = asyncio.run(
        app.read(
            result.agent_run_id,
            world_id=body["world_id"],
            run_id=body["run_id"],
            branch_id=body["branch_id"],
            correlation_id=body["correlation_id"],
            authorization="Bearer valid-service-token",
            actor_assertion=assertion,
            traceparent=TRACEPARENT,
        )
    )
    assert record.output == result.output

    for field, value in (
        ("world_id", "OTHER-WORLD"),
        ("run_id", "OTHER-RUN"),
        ("branch_id", "OTHER-BRANCH"),
    ):
        other_context = dict(body, **{field: value})
        with pytest.raises(AgentRunStoreError, match="RUN_NOT_FOUND"):
            asyncio.run(
                app.read(
                    result.agent_run_id,
                    world_id=other_context["world_id"],
                    run_id=other_context["run_id"],
                    branch_id=other_context["branch_id"],
                    correlation_id=other_context["correlation_id"],
                    authorization="Bearer valid-service-token",
                    actor_assertion=_actor_assertion(signer, other_context),
                    traceparent=TRACEPARENT,
                )
            )


def test_persisted_read_denies_create_scope_and_hides_other_actor() -> None:
    app, _store, signer = application()
    body = invocation()
    result = _invoke(app, body, signer=signer)
    with pytest.raises(AgentRunStoreError, match="AUTHORIZATION_DENIED"):
        asyncio.run(
            app.read(
                result.agent_run_id,
                world_id=body["world_id"],
                run_id=body["run_id"],
                branch_id=body["branch_id"],
                correlation_id=body["correlation_id"],
                authorization="Bearer valid-service-token",
                actor_assertion=_actor_assertion(signer, body),
                traceparent=TRACEPARENT,
            )
        )


def test_persisted_read_validates_typed_rca_schema_and_world_binding() -> None:
    app, store, signer = application()
    body = invocation()
    result = _invoke(app, body, signer=signer)
    object.__setattr__(
        app, "service_verifier", ServiceVerifier(scopes=frozenset({SERVICE_READ_SCOPE}))
    )
    assessment = build_assessment(
        incident_id="CASE-1",
        world_id=body["world_id"],
        base_revision="revision-1",
        evidence=(),
        hypotheses=(),
        evidence_gaps=(
            {
                "source_type": "VISION_OBSERVATION",
                "status": "UNAVAILABLE",
                "reason": "Source query unavailable",
            },
        ),
        created_at=datetime(2026, 12, 22, tzinfo=UTC),
    )
    stored = store.rows[result.agent_run_id]
    store.rows[result.agent_run_id] = replace(stored, output=assessment)

    record = asyncio.run(
        app.read(
            result.agent_run_id,
            world_id=body["world_id"],
            run_id=body["run_id"],
            branch_id=body["branch_id"],
            correlation_id=body["correlation_id"],
            authorization="Bearer valid-service-token",
            actor_assertion=_actor_assertion(signer, body),
            traceparent=TRACEPARENT,
        )
    )
    assert record.output == assessment

    assessment_v2 = build_assessment_v2(
        incident_id="CASE-1",
        world_id=body["world_id"],
        base_revision="revision-1",
        evidence=(),
        hypotheses=(),
        evidence_gaps=(
            {
                "source_type": "VISION_OBSERVATION",
                "status": "UNAVAILABLE",
                "reason": "Source query unavailable",
            },
        ),
        created_at=datetime(2026, 12, 22, tzinfo=UTC),
    )
    store.rows[result.agent_run_id] = replace(stored, output=assessment_v2)
    record_v2 = asyncio.run(
        app.read(
            result.agent_run_id,
            world_id=body["world_id"],
            run_id=body["run_id"],
            branch_id=body["branch_id"],
            correlation_id=body["correlation_id"],
            authorization="Bearer valid-service-token",
            actor_assertion=_actor_assertion(signer, body),
            traceparent=TRACEPARENT,
        )
    )
    assert record_v2.output == assessment_v2

    store.rows[result.agent_run_id] = replace(
        stored,
        output={
            **assessment_v2,
            "documentary_evidence_set_sha256": "0" * 64,
        },
    )
    with pytest.raises(AgentRunStoreError, match="PERSISTENCE_UNAVAILABLE"):
        asyncio.run(
            app.read(
                result.agent_run_id,
                world_id=body["world_id"],
                run_id=body["run_id"],
                branch_id=body["branch_id"],
                correlation_id=body["correlation_id"],
                authorization="Bearer valid-service-token",
                actor_assertion=_actor_assertion(signer, body),
                traceparent=TRACEPARENT,
            )
        )

    store.rows[result.agent_run_id] = replace(
        stored,
        output={**assessment, "world_id": "OTHER-WORLD"},
    )
    with pytest.raises(AgentRunStoreError, match="PERSISTENCE_UNAVAILABLE"):
        asyncio.run(
            app.read(
                result.agent_run_id,
                world_id=body["world_id"],
                run_id=body["run_id"],
                branch_id=body["branch_id"],
                correlation_id=body["correlation_id"],
                authorization="Bearer valid-service-token",
                actor_assertion=_actor_assertion(signer, body),
                traceparent=TRACEPARENT,
            )
        )

    object.__setattr__(
        app, "service_verifier", ServiceVerifier(scopes=frozenset({SERVICE_READ_SCOPE}))
    )
    foreign_signer_verifier, foreign_signer = _actor_pair()
    object.__setattr__(app, "actor_verifier", foreign_signer_verifier)
    foreign_assertion = foreign_signer.issue(
        subject="operator-2",
        roles=("MAINTENANCE_READ_ONLY",),
        authenticated_at=datetime.now(UTC) - timedelta(seconds=1),
        audience="ai-intelligence-service",
        world_id=body["world_id"],
        run_id=body["run_id"],
        branch_id=body["branch_id"],
        correlation_id=body["correlation_id"],
    )
    with pytest.raises(AgentRunStoreError, match="RUN_NOT_FOUND"):
        asyncio.run(
            app.read(
                result.agent_run_id,
                world_id=body["world_id"],
                run_id=body["run_id"],
                branch_id=body["branch_id"],
                correlation_id=body["correlation_id"],
                authorization="Bearer valid-service-token",
                actor_assertion=foreign_assertion,
                traceparent=TRACEPARENT,
            )
        )
