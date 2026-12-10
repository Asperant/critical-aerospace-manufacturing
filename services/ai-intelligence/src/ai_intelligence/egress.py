"""Fail-closed field-level audit for model-bound payloads."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from .behavior import ProviderMode


class EgressDecision(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"


@dataclass(frozen=True)
class FieldEgressAttestation:
    """Trusted source and rights-policy facts for one JSON leaf in a payload."""

    path: str
    source_ref: str
    project_secret: bool
    oracle_truth: bool
    external_processing_permitted: bool

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path.startswith("/"):
            raise ValueError("attestation path must be a JSON Pointer")
        if not isinstance(self.source_ref, str) or not self.source_ref.strip():
            raise ValueError("source_ref must be nonblank")
        for name in (
            "project_secret",
            "oracle_truth",
            "external_processing_permitted",
        ):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} must be an explicit boolean")


@dataclass(frozen=True)
class OutboundPayload:
    """Stable serialized bytes plus complete field-level policy attestations."""

    body_json: bytes
    attestations: tuple[FieldEgressAttestation, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.body_json, bytes):
            raise ValueError("body_json must be immutable bytes")
        try:
            parsed = json.loads(self.body_json.decode("utf-8"))
            canonical = json.dumps(
                parsed,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        except (UnicodeDecodeError, TypeError, ValueError):
            raise ValueError("body_json must contain finite JSON data") from None
        if not isinstance(parsed, dict) or canonical != self.body_json:
            raise ValueError("body_json must be a canonical JSON object")
        if not isinstance(self.attestations, tuple) or any(
            not isinstance(item, FieldEgressAttestation) for item in self.attestations
        ):
            raise ValueError("attestations must be a tuple of typed values")
        paths = [item.path for item in self.attestations]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate egress attestation path")

    @classmethod
    def from_mapping(
        cls,
        body: Mapping[str, Any],
        attestations: tuple[FieldEgressAttestation, ...] | list[FieldEgressAttestation],
    ) -> OutboundPayload:
        if not isinstance(body, Mapping):
            raise ValueError("outbound body must be a mapping")
        try:
            encoded = json.dumps(
                dict(body),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError):
            raise ValueError("outbound body must be finite JSON data") from None
        if not isinstance(attestations, tuple | list) or any(
            not isinstance(item, FieldEgressAttestation) for item in attestations
        ):
            raise ValueError(
                "all egress attestations must be a tuple or list of typed values"
            )
        ordered = tuple(sorted(attestations, key=lambda item: item.path))
        if len({item.path for item in ordered}) != len(ordered):
            raise ValueError("duplicate egress attestation path")
        return cls(body_json=encoded, attestations=ordered)

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.body_json).hexdigest()

    def as_mapping(self) -> dict[str, Any]:
        return json.loads(self.body_json.decode("utf-8"))


@dataclass(frozen=True)
class EgressAuditRecord:
    agent_run_id: str
    task_type: str
    behavior_bundle_version: str
    provider_id: str
    model_id: str
    provider_mode: ProviderMode
    payload_sha256: str
    field_count: int
    attestations: tuple[FieldEgressAttestation, ...]
    audited_at: datetime
    decision: EgressDecision
    finding_codes: tuple[str, ...]


class EgressDenied(Exception):
    """Stable denial code and non-payload audit record."""

    def __init__(self, record: EgressAuditRecord) -> None:
        self.record = record
        super().__init__("MODEL_EGRESS_DENIED")


def _escape_pointer_part(part: str | int) -> str:
    return str(part).replace("~", "~0").replace("/", "~1")


def _leaf_paths(value: Any, prefix: str = "") -> set[str]:
    if isinstance(value, Mapping):
        paths: set[str] = set()
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("outbound JSON object keys must be strings")
            paths.update(_leaf_paths(item, f"{prefix}/{_escape_pointer_part(key)}"))
        return paths
    if isinstance(value, list):
        paths = set()
        for index, item in enumerate(value):
            paths.update(_leaf_paths(item, f"{prefix}/{index}"))
        return paths
    return {prefix or "/"}


class EgressAuditor:
    """Checks every payload leaf against explicit source and rights facts."""

    def __init__(
        self, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._clock = clock

    def audit(
        self,
        *,
        agent_run_id: str,
        task_type: str,
        behavior_bundle_version: str,
        provider_id: str,
        model_id: str,
        provider_mode: ProviderMode,
        payload: OutboundPayload,
    ) -> EgressAuditRecord:
        if provider_mode is ProviderMode.DETERMINISTIC:
            raise ValueError("deterministic baseline does not use model egress")
        body = payload.as_mapping()
        actual_paths = _leaf_paths(body)
        attestation_by_path = {item.path: item for item in payload.attestations}
        attested_paths = set(attestation_by_path)
        findings: set[str] = set()
        if not actual_paths:
            findings.add("EMPTY_PROVIDER_PAYLOAD")
        if actual_paths != attested_paths:
            findings.add("EGRESS_ATTESTATION_COVERAGE_MISMATCH")
        for item in payload.attestations:
            if item.oracle_truth:
                findings.add("ORACLE_TRUTH_PROHIBITED")
            if item.project_secret:
                findings.add("PROJECT_SECRET_PROHIBITED")
            if (
                provider_mode is ProviderMode.REMOTE
                and not item.external_processing_permitted
            ):
                findings.add("RIGHTS_POLICY_PROHIBITS_EXTERNAL_PROCESSING")
        timestamp = self._clock()
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("egress audit clock must return a timezone-aware time")
        codes = tuple(sorted(findings))
        return EgressAuditRecord(
            agent_run_id=agent_run_id,
            task_type=task_type,
            behavior_bundle_version=behavior_bundle_version,
            provider_id=provider_id,
            model_id=model_id,
            provider_mode=provider_mode,
            payload_sha256=payload.digest,
            field_count=len(actual_paths),
            attestations=payload.attestations,
            audited_at=timestamp,
            decision=EgressDecision.DENY if codes else EgressDecision.ALLOW,
            finding_codes=codes,
        )
