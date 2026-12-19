"""Deterministic no-LLM triage that reports signals without causal claims."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

DETERMINISTIC_TRIAGE_VERSION = "deterministic-triage-v1"


class TriageSignal(StrEnum):
    ANOMALOUS = "ANOMALOUS"
    NORMAL = "NORMAL"
    UNKNOWN = "UNKNOWN"


class TriageStatus(StrEnum):
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    NO_ANOMALY_OBSERVED = "NO_ANOMALY_OBSERVED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


@dataclass(frozen=True)
class TriageObservation:
    evidence_id: str
    signal: TriageSignal

    def __post_init__(self) -> None:
        if not isinstance(self.evidence_id, str) or not self.evidence_id.strip():
            raise ValueError("evidence_id must be nonblank")
        if not isinstance(self.signal, TriageSignal):
            raise ValueError("signal must be a canonical TriageSignal")


@dataclass(frozen=True)
class TriageRequest:
    case_id: str
    observations: tuple[TriageObservation, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.case_id, str) or not self.case_id.strip():
            raise ValueError("case_id must be nonblank")
        if not isinstance(self.observations, tuple) or any(
            not isinstance(item, TriageObservation) for item in self.observations
        ):
            raise ValueError("observations must be an immutable tuple of typed values")
        ids = [item.evidence_id for item in self.observations]
        if len(ids) != len(set(ids)):
            raise ValueError("evidence_id values must be unique")


@dataclass(frozen=True)
class TriageResult:
    case_id: str
    status: TriageStatus
    reason_code: str
    evidence_ids: tuple[str, ...]
    behavior_mode: str
    behavior_version: str

    def as_dict(self) -> dict[str, object]:
        """Return the versioned structured output consumed by the orchestrator."""
        return {
            "case_id": self.case_id,
            "status": self.status.value,
            "reason_code": self.reason_code,
            "evidence_ids": list(self.evidence_ids),
            "behavior_mode": self.behavior_mode,
            "behavior_version": self.behavior_version,
        }


class DeterministicTriageBaseline:
    """Classifies supplied evidence signals; it does not infer root causes."""

    version = DETERMINISTIC_TRIAGE_VERSION

    def evaluate(self, request: TriageRequest) -> TriageResult:
        anomalous = sorted(
            item.evidence_id
            for item in request.observations
            if item.signal is TriageSignal.ANOMALOUS
        )
        if anomalous:
            status = TriageStatus.REVIEW_REQUIRED
            reason = "ANOMALOUS_SIGNAL_PRESENT"
            evidence_ids = anomalous
        elif request.observations and all(
            item.signal is TriageSignal.NORMAL for item in request.observations
        ):
            status = TriageStatus.NO_ANOMALY_OBSERVED
            reason = "ALL_SIGNALS_NORMAL"
            evidence_ids = sorted(item.evidence_id for item in request.observations)
        else:
            status = TriageStatus.INSUFFICIENT_EVIDENCE
            reason = "NO_ACTIONABLE_SIGNAL"
            evidence_ids = sorted(
                item.evidence_id
                for item in request.observations
                if item.signal is TriageSignal.UNKNOWN
            )
        return TriageResult(
            case_id=request.case_id,
            status=status,
            reason_code=reason,
            evidence_ids=tuple(evidence_ids),
            behavior_mode="DETERMINISTIC_NON_LLM",
            behavior_version=self.version,
        )
