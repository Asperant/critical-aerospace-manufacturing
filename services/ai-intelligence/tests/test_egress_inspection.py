"""Egress content inspection independent of attestations (WP-SEC-008, TEST-SEC-008-001).

TEST-SEC-EGRESS / NFR-SEC-009: an external LLM request carries no project
secret, no hidden Oracle/evaluator truth and no rights-prohibited data, even
when the field attestations wrongly claim otherwise.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from ai_intelligence.behavior import ProviderMode
from ai_intelligence.egress import (
    EgressAuditor,
    EgressDecision,
    EgressDenied,
    FieldEgressAttestation,
    OutboundPayload,
    inspect_content,
)
from ai_intelligence.provider import ProviderCallRequest, ProviderGateway
from test_provider_baseline import StubProvider, bundle

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
# Synthetic values, assembled at runtime so the source holds no credential shape.
SECRET = "-".join(("s3cr3t", "Value/with+chars"))


def clean_attestations(body: Mapping[str, Any]) -> list[FieldEgressAttestation]:
    """Attestations that (wrongly) declare every leaf safe."""
    paths: list[str] = []

    def walk(value: Any, prefix: str) -> None:
        if isinstance(value, Mapping):
            for key, child in value.items():
                walk(child, f"{prefix}/{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{prefix}/{index}")
        else:
            paths.append(prefix)

    walk(body, "")
    return [
        FieldEgressAttestation(
            path=path,
            source_ref="source:fixture",
            project_secret=False,
            oracle_truth=False,
            external_processing_permitted=True,
        )
        for path in paths
    ]


def audit(body: Mapping[str, Any], known: tuple[str, ...] = (SECRET,)) -> Any:
    return EgressAuditor(clock=lambda: NOW, known_secrets=known).audit(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        behavior_bundle_version=bundle().version,
        provider_id="fixture-provider",
        model_id="fixture-model",
        provider_mode=ProviderMode.REMOTE,
        payload=OutboundPayload.from_mapping(body, clean_attestations(body)),
    )


def test_clean_payload_is_allowed() -> None:
    record = audit(
        {"messages": [{"role": "user", "content": "vibration trend on CNC-07"}]}
    )
    assert record.decision is EgressDecision.ALLOW and record.finding_codes == ()


@pytest.mark.parametrize(
    "body",
    [
        {"context": {"oracle_state": "worn"}},
        {"context": [{"Ground-Truth": "TOOL_WEAR"}]},
        {"true_root_cause": "spindle"},
    ],
)
def test_oracle_field_names_are_denied_despite_attestations(
    body: dict[str, Any],
) -> None:
    record = audit(body)
    assert record.decision is EgressDecision.DENY
    assert record.finding_codes == ("ORACLE_FIELD_IN_PAYLOAD",)


@pytest.mark.parametrize(
    "text",
    [SECRET, f"dsn=postgresql://cap:{SECRET}@db", "s3cr3t-Value%2Fwith%2Bchars"],
)
def test_known_secret_values_are_denied_raw_or_encoded(text: str) -> None:
    record = audit({"messages": [{"role": "user", "content": text}]})
    assert "PROJECT_SECRET_IN_PAYLOAD" in record.finding_codes
    assert record.decision is EgressDecision.DENY


def test_secret_in_a_key_is_denied() -> None:
    assert "PROJECT_SECRET_IN_PAYLOAD" in audit({SECRET: "x"}).finding_codes


@pytest.mark.parametrize(
    "text",
    [
        "-----BEGIN RSA " + "PRIVATE KEY-----",
        "AKIA" + "ABCDEFGHIJKLMNOP",
        "ghp_" + "a" * 36,
        ".".join(
            ("eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiIxMjM0NTY3ODkwIn0", "c2lnbmF0dXJl")
        ),
    ],
)
def test_credential_shapes_are_denied(text: str) -> None:
    record = audit({"content": text}, known=())
    assert record.finding_codes == ("CREDENTIAL_SHAPE_IN_PAYLOAD",)


@pytest.mark.parametrize(
    "text", ["password policy review", "token bucket rate limit", "sk-short"]
)
def test_ordinary_words_are_not_credentials(text: str) -> None:
    assert inspect_content({"content": text}, ()) == set()


def test_audit_record_never_carries_payload_content() -> None:
    record = audit({"content": SECRET})
    assert SECRET not in repr(record)


def test_short_known_secrets_are_refused() -> None:
    with pytest.raises(ValueError, match="at least 8"):
        EgressAuditor(known_secrets=("short",))


def test_gateway_never_calls_the_provider_on_a_content_finding() -> None:
    provider = StubProvider()
    records: list[Any] = []
    gateway = ProviderGateway(
        EgressAuditor(clock=lambda: NOW, known_secrets=(SECRET,)), records.append
    )
    body = {"question": f"use {SECRET}"}
    request = ProviderCallRequest(
        agent_run_id=str(uuid4()),
        task_type="ROOT_CAUSE_ANALYSIS",
        payload=OutboundPayload.from_mapping(body, clean_attestations(body)),
        timeout_seconds=1.0,
    )
    with pytest.raises(EgressDenied):
        asyncio.run(gateway.invoke(request, bundle(), provider))
    assert provider.requests == []
    assert records and records[0].decision is EgressDecision.DENY
