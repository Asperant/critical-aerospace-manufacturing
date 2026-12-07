"""Tests for WP-AI-005 provider identity, egress gate and deterministic fallback."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import pytest
from ai_intelligence.baseline import (
    DeterministicTriageBaseline,
    TriageObservation,
    TriageRequest,
    TriageSignal,
    TriageStatus,
)
from ai_intelligence.behavior import AIBehaviorBundle, ProviderIdentity, ProviderMode
from ai_intelligence.egress import (
    EgressAuditor,
    EgressAuditRecord,
    EgressDecision,
    EgressDenied,
    FieldEgressAttestation,
    OutboundPayload,
)
from ai_intelligence.provider import (
    AuthorizedProviderRequest,
    ProviderBindingError,
    ProviderCallRequest,
    ProviderExecutionError,
    ProviderFailureCode,
    ProviderGateway,
    ProviderResponse,
)

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def identity(mode: ProviderMode = ProviderMode.REMOTE) -> ProviderIdentity:
    return ProviderIdentity(
        provider_id="fixture-provider",
        model_id="fixture-model",
        mode=mode,
        provider_version="adapter-v1",
        model_revision="revision-a" if mode is not ProviderMode.DETERMINISTIC else None,
    )


def bundle(provider: ProviderIdentity | None = None) -> AIBehaviorBundle:
    return AIBehaviorBundle(
        provider=provider or identity(),
        prompt_version="prompt-v3",
        toolset_version="toolset-v2",
        retrieval_config_version="retrieval-v1",
        agent_config_version="agent-config-v4",
        runtime_config_version="runtime-v1",
        policy_guardrail_version="guardrails-v2",
    )


def attestation(
    path: str,
    *,
    secret: bool = False,
    oracle: bool = False,
    remote_allowed: bool = True,
) -> FieldEgressAttestation:
    return FieldEgressAttestation(
        path=path,
        source_ref="source:fixture-1",
        project_secret=secret,
        oracle_truth=oracle,
        external_processing_permitted=remote_allowed,
    )


def payload(
    *,
    secret: bool = False,
    oracle: bool = False,
    remote_allowed: bool = True,
) -> OutboundPayload:
    return OutboundPayload.from_mapping(
        {"question": "summarize current anomaly"},
        [
            attestation(
                "/question",
                secret=secret,
                oracle=oracle,
                remote_allowed=remote_allowed,
            )
        ],
    )


class StubProvider:
    def __init__(self, provider_identity: ProviderIdentity | None = None) -> None:
        self.identity = provider_identity or identity()
        self.requests: list[AuthorizedProviderRequest] = []

    async def complete(self, request: AuthorizedProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        return ProviderResponse(
            provider_id="fixture-provider",
            model_id="fixture-model",
            model_revision="revision-a",
            raw_output='{"status":"ABSTAIN"}',
        )


class ProgrammableProvider:
    def __init__(
        self,
        *,
        response: object,
        failure: BaseException | None = None,
        delay_seconds: float = 0,
    ) -> None:
        self.identity = identity()
        self.response = response
        self.failure = failure
        self.delay_seconds = delay_seconds
        self.requests: list[AuthorizedProviderRequest] = []

    async def complete(self, request: AuthorizedProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)
        if self.failure is not None:
            raise self.failure
        return cast(ProviderResponse, self.response)


def test_behavior_bundle_version_changes_with_any_versioned_constituent() -> None:
    initial = bundle()

    assert initial.version.startswith("sha256:")
    assert initial.version == bundle().version
    assert replace(initial, prompt_version="prompt-v4").version != initial.version
    assert replace(initial, toolset_version="toolset-v3").version != initial.version


def test_behavior_bundle_requires_exact_provider_and_component_versions() -> None:
    with pytest.raises(ValueError, match="prompt_version"):
        replace(bundle(), prompt_version=" ")
    with pytest.raises(ValueError, match="deterministic baseline"):
        bundle(identity(ProviderMode.DETERMINISTIC))


def test_egress_audit_allows_fully_attested_external_payload_without_logging_values() -> (
    None
):
    body = payload()
    record = EgressAuditor(clock=lambda: NOW).audit(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        behavior_bundle_version=bundle().version,
        provider_id="fixture-provider",
        model_id="fixture-model",
        provider_mode=ProviderMode.REMOTE,
        payload=body,
    )

    assert record.decision is EgressDecision.ALLOW
    assert record.payload_sha256 == body.digest
    assert record.field_count == 1
    assert record.attestations == body.attestations
    assert record.audited_at == NOW
    assert not hasattr(record, "raw_payload")


def test_egress_audit_covers_nested_object_and_array_leaves() -> None:
    body = OutboundPayload.from_mapping(
        {"messages": [{"role": "user", "content": "safe"}]},
        [attestation("/messages/0/content"), attestation("/messages/0/role")],
    )
    record = EgressAuditor(clock=lambda: NOW).audit(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        behavior_bundle_version=bundle().version,
        provider_id="fixture-provider",
        model_id="fixture-model",
        provider_mode=ProviderMode.REMOTE,
        payload=body,
    )

    assert record.decision is EgressDecision.ALLOW
    assert record.field_count == 2
    assert {item.path for item in record.attestations} == {
        "/messages/0/content",
        "/messages/0/role",
    }


@pytest.mark.parametrize(
    ("secret", "oracle", "remote_allowed", "finding"),
    [
        (True, False, True, "PROJECT_SECRET_PROHIBITED"),
        (False, True, True, "ORACLE_TRUTH_PROHIBITED"),
        (False, False, False, "RIGHTS_POLICY_PROHIBITS_EXTERNAL_PROCESSING"),
    ],
)
def test_egress_audit_denies_prohibited_remote_payloads(
    secret: bool, oracle: bool, remote_allowed: bool, finding: str
) -> None:
    record = EgressAuditor(clock=lambda: NOW).audit(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        behavior_bundle_version=bundle().version,
        provider_id="fixture-provider",
        model_id="fixture-model",
        provider_mode=ProviderMode.REMOTE,
        payload=payload(secret=secret, oracle=oracle, remote_allowed=remote_allowed),
    )

    assert record.decision is EgressDecision.DENY
    assert finding in record.finding_codes


def test_egress_audit_fails_closed_on_missing_or_extra_field_attestations() -> None:
    missing = OutboundPayload.from_mapping({"question": "safe"}, [])
    record = EgressAuditor(clock=lambda: NOW).audit(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        behavior_bundle_version=bundle().version,
        provider_id="fixture-provider",
        model_id="fixture-model",
        provider_mode=ProviderMode.REMOTE,
        payload=missing,
    )
    assert record.decision is EgressDecision.DENY
    assert "EGRESS_ATTESTATION_COVERAGE_MISMATCH" in record.finding_codes

    extra = OutboundPayload.from_mapping(
        {"question": "safe"}, [attestation("/question"), attestation("/other")]
    )
    assert (
        "EGRESS_ATTESTATION_COVERAGE_MISMATCH"
        in EgressAuditor(clock=lambda: NOW)
        .audit(
            agent_run_id=str(uuid4()),
            task_type="ROOT_CAUSE_ANALYSIS",
            behavior_bundle_version=bundle().version,
            provider_id="fixture-provider",
            model_id="fixture-model",
            provider_mode=ProviderMode.REMOTE,
            payload=extra,
        )
        .finding_codes
    )


def test_outbound_payload_is_canonical_immutable_json() -> None:
    with pytest.raises(ValueError, match="canonical JSON object"):
        OutboundPayload(b'{"b": 2, "a": 1}', ())
    with pytest.raises(ValueError, match="finite JSON"):
        OutboundPayload.from_mapping({"score": float("nan")}, [])
    with pytest.raises(ValueError, match="duplicate"):
        OutboundPayload.from_mapping(
            {"question": "safe"}, [attestation("/question"), attestation("/question")]
        )


def test_provider_gateway_audits_then_records_behavior_and_raw_response() -> None:
    provider = StubProvider()
    audit_records: list[EgressAuditRecord] = []
    clock_values = iter((NOW, NOW + timedelta(milliseconds=250)))
    gateway = ProviderGateway(
        EgressAuditor(clock=lambda: NOW),
        audit_records.append,
        clock=lambda: next(clock_values),
    )
    request = ProviderCallRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        payload=payload(),
        timeout_seconds=1.0,
    )

    result = asyncio.run(gateway.invoke(request, bundle(), provider))

    assert len(audit_records) == 1
    assert audit_records[0].decision is EgressDecision.ALLOW
    assert len(provider.requests) == 1
    assert provider.requests[0].payload_json == request.payload.body_json
    assert provider.requests[0].payload_sha256 == request.payload.digest
    assert result.behavior_bundle == bundle()
    assert result.behavior_bundle_version == bundle().version
    assert result.requested_provider == provider.identity
    assert result.reported_model_id == "fixture-model"
    assert result.raw_output == '{"status":"ABSTAIN"}'
    assert result.started_at == NOW
    assert result.completed_at == NOW + timedelta(milliseconds=250)
    assert result.egress_audit == audit_records[0]


@pytest.mark.parametrize(
    ("secret", "oracle", "remote_allowed"),
    [(True, False, True), (False, True, True), (False, False, False)],
)
def test_provider_gateway_records_denial_and_never_calls_provider(
    secret: bool, oracle: bool, remote_allowed: bool
) -> None:
    provider = StubProvider()
    audit_records: list[EgressAuditRecord] = []
    gateway = ProviderGateway(EgressAuditor(clock=lambda: NOW), audit_records.append)
    request = ProviderCallRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        payload=payload(secret=secret, oracle=oracle, remote_allowed=remote_allowed),
        timeout_seconds=1.0,
    )

    with pytest.raises(EgressDenied):
        asyncio.run(gateway.invoke(request, bundle(), provider))

    assert len(audit_records) == 1
    assert audit_records[0].decision is EgressDecision.DENY
    assert provider.requests == []


def test_provider_gateway_rejects_provider_bundle_mismatch_before_egress() -> None:
    audit_records: list[EgressAuditRecord] = []
    provider = StubProvider()
    other_identity = replace(provider.identity, model_id="different-model")
    gateway = ProviderGateway(EgressAuditor(clock=lambda: NOW), audit_records.append)
    request = ProviderCallRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        payload=payload(),
        timeout_seconds=1.0,
    )

    with pytest.raises(ProviderBindingError):
        asyncio.run(gateway.invoke(request, bundle(other_identity), provider))

    assert audit_records == []
    assert provider.requests == []


def test_provider_gateway_enforces_deadline_and_records_sanitized_timeout() -> None:
    provider = ProgrammableProvider(
        response=ProviderResponse(
            provider_id="fixture-provider",
            model_id="fixture-model",
            model_revision="revision-a",
            raw_output="never returned",
        ),
        delay_seconds=0.05,
    )
    audit_records: list[EgressAuditRecord] = []
    gateway = ProviderGateway(
        EgressAuditor(clock=lambda: NOW), audit_records.append, clock=lambda: NOW
    )
    request = ProviderCallRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        payload=payload(),
        timeout_seconds=0.001,
    )

    with pytest.raises(ProviderExecutionError) as error:
        asyncio.run(gateway.invoke(request, bundle(), provider))

    assert error.value.failure.code is ProviderFailureCode.TIMEOUT
    assert str(error.value) == ProviderFailureCode.TIMEOUT.value
    assert error.value.failure.egress_audit.decision is EgressDecision.ALLOW
    assert len(provider.requests) == 1
    assert len(audit_records) == 1


@pytest.mark.parametrize(
    ("provider_error", "expected_code"),
    [
        (RuntimeError("credential=secret-value"), ProviderFailureCode.FAILED),
        (TimeoutError("provider reported its own timeout"), ProviderFailureCode.FAILED),
        (asyncio.CancelledError(), ProviderFailureCode.FAILED),
    ],
)
def test_provider_gateway_sanitizes_provider_failures(
    provider_error: BaseException, expected_code: ProviderFailureCode
) -> None:
    provider = ProgrammableProvider(
        response=ProviderResponse(
            provider_id="fixture-provider",
            model_id="fixture-model",
            model_revision="revision-a",
            raw_output="unused",
        ),
        failure=provider_error,
    )
    gateway = ProviderGateway(
        EgressAuditor(clock=lambda: NOW), lambda _record: None, clock=lambda: NOW
    )
    request = ProviderCallRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        payload=payload(),
        timeout_seconds=1,
    )

    with pytest.raises(ProviderExecutionError) as error:
        asyncio.run(gateway.invoke(request, bundle(), provider))

    assert error.value.failure.code is expected_code
    assert str(error.value) == expected_code.value
    assert "secret-value" not in str(error.value)
    assert error.value.__cause__ is None
    assert error.value.failure.request_sha256 == request.payload.digest


@pytest.mark.parametrize(
    ("provider_response", "expected_code"),
    [
        (object(), ProviderFailureCode.INVALID_RESPONSE),
        (
            ProviderResponse(
                provider_id="fixture-provider",
                model_id="different-model",
                model_revision="revision-a",
                raw_output="unused",
            ),
            ProviderFailureCode.IDENTITY_MISMATCH,
        ),
        (
            ProviderResponse(
                provider_id="different-provider",
                model_id="fixture-model",
                model_revision="revision-a",
                raw_output="unused",
            ),
            ProviderFailureCode.IDENTITY_MISMATCH,
        ),
        (
            ProviderResponse(
                provider_id="fixture-provider",
                model_id="fixture-model",
                model_revision="different-revision",
                raw_output="unused",
            ),
            ProviderFailureCode.IDENTITY_MISMATCH,
        ),
    ],
)
def test_provider_gateway_rejects_invalid_or_misidentified_responses(
    provider_response: object, expected_code: ProviderFailureCode
) -> None:
    provider = ProgrammableProvider(response=provider_response)
    gateway = ProviderGateway(
        EgressAuditor(clock=lambda: NOW), lambda _record: None, clock=lambda: NOW
    )
    request = ProviderCallRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        payload=payload(),
        timeout_seconds=1,
    )

    with pytest.raises(ProviderExecutionError) as error:
        asyncio.run(gateway.invoke(request, bundle(), provider))

    assert error.value.failure.code is expected_code
    assert error.value.failure.requested_provider == provider.identity


@pytest.mark.parametrize("timeout_seconds", [0, -1, float("inf"), float("nan"), True])
def test_provider_call_requires_finite_positive_timeout(timeout_seconds: float) -> None:
    with pytest.raises(ValueError, match="finite positive"):
        ProviderCallRequest(
            agent_run_id=str(uuid4()),
            task_type="ROOT_CAUSE_ANALYSIS",
            payload=payload(),
            timeout_seconds=timeout_seconds,
        )


def test_local_provider_does_not_require_external_rights_permission() -> None:
    local_identity = identity(ProviderMode.LOCAL)
    provider = StubProvider(local_identity)
    gateway = ProviderGateway(EgressAuditor(clock=lambda: NOW), lambda _record: None)
    request = ProviderCallRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        payload=payload(remote_allowed=False),
        timeout_seconds=1.0,
    )

    result = asyncio.run(gateway.invoke(request, bundle(local_identity), provider))

    assert result.egress_audit.decision is EgressDecision.ALLOW
    assert len(provider.requests) == 1


def test_deterministic_triage_baseline_is_stable_and_does_not_claim_cause() -> None:
    baseline = DeterministicTriageBaseline()
    request = TriageRequest(
        case_id="CASE-1",
        observations=(
            TriageObservation("E-2", TriageSignal.ANOMALOUS),
            TriageObservation("E-1", TriageSignal.NORMAL),
        ),
    )

    result = baseline.evaluate(request)

    assert result == baseline.evaluate(request)
    assert result.status is TriageStatus.REVIEW_REQUIRED
    assert result.reason_code == "ANOMALOUS_SIGNAL_PRESENT"
    assert result.evidence_ids == ("E-2",)
    assert result.behavior_mode == "DETERMINISTIC_NON_LLM"
    assert not hasattr(result, "root_cause")


def test_deterministic_triage_abstains_on_unknown_or_empty_evidence() -> None:
    baseline = DeterministicTriageBaseline()
    unknown = baseline.evaluate(
        TriageRequest(
            case_id="CASE-2",
            observations=(
                TriageObservation("E-3", TriageSignal.UNKNOWN),
                TriageObservation("E-2", TriageSignal.NORMAL),
            ),
        )
    )
    empty = baseline.evaluate(TriageRequest(case_id="CASE-3", observations=()))

    assert unknown.status is TriageStatus.INSUFFICIENT_EVIDENCE
    assert unknown.evidence_ids == ("E-3",)
    assert empty.status is TriageStatus.INSUFFICIENT_EVIDENCE
    assert empty.evidence_ids == ()


def test_deterministic_triage_reports_no_anomaly_only_for_all_normal_signals() -> None:
    result = DeterministicTriageBaseline().evaluate(
        TriageRequest(
            case_id="CASE-4",
            observations=(
                TriageObservation("E-2", TriageSignal.NORMAL),
                TriageObservation("E-1", TriageSignal.NORMAL),
            ),
        )
    )

    assert result.status is TriageStatus.NO_ANOMALY_OBSERVED
    assert result.evidence_ids == ("E-1", "E-2")


def test_triage_rejects_untyped_or_duplicate_observations() -> None:
    with pytest.raises(ValueError, match="unique"):
        TriageRequest(
            case_id="CASE-5",
            observations=(
                TriageObservation("E-1", TriageSignal.NORMAL),
                TriageObservation("E-1", TriageSignal.UNKNOWN),
            ),
        )
    with pytest.raises(ValueError, match="immutable tuple"):
        TriageRequest(
            case_id="CASE-6",
            observations=[TriageObservation("E-1", TriageSignal.NORMAL)],  # type: ignore[arg-type]
        )
